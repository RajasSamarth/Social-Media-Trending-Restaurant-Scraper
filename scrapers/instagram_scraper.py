"""
scrapers/instagram_scraper.py

Scrapes Instagram hashtag explore pages, reels, and posts for trending place
and spot mentions using Playwright (headless Chromium).

Prioritizes dynamic, trending content over static map data:
  - Hashtag pages (#nagpurrestaurants, #nagpurfoodie, etc.)
  - Post captions containing ranked/best place lists
  - Reels with location tags and venue mentions in captions
  - Location-tagged posts and stories

Supports dynamic user inputs:
  - category: e.g. "restaurants", "cafes", "tourist spots", "street food", "clubs"
  - location: e.g. "India", "World", "Mumbai", "Goa", "Delhi", "Paris", "Nagpur"

Generates targeted hashtags dynamically (e.g. #mumbairestaurants, #goacafes, #indiatravel).
"""

import asyncio
import time
import random
import os
import re
from datetime import datetime
from typing import List, Dict, Any, Optional

from playwright.async_api import async_playwright, Page, Browser
from bs4 import BeautifulSoup
from rich.console import Console

from scrapers.media_processor import (
    cleanup_all_temp_files,
    extract_restaurant_names_from_texts,
    extract_text_from_instagram_post,
    is_ocr_available,
    is_whisper_available,
)
from scrapers.llm_extractor import LLMExtractor
from scrapers.proxy_utils import playwright_proxy

console = Console()

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
]

# Alt-text placeholders Instagram emits for images that carry no caption.
_JUNK_ALT_MARKERS = (
    "profile picture",
    "no photo description available",
    "may be an image of",
    "may be a graphic of",
    "may be a video of",
    "photo shared by",
)


def _is_useful_text(text: str) -> bool:
    """Reject Instagram alt-text boilerplate (profile pictures, etc.)."""
    low = (text or "").strip().lower()
    if len(low) < 20:
        return False
    if any(marker in low for marker in _JUNK_ALT_MARKERS):
        # "may be an image of" sometimes still carries useful text — keep it
        # only when a venue word is present.
        if "may be an image of" in low or "may be a graphic of" in low:
            return any(v in low for v in ("restaurant", "cafe", "café", "hotel", "food", "bar", "kitchen"))
        return False
    return True


