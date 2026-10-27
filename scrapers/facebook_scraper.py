"""
scrapers/facebook_scraper.py

Scrapes Facebook for trending place and spot mentions using Playwright.

Facebook's logged-out surfaces changed: `facebook.com/search/posts` now
returns "Not Found" for anonymous visitors, so the old implementation
always produced 0 records. The working public surfaces are:

  1. Hashtag pages      https://www.facebook.com/hashtag/<tag>
     -> real trending posts/captions ("Nagpur's ultimate budget spot ...")

  2. Public directory   https://www.facebook.com/public/<name-slug>
     -> real venue page names + page URLs
        ("Calcutta Restaurants Nagpur", "Nupur Restaurant", ...)

  3. Post search (only with a saved login session)
     `search/posts?q=...` works if `facebook.storage_state` points at a
     Playwright storage-state file created by `python main.py fb-login`.

Supports dynamic user inputs:
  - category: e.g. "restaurants", "cafes", "tourist spots", "hotels"
  - location: e.g. "India", "World", "Mumbai", "Goa", "Delhi", "Paris", "Nagpur"
"""

import asyncio
import os
import random
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

from playwright.async_api import Browser, Page, async_playwright
from rich.console import Console

from scrapers.proxy_utils import playwright_proxy

console = Console()

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:125.0) Gecko/20100101 Firefox/125.0",
]

# Words that make a directory hit look like a venue rather than a person.
_VENUE_WORDS = (
    "restaurant", "restaurants", "restro", "cafe", "cafes", "café", "coffee",
    "food", "foods", "foodie", "eatery", "dhaba", "hotel", "bar", "pub",
    "bistro", "lounge", "kitchen", "bakery", "sweets", "grill", "dining",
    "pizzeria", "brewery", "club", "resort", "canteen", "biryani", "thali",
    "chai", "snacks", "corner", "hub", "joint",
)

_GENERIC_CAT_WORDS = {
    "the", "in", "at", "of", "and", "best", "top", "new", "famous", "popular",
    "near", "me", "my", "city", "street", "local", "veg", "non", "pure",
    "family", "fine", "dining", "rooftop", "trending", "budget", "cheap",
    "cheapest", "affordable", "luxury", "foodie", "foodies", "blogger",
    "vlogger", "review", "reviews", "guide", "tips", "lover", "lovers",
}

# A post/page naming a different city than the one requested is not a local
# trending venue (the public directory matches on name tokens, not geography,
# e.g. "Arul Restaurants Nallur Jaffna" for a Nagpur query).
_KNOWN_CITIES = {
    "mumbai", "bombay", "delhi", "new delhi", "noida", "gurgaon", "gurugram",
    "bangalore", "bengaluru", "hyderabad", "chennai", "madras", "kolkata",
    "calcutta", "pune", "poona", "ahmedabad", "surat", "vadodara", "baroda",
    "jaipur", "jodhpur", "udaipur", "ajmer", "kota", "lucknow", "kanpur",
    "nagpur", "nashik", "aurangabad", "solapur", "amravati", "akola", "kolhapur",
    "indore", "bhopal", "gwalior", "jabalpur", "raipur", "bhilai", "bilaspur",
    "patna", "ranchi", "jamshedpur", "bhubaneswar", "cuttack", "guwahati",
    "shillong", "imphal", "aizawl", "agartala", "kohima", "gangtok", "siliguri",
    "chandigarh", "ludhiana", "amritsar", "jalandhar", "dehradun", "haridwar",
    "rishikesh", "shimla", "manali", "dharamshala", "jammu", "srinagar",
    "goa", "panaji", "margao", "pondicherry", "puducherry", "coimbatore",
    "madurai", "trichy", "tiruchirappalli", "salem", "mysore", "mysuru",
    "mangalore", "mangaluru", "hubli", "belgaum", "kochi", "cochin", "calicut",
    "kozhikode", "trivandrum", "thiruvananthapuram", "vijayawada", "visakhapatnam",
    "warangal", "tirupati", "jaffna", "colombo", "kathmandu", "dhaka", "karachi",
    "lahore", "islamabad", "dubai", "abu dhabi", "doha", "riyadh", "jeddah",
    "muscat", "kuwait", "manama", "singapore", "bangkok", "kuala lumpur",
    "london", "paris", "new york", "toronto", "sydney", "melbourne", "tokyo",
}

_SKIP_HREF_PARTS = (
    "/login", "/recover", "/help", "/policies", "/privacy", "/public/",
    "/photos", "/videos", "/reviews", "/about", "/friends", "/followers",
    "/watch", "/groups", "/events", "/marketplace", "/gaming", "/hashtag/",
    "l.php", "/sharer", "/dialog", "/plugins",
)


# ---------------------------------------------------------------------------
# Relative time parsing for Facebook post timestamps
# Facebook shows "2h", "3d", "1w", "2w", "1mo", "5mo", "1y" etc.
# ---------------------------------------------------------------------------
_RELATIVE_TIME_RE = re.compile(
    r"(\d+)\s*(h|hr|hrs|hour|hours|d|day|days|w|week|weeks|mo|month|months|y|year|years)\b",
    re.IGNORECASE,
)

_UNIT_DAYS = {
    "h": 0, "hr": 0, "hrs": 0, "hour": 0, "hours": 0,
    "d": 1, "day": 1, "days": 1,
    "w": 7, "week": 7, "weeks": 7,
    "mo": 30, "month": 30, "months": 30,
    "y": 365, "year": 365, "years": 365,
}


def _parse_relative_time(text: str) -> Optional[int]:
    """Parse Facebook relative time like '2h', '3d', '1w', '2w', '1mo', '5mo' into days.
    Returns None if no relative time found."""
    if not text:
        return None
    m = _RELATIVE_TIME_RE.search(text)
    if not m:
        return None
    num = int(m.group(1))
    unit = m.group(2).lower()
    return num * _UNIT_DAYS.get(unit, 0)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _mentions_other_city(text: str, location: str) -> bool:
    """True when the text names a city that is not the requested location."""
    low = (text or "").lower()
    loc = (location or "").lower().strip()
    if loc and re.search(r"\b" + re.escape(loc) + r"\b", low):
        return False
    for city in _KNOWN_CITIES:
        if city == loc:
            continue
        if re.search(r"\b" + re.escape(city) + r"\b", low):
            return True
    return False


def _clean_post_text(text: str) -> str:
    """Trim Facebook's UI cruft from an article's innerText."""
    text = " ".join((text or "").split())
    if not text:
        return ""
    # Cut reaction/comment footer.
    for marker in ("All reactions:", "Like Comment", "Most relevant is selected",
                   "See more of", "Related videos"):
        idx = text.find(marker)
        if idx > 40:
            text = text[:idx]
    for junk in ("See more", "See less", "… See more", "... See more",
                 "Sorry, we're having trouble playing this video.",
                 "Learn more", "Play", "Mute"):
        text = text.replace(junk, " ")
    return " ".join(text.split()).strip()