class InstagramScraper:
    """Scrapes Instagram hashtag pages and posts for trending spots and places."""

    def __init__(self, config: Dict, use_llm: bool = False):
        self.config = config.get("instagram", {})
        self.rate_config = config.get("rate_limits", {"delay_between_requests_sec": 2})
        self.max_posts = self.config.get("max_posts_per_hashtag", 30)
        self.use_ocr = self.config.get("use_ocr", False)  # OCR is slow; opt-in
        self.ocr_max_posts = self.config.get("ocr_max_posts", 3)  # Limit OCR posts per hashtag
        # Media analysis tuning (OCR frames per video / Whisper model).
        self.ocr_frames = int(self.config.get("ocr_frames", 5) or 5)
        self.use_whisper = self.config.get("use_whisper", True)
        self.whisper_model = self.config.get("whisper_model") or None
        self.whisper_language = self.config.get("whisper_language") or None
        self.debug = self.config.get("debug", False)
        self.media_cookies = self.config.get("cookies_file") or os.environ.get("INSTAGRAM_COOKIES_FILE") or None
        # Optional LLM extractor for messy OCR/Whisper text (opt-in).
        # use_llm from the caller overrides the config-level enabled flag,
        # so the dashboard checkbox can enable/disable LLM per request.
        self.llm_extractor = LLMExtractor(config)
        self.use_llm = use_llm or self.llm_extractor.enabled
        # Shared across hashtags: a Reel tagged with 4 hashtags must only be
        # downloaded/OCR'd once.
        self._seen_media_urls = set()
        self.location = ""

        # Log media-processing availability once so users see why OCR/Whisper
        # did or did not run (heavy torch deps are not in the Apify base image).
        ocr_ok = is_ocr_available()
        whisper_ok = is_whisper_available()
        console.print(
            f"[dim]  Instagram media processing: OCR={'on' if ocr_ok else 'off (deps missing)'}, "
            f"Whisper={'on' if whisper_ok else 'off (deps missing)'}[/dim]"
        )

    # ------------------------------------------------------------------
    # Hashtag generation
    # ------------------------------------------------------------------
    def _generate_hashtags(self, category: str, location: str) -> List[str]:
        """Dynamically generate hashtags from category and location.

        Prioritizes location + category combinations for trending discovery,
        e.g. #nagpurrestaurants, #nagpurfoodie, #nagpurcafes.
        """
        cat_clean = re.sub(r'[^a-zA-Z0-9]', '', category.lower().strip()) or "travel"
        loc_clean = re.sub(r'[^a-zA-Z0-9]', '', location.lower().strip())
        is_global = not loc_clean or loc_clean in ("world", "global", "worldwide", "all")

        hashtags: List[str] = []

        if is_global:
            if "rest" in cat_clean or "food" in cat_clean:
                hashtags = ["bestrestaurants", "worldfoodie", "toprestaurants", "foodspots", "restaurantreview", "foodie"]
            elif "cafe" in cat_clean or "coffee" in cat_clean:
                hashtags = ["bestcafes", "cafestagram", "coffeeshopsoftheworld", "coffeelover", "cafehopping"]
            elif "spot" in cat_clean or "tour" in cat_clean or "travel" in cat_clean or "place" in cat_clean:
                hashtags = ["placestovisit", "beautifuldestinations", "travelgram", "hiddengems", "traveltheworld"]
            else:
                hashtags = [cat_clean, f"best{cat_clean}", f"top{cat_clean}", "travelgram", "placestovisit"]
        else:
            # Location + category targeted tags (primary trending source)
            hashtags.append(f"{loc_clean}{cat_clean}")

            if "rest" in cat_clean or "food" in cat_clean:
                hashtags.extend([
                    f"{loc_clean}foodie",
                    f"{loc_clean}eats",
                    f"{loc_clean}food",
                    f"{loc_clean}restaurants",
                    f"bestrestaurants{loc_clean}",
                    f"{loc_clean}dining",
                    f"{loc_clean}foodie",
                ])
            elif "cafe" in cat_clean:
                hashtags.extend([
                    f"{loc_clean}cafes",
                    f"{loc_clean}coffee",
                    f"cafesin{loc_clean}",
                    f"{loc_clean}foodie",
                    f"{loc_clean}cafehopping",
                ])
            elif "spot" in cat_clean or "tour" in cat_clean or "travel" in cat_clean or "place" in cat_clean:
                hashtags.extend([
                    f"{loc_clean}tourism",
                    f"{loc_clean}travel",
                    f"{loc_clean}diaries",
                    f"explore{loc_clean}",
                    f"visit{loc_clean}",
                    f"{loc_clean}places",
                ])
            else:
                hashtags.extend([
                    f"{loc_clean}{cat_clean}",
                    f"explore{loc_clean}",
                    f"{loc_clean}diaries",
                ])

        # Remove empty, duplicate tags
        seen = set()
        clean_tags = []
        for t in hashtags:
            if t and t not in seen and len(t) > 2:
                seen.add(t)
                clean_tags.append(t)

        return clean_tags[:6]  # Up to 6 hashtags for broader trending coverage

    # ------------------------------------------------------------------
    # Browser setup
    # ------------------------------------------------------------------
    async def _setup_browser(self, playwright) -> Browser:
        launch_kwargs = {
            "headless": True,
            "args": [
                "--no-sandbox",
                "--disable-setuid-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-infobars",
                "--window-size=1366,768",
            ],
        }
        proxy = playwright_proxy()
        if proxy:
            launch_kwargs["proxy"] = proxy
        browser = await playwright.chromium.launch(**launch_kwargs)
        return browser

    async def _new_stealth_page(self, browser: Browser) -> Page:
        ua = random.choice(USER_AGENTS)
        context = await browser.new_context(
            user_agent=ua,
            viewport={"width": 1366, "height": 768},
            locale="en-US",
            timezone_id="America/New_York",
            extra_http_headers={
                "Accept-Language": "en-US,en;q=0.9",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            },
        )
        page = await context.new_page()
        await page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
        """)
        return page

    # ------------------------------------------------------------------
    # Hashtag page scraping
    # ------------------------------------------------------------------
    async def _scrape_hashtag(self, page: Page, hashtag: str) -> List[Dict[str, Any]]:
        results = []
        url = f"https://www.instagram.com/explore/tags/{hashtag}/"
        console.print(f"  → Instagram #{hashtag}: {url}")

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(1.5, 2.5))

            # Scroll multiple times to load more posts (reels + images)
            for _ in range(2):
                await page.keyboard.press("End")
                await asyncio.sleep(random.uniform(1.0, 1.5))

            content = await page.content()
            soup = BeautifulSoup(content, "html.parser")

            post_texts = []

            # Extract from img alt attributes (often contains caption + location)
            for img in soup.find_all("img", alt=True):
                alt = img.get("alt", "").strip()
                if _is_useful_text(alt):
                    post_texts.append(alt)

            # Extract from meta description (often has recent post captions)
            og_desc = soup.find("meta", property="og:description")
            tag_desc = og_desc["content"] if og_desc else ""
            if tag_desc and _is_useful_text(tag_desc):
                post_texts.append(tag_desc)

            # Extract from any accessible headings or anchor texts
            for a in soup.find_all("a", href=True):
                text = a.get_text(separator=" ", strip=True)
                if _is_useful_text(text):
                    post_texts.append(text)

            # Also look for JSON-LD embedded data (often has caption text)
            for script in soup.find_all("script", type="application/ld+json"):
                try:
                    import json as _json
                    data = _json.loads(script.string or "")
                    if isinstance(data, dict):
                        text = data.get("description", "") or data.get("caption", "")
                        if text and len(text) > 15:
                            post_texts.append(text)
                    elif isinstance(data, list):
                        for item in data:
                            if isinstance(item, dict):
                                text = item.get("description", "") or item.get("caption", "")
                                if text and len(text) > 15:
                                    post_texts.append(text)
                except Exception:
                    pass

            # Deduplicate while preserving order
            seen = set()
            unique_texts = []
            for t in post_texts:
                if t not in seen:
                    seen.add(t)
                    unique_texts.append(t)

            for text in unique_texts[: self.max_posts]:
                results.append({
                    "source": "instagram",
                    "type": "hashtag_post",
                    "hashtag": hashtag,
                    "text": text[:800],
                    "tag_description": tag_desc,
                    "scraped_at": datetime.utcnow().isoformat(),
                })

            # --- OCR + Speech-to-Text on Reels/Posts ---
            # Many restaurant names appear as burned-in text in images/video
            # frames, or spoken in voice-over audio - not in captions.
            if self.use_ocr:
                post_urls = []
                for a in soup.find_all("a", href=True):
                    href = a.get("href", "")
                    if "/p/" in href or "/reel/" in href:
                        # Strip query string (?utm_source=...) so the same
                        # Reel dedupes across hashtags.
                        path = href.split("?")[0]
                        if not path.startswith("http"):
                            path = f"https://www.instagram.com{path}"
                        if path not in post_urls:
                            post_urls.append(path)

                candidates = [u for u in post_urls if u not in self._seen_media_urls]
                ocr_count = 0
                for post_url in candidates[: self.ocr_max_posts]:
                    self._seen_media_urls.add(post_url)
                    started = time.time()
                    try:
                        media_texts = extract_text_from_instagram_post(
                            post_url,
                            sample_frames=self.ocr_frames,
                            use_ocr=True,
                            use_whisper=self.use_whisper,
                            whisper_model=self.whisper_model,
                            whisper_language=self.whisper_language,
                            debug=self.debug,
                            cookies_file=self.media_cookies,
                        )
                        ocr_names = extract_restaurant_names_from_texts(media_texts)
                        # Optional LLM pass: catch names the hardcoded filter
                        # misses (Whisper Hinglish, captions without venue words, etc.)
                        llm_only_names: List[str] = []
                        if self.use_llm:
                            llm_names = self.llm_extractor.extract_restaurant_names(
                                media_texts, self.location
                            )
                            # Deduplicate against hardcoded names.
                            ocr_set = {n.lower() for n in ocr_names}
                            llm_only_names = [
                                n for n in llm_names
                                if n.lower() not in ocr_set
                            ]
                            ocr_names.extend(llm_only_names)
                            if llm_only_names:
                                console.print(
                                    f"[dim]    🤖 LLM found {len(llm_only_names)} additional names[/dim]"
                                )
                        for name in ocr_names:
                            results.append({
                                "source": "instagram_ocr_llm" if name in llm_only_names else "instagram_ocr",
                                "type": "ocr_reel",
                                "hashtag": hashtag,
                                "post_url": post_url,
                                "spot": name,
                                "text": name,
                                "scraped_at": datetime.utcnow().isoformat(),
                            })
                        ocr_count += len(ocr_names)
                        console.print(
                            f"    🔍 {post_url.rsplit('/', 2)[-2]}: "
                            f"{len(media_texts)} lines, {len(ocr_names)} names "
                            f"({time.time() - started:.0f}s)"
                        )
                    except Exception as e:
                        console.print(f"[yellow]    ⚠ OCR error for {post_url}: {e}[/yellow]")

                if ocr_count > 0:
                    console.print(f"    🔍 OCR found {ocr_count} place names from Reels/Posts")
                elif candidates:
                    console.print(
                        "    🔍 OCR: media processed but no venue names matched "
                        "(many Reels only show dishes/locations)"
                    )

            console.print(f"    ✔ #{hashtag}: {len(results)} records")

        except Exception as e:
            console.print(f"[yellow]    ⚠ #{hashtag} notice: {e}[/yellow]")

        return results

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------
    async def run_async(self, category: str = "travel", location: str = "") -> List[Dict[str, Any]]:
        all_results = []
        hashtags = self._generate_hashtags(category, location)
        delay = self.rate_config.get("delay_between_requests_sec", 2)

        loc_label = location if location else "Global"
        console.print(f"[cyan]📸 Instagram: Category='{category}', Location='{loc_label}' → #{', #'.join(hashtags)}[/cyan]")
        self.location = location or ""

        try:
            async with async_playwright() as playwright:
                browser = await self._setup_browser(playwright)
                try:
                    for i, hashtag in enumerate(hashtags):
                        page = await self._new_stealth_page(browser)
                        try:
                            results = await self._scrape_hashtag(page, hashtag)
                            all_results.extend(results)
                        finally:
                            await page.context.close()

                        if i < len(hashtags) - 1:
                            # Short inter-hashtag pause (rate-limit respect without
                            # blowing the actor time budget).
                            await asyncio.sleep(min(delay, 2))
                finally:
                    await browser.close()
        except Exception as e:
            console.print(f"[yellow]⚠ Instagram Playwright session error: {e}[/yellow]")
        finally:
            # Remove any downloaded videos / extracted frames.
            cleanup_all_temp_files()

        console.print(f"[green]✔ Instagram: collected {len(all_results)} records.[/green]")
        return all_results

    def run(self, category: str = "travel", location: str = "") -> List[Dict[str, Any]]:
        """Synchronous wrapper with Windows subprocess support for Playwright."""
        # On Windows, asyncio defaults to SelectorEventLoop which doesn't
        # support subprocess creation needed by Playwright. Switch to
        # ProactorEventLoopPolicy to fix "NotImplementedError" on
        # asyncio.create_subprocess_exec.
        if os.name == "nt":
            try:
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            except Exception:
                pass
        return asyncio.run(self.run_async(category, location))