class FacebookScraper:
    """Scrapes Facebook hashtag pages and the public page directory."""

    def __init__(self, config: Dict):
        self.config = config.get("facebook", {})
        self.rate_config = config.get("rate_limits", {"delay_between_requests_sec": 2})
        self.max_posts = int(self.config.get("max_posts_per_query", 20) or 20)
        self.max_hashtags = int(self.config.get("max_hashtags", 6) or 6)
        self.max_directory_queries = int(self.config.get("max_directory_queries", 4) or 4)
        self.scrolls = int(self.config.get("scrolls", 4) or 4)
        self.headless = self.config.get("headless", True)
        self.locale = self.config.get("locale", "en_US")
        self.storage_state = self.config.get("storage_state") or None
        self.enrich_pages = self.config.get("enrich_pages", False)
        self.max_page_enrich = int(self.config.get("max_page_enrich", 5) or 5)
        self.max_post_age_days = int(self.config.get("max_post_age_days", 14) or 14)
        self._logged_out_warned = False

    # ------------------------------------------------------------------
    # Query generation
    # ------------------------------------------------------------------
    def _generate_hashtags(self, category: str, location: str) -> List[str]:
        cat_clean = re.sub(r"[^a-z0-9]", "", (category or "").lower()) or "restaurant"
        loc_clean = re.sub(r"[^a-z0-9]", "", (location or "").lower())
        is_global = not loc_clean or loc_clean in ("world", "global", "worldwide", "all")

        if is_global:
            tags = [f"best{cat_clean}", f"{cat_clean}lover", f"top{cat_clean}", "foodie", "streetfood"]
        else:
            tags = [
                f"{loc_clean}{cat_clean}",
                f"{loc_clean}foodie",
                f"{loc_clean}food",
                f"{loc_clean}eats",
                f"{loc_clean}foodblogger",
                f"best{cat_clean}{loc_clean}",
                f"{loc_clean}dining",
                f"{loc_clean}restaurants",
            ]

        # Optional explicit templates from config: "{location}restaurants"
        for tpl in self.config.get("hashtags", []) or []:
            try:
                tags.insert(0, tpl.format(location=location or "", category=category or ""))
            except Exception:
                continue

        seen, out = set(), []
        for t in tags:
            t = re.sub(r"[^a-z0-9]", "", t.lower())
            if len(t) > 3 and t not in seen:
                seen.add(t)
                out.append(t)
        return out[: self.max_hashtags]

    def _generate_directory_slugs(self, category: str, location: str) -> List[str]:
        cat = _slug(category) or "restaurants"
        loc = _slug(location)
        if not loc or loc in ("world", "global", "worldwide", "all"):
            return []

        slugs = [
            f"{cat}-{loc}",
            f"{cat}-in-{loc}",
            f"{loc}-{cat}",
            f"food-{loc}",
        ]
        if "restaurant" in cat:
            slugs.append(f"cafes-{loc}")
        elif "cafe" in cat:
            slugs.append(f"restaurants-{loc}")

        seen, out = set(), []
        for s in slugs:
            if s not in seen:
                seen.add(s)
                out.append(s)
        return out[: self.max_directory_queries]

    def _generate_search_queries(self, category: str, location: str) -> List[str]:
        """Queries for the authenticated post search path."""
        cat = (category or "restaurants").strip()
        loc = (location or "").strip()
        configured = self.config.get("search_queries", []) or []
        if configured:
            out = []
            for q in configured:
                try:
                    out.append(q.format(location=loc or "India", category=cat))
                except Exception:
                    out.append(q)
            return out
        if not loc or loc.lower() in ("world", "global", "worldwide", "all"):
            return [f"best {cat}", f"trending {cat} recommendations"]
        return [
            f"best {cat} in {loc}",
            f"must visit {cat} {loc}",
            f"trending {cat} {loc}",
            f"{loc} {cat} recommendations",
        ]

    # ------------------------------------------------------------------
    # Browser
    # ------------------------------------------------------------------
    async def _setup_browser(self, playwright) -> Browser:
        launch_kwargs = {
            "headless": self.headless,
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
        return await playwright.chromium.launch(**launch_kwargs)

    async def _new_stealth_page(self, browser: Browser) -> Page:
        kwargs = dict(
            user_agent=random.choice(USER_AGENTS),
            viewport={"width": 1366, "height": 768},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
        )
        if self.storage_state and os.path.exists(self.storage_state):
            kwargs["storage_state"] = self.storage_state
        context = await browser.new_context(**kwargs)
        page = await context.new_page()
        await page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
            Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
        """)
        return page

    async def _dismiss_popups(self, page: Page):
        for selector in [
            'button[title="Accept All"]',
            '[data-testid="cookie-policy-manage-dialog-accept-button"]',
            'div[aria-label="Allow all cookies"] button',
            '[aria-label="Close"]',
            'div[role="dialog"] [aria-label="Close"]',
        ]:
            try:
                btn = page.locator(selector)
                if await btn.count() > 0:
                    await btn.first.click(timeout=1500)
                    await asyncio.sleep(0.5)
                    break
            except Exception:
                pass

    async def _scroll(self, page: Page, times: int = None):
        for _ in range(times if times is not None else self.scrolls):
            try:
                await page.keyboard.press("End")
                await page.mouse.wheel(0, 2500)
            except Exception:
                pass
            await asyncio.sleep(random.uniform(1.6, 2.6))

    async def _extract_post_age_days(self, article) -> Optional[int]:
        """Try to determine a Facebook post's age in days from its article element.

        Looks for:
          1. <abbr data-utime="..."> — Unix timestamp (most reliable)
          2. Relative time text like '2h', '3d', '1w', '2w', '1mo', '5mo'

        Returns None if no date can be determined (caller should include the post).
        """
        try:
            # 1) Unix timestamp via data-utime
            abbr = await article.query_selector('abbr[data-utime]')
            if abbr:
                utime = await abbr.get_attribute("data-utime")
                if utime:
                    post_ts = datetime.utcfromtimestamp(int(utime))
                    return max(0, (datetime.utcnow() - post_ts).days)

            # 2) Relative time text — scan the article's visible text for patterns like '2h', '3d', '1w'
            raw_text = await article.inner_text()
            return _parse_relative_time(raw_text)
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Surface 1: hashtag pages
    # ------------------------------------------------------------------
    async def _scrape_hashtag(self, page: Page, hashtag: str) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        url = f"https://www.facebook.com/hashtag/{hashtag}?locale={self.locale}"
        console.print(f"  → Facebook #{hashtag}")

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(2.5, 3.5))
            await self._dismiss_popups(page)
            await self._scroll(page)

            # Expand truncated captions (best effort).
            try:
                btns = page.locator('div[role="button"]:has-text("See more")')
                for i in range(min(await btns.count(), 5)):
                    try:
                        await btns.nth(i).click(timeout=1200)
                        await asyncio.sleep(0.5)
                    except Exception:
                        pass
            except Exception:
                pass

            articles = await page.query_selector_all('div[role="article"]')
            skipped_old = 0
            for a in articles:
                try:
                    raw = await a.inner_text()
                except Exception:
                    continue

                # Skip posts older than max_post_age_days (e.g. 14 days = 2 weeks).
                # Posts from closed/permanently shut restaurants tend to be old.
                post_age = await self._extract_post_age_days(a)
                if post_age is not None and post_age > self.max_post_age_days:
                    skipped_old += 1
                    continue

                clean = _clean_post_text(raw)
                if len(clean) <= 40:
                    continue
                if _mentions_other_city(clean, getattr(self, "location", "")):
                    continue

                results.append({
                    "source": "facebook",
                    "type": "hashtag_post",
                    "hashtag": hashtag,
                    "text": clean[:900],
                    "value": 55,
                    "post_age_days": post_age,
                    "scraped_at": datetime.utcnow().isoformat(),
                })
                if len(results) >= self.max_posts:
                    break

            if skipped_old:
                console.print(f"    [dim]⏭ skipped {skipped_old} posts older than {self.max_post_age_days} days[/dim]")
            console.print(f"    ✔ #{hashtag}: {len(results)} posts")
        except Exception as e:
            console.print(f"[yellow]    ⚠ #{hashtag}: {type(e).__name__}: {e}[/yellow]")

        return results

    # ------------------------------------------------------------------
    # Surface 2: public page directory
    # ------------------------------------------------------------------
    def _is_venue_page_name(self, name: str, category: str, location: str) -> bool:
        low = name.lower()
        if not any(w in low for w in _VENUE_WORDS):
            return False
        # Reject "Restaurants Nagpur", "Nagpur's Cafes" — location + category only.
        loc_words = set(re.findall(r"[a-z0-9]+", (location or "").lower()))
        cat_words = set(re.findall(r"[a-z0-9]+", (category or "").lower()))
        filler = _GENERIC_CAT_WORDS | loc_words | cat_words | set(_VENUE_WORDS)
        meaningful = [w for w in re.findall(r"[a-z0-9]+", low) if len(w) > 2 and w not in filler]
        return bool(meaningful)

    async def _scrape_directory(self, page: Page, slug: str, category: str, location: str,
                                seen: Optional[set] = None) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        url = f"https://www.facebook.com/public/{slug}?locale={self.locale}"
        console.print(f"  → Facebook public directory: {slug}")

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(2.0, 3.0))
            await self._dismiss_popups(page)

            links = await page.evaluate(
                """() => Array.from(document.querySelectorAll('a[href]'))
                        .map(a => ({href: a.href, text: (a.innerText || '').trim()}))"""
            )
        except Exception as e:
            console.print(f"[yellow]    ⚠ directory {slug}: {type(e).__name__}: {e}[/yellow]")
            return results

        # `seen` is shared across every directory slug: the four slugs
        # ("restaurants-nagpur", "restaurants-in-nagpur", ...) resolve to the
        # same public pages, which used to inflate a venue's mention count once
        # per slug.
        if seen is None:
            seen = set()
        for item in links or []:
            href = (item.get("href") or "").split("?")[0].rstrip("/")
            name = " ".join((item.get("text") or "").split())
            if not href.startswith("https://www.facebook.com/"):
                continue
            if any(part in href for part in _SKIP_HREF_PARTS):
                continue
            if not (3 < len(name) < 70):
                continue
            if name.lower() in ("facebook", "log in", "sign up", "see photos", "see more"):
                continue
            name_key = "name:" + re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            if href in seen or name_key in seen:
                continue
            if not self._is_venue_page_name(name, category, location):
                continue
            if _mentions_other_city(name, location):
                continue
            seen.add(href)
            seen.add(name_key)
            results.append({
                "source": "facebook",
                "type": "facebook_page",
                "spot": name,
                "url": href,
                "text": f"Facebook page: {name} ({href})",
                "value": 60,
                "scraped_at": datetime.utcnow().isoformat(),
            })
            if len(results) >= self.max_posts:
                break

        console.print(f"    ✔ {slug}: {len(results)} venue pages")
        return results

    async def _enrich_page(self, page: Page, record: Dict[str, Any]) -> None:
        """Attach og:title/og:description and visible intro text to a page."""
        try:
            await page.goto(record["url"] + f"?locale={self.locale}",
                            wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(random.uniform(1.2, 2.0))
            metas = {}
            for prop in ("og:title", "og:description", "description"):
                el = await page.query_selector(f'meta[property="{prop}"], meta[name="{prop}"]')
                if el:
                    metas[prop] = (await el.get_attribute("content") or "").strip()
            title = metas.get("og:title") or record["spot"]
            desc = metas.get("og:description") or metas.get("description") or ""
            if desc:
                record["text"] = f"{title} — {desc}"[:600]
                record["spot"] = title or record["spot"]
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Surface 3: authenticated post search
    # ------------------------------------------------------------------
    async def _scrape_post_search(self, page: Page, query: str) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        url = f"https://www.facebook.com/search/posts?q={query.replace(' ', '%20')}&locale={self.locale}"
        console.print(f"  → Facebook post search: '{query}'")

        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=60000)
            await asyncio.sleep(random.uniform(2.5, 3.5))
            body = (await page.evaluate("() => document.body ? document.body.innerText : ''")) or ""

            if "Not Found" in body[:200] or ("password" in body.lower() and "log in" in body.lower()):
                if not self._logged_out_warned:
                    console.print(
                        "[yellow]    ! Facebook post search needs a login session. "
                        "Run `python main.py fb-login` once.[/yellow]"
                    )
                    self._logged_out_warned = True
                return results

            await self._dismiss_popups(page)
            await self._scroll(page)

            articles = await page.query_selector_all('div[role="article"]')
            seen = set()
            skipped_old = 0
            for a in articles:
                try:
                    clean = _clean_post_text(await a.inner_text())
                except Exception:
                    continue

                # Skip posts older than max_post_age_days.
                post_age = await self._extract_post_age_days(a)
                if post_age is not None and post_age > self.max_post_age_days:
                    skipped_old += 1
                    continue

                if len(clean) <= 40:
                    continue
                key = clean[:120].lower()
                if key in seen:
                    continue
                seen.add(key)
                results.append({
                    "source": "facebook",
                    "type": "search_post",
                    "query": query,
                    "text": clean[:900],
                    "value": 58,
                    "post_age_days": post_age,
                    "scraped_at": datetime.utcnow().isoformat(),
                })
                if len(results) >= self.max_posts:
                    break

            if skipped_old:
                console.print(f"    [dim]⏭ skipped {skipped_old} posts older than {self.max_post_age_days} days[/dim]")
            console.print(f"    ✔ '{query}': {len(results)} posts")
        except Exception as e:
            console.print(f"[yellow]    ⚠ '{query}': {type(e).__name__}: {e}[/yellow]")

        return results

    # ------------------------------------------------------------------
    # Main entry
    # ------------------------------------------------------------------
    async def run_async(self, category: str = "restaurants", location: str = "") -> List[Dict[str, Any]]:
        all_results: List[Dict[str, Any]] = []
        self.location = location or ""
        self.category = category or ""
        hashtags = self._generate_hashtags(category, location)
        slugs = self._generate_directory_slugs(category, location)
        delay = self.rate_config.get("delay_between_requests_sec", 2)
        authenticated = bool(self.storage_state and os.path.exists(self.storage_state))

        loc_label = location if location else "Global"
        console.print(f"[cyan]📘 Facebook: '{category}' in '{loc_label}' "
                      f"(hashtags={len(hashtags)}, directories={len(slugs)}, "
                      f"session={'yes' if authenticated else 'anonymous'})[/cyan]")

        try:
            async with async_playwright() as playwright:
                browser = await self._setup_browser(playwright)
                try:
                    # 1) Public directory -> exact venue page names.
                    seen_pages: set = set()
                    for i, slug in enumerate(slugs):
                        page = await self._new_stealth_page(browser)
                        try:
                            all_results.extend(
                                await self._scrape_directory(page, slug, category, location, seen_pages)
                            )
                        finally:
                            await page.context.close()
                        if i < len(slugs) - 1:
                            await asyncio.sleep(delay)

                    # 2) Hashtag pages -> trending posts/captions.
                    for i, tag in enumerate(hashtags):
                        page = await self._new_stealth_page(browser)
                        try:
                            all_results.extend(await self._scrape_hashtag(page, tag))
                        finally:
                            await page.context.close()
                        if i < len(hashtags) - 1:
                            await asyncio.sleep(delay)

                    # 3) Post search -> only with a saved login session.
                    if authenticated:
                        for i, q in enumerate(self._generate_search_queries(category, location)[:4]):
                            page = await self._new_stealth_page(browser)
                            try:
                                all_results.extend(await self._scrape_post_search(page, q))
                            finally:
                                await page.context.close()
                            if i < 3:
                                await asyncio.sleep(delay)

                    # 4) Optional: read page metadata for the first few venues.
                    if self.enrich_pages:
                        names = [r for r in all_results if r.get("type") == "facebook_page"]
                        if names:
                            page = await self._new_stealth_page(browser)
                            try:
                                for rec in names[: self.max_page_enrich]:
                                    await self._enrich_page(page, rec)
                            finally:
                                await page.context.close()
                finally:
                    await browser.close()
        except Exception as e:
            console.print(f"[yellow]⚠ Facebook Playwright session notice: {e}[/yellow]")

        console.print(f"[green]✔ Facebook: collected {len(all_results)} records.[/green]")
        return all_results

    def run(self, category: str = "restaurants", location: str = "") -> List[Dict[str, Any]]:
        """Synchronous wrapper with Windows subprocess support for Playwright."""
        if os.name == "nt":
            try:
                asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
            except Exception:
                pass
        return asyncio.run(self.run_async(category, location))

    # ------------------------------------------------------------------
    # One-time interactive login (saves storage_state for post search)
    # ------------------------------------------------------------------
    def login_and_save_state(self, timeout_sec: int = 180) -> Optional[str]:
        """Open a visible browser, let the user log in, save the session."""
        if not self.storage_state:
            self.storage_state = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "data", "facebook_state.json",
            )
        os.makedirs(os.path.dirname(self.storage_state), exist_ok=True)

        async def _login():
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=False)
                context = await browser.new_context(locale="en-IN")
                page = await context.new_page()
                await page.goto("https://www.facebook.com/login", wait_until="domcontentloaded")
                console.print(
                    f"[cyan]Log in in the opened browser window. "
                    f"Saving session after {timeout_sec}s or when you close the window.[/cyan]"
                )
                waited = 0
                while waited < timeout_sec:
                    await asyncio.sleep(3)
                    waited += 3
                    try:
                        if page.is_closed():
                            break
                    except Exception:
                        break
                try:
                    await context.storage_state(path=self.storage_state)
                except Exception as e:
                    console.print(f"[yellow]  ! Could not save session: {e}[/yellow]")
                await browser.close()

        asyncio.run(_login())
        exists = os.path.exists(self.storage_state)
        console.print(
            f"[green]✔ Session saved to {self.storage_state}[/green]" if exists
            else "[yellow]! Session file was not created.[/yellow]"
        )
        return self.storage_state if exists else None
