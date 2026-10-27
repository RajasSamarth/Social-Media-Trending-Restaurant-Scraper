"""
scrapers/google_maps_spider.py

Google Maps spider using Playwright (manual launch inside async callback).
Integrated from the existing Google Maps Business Extractor project.

Scrolls the Google Maps results feed, extracts place cards, and enriches
each listing (phone, website, address, hours, rating, lat/lng) by opening
detail panes in parallel tabs.

Record output shape (consumed by scrapers/google_maps_scraper.py):
    {
        "name": "<place name>",
        "address": "<full address>",
        "rating": "4.5",
        "reviews": "1234",
        "place_url": "https://www.google.com/maps/...",
        "source": "google_maps",
        "scraped_at": "ISO timestamp",
        # enrichment extras (optional):
        "phone": "...",
        "website": "...",
        "hours": "...",
        "status": "...",
        "latitude": ...,
        "longitude": ...,
        "category": "...",
    }

Run standalone:
    scrapy runspider scrapers/google_maps_spider.py \
        -a category="restaurants" -a location="Nagpur" -o out.json
"""

import asyncio
import os
import re
from datetime import datetime, timezone
from urllib.parse import quote

import scrapy
from playwright.async_api import async_playwright

from scrapers.proxy_utils import playwright_proxy


def _parse_latlng(url):
    """Extract lat/lng from a Google Maps detail URL."""
    if not url:
        return None, None
    m = re.search(r"!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)", url)
    if m:
        try:
            return float(m.group(1)), float(m.group(2))
        except ValueError:
            pass
    m = re.search(r"@(-?\d+(?:\.\d+)?),(-?\d+(?:\.\d+)?)", url)
    if m:
        try:
            return float(m.group(1)), float(m.group(2))
        except ValueError:
            pass
    return None, None


def _parse_rating(text):
    if not text:
        return None
    m = re.search(r"\d(?:[.,]\d)?", text.replace("\u00a0", " "))
    if not m:
        return None
    try:
        return float(m.group(0).replace(",", "."))
    except ValueError:
        return None


def _parse_reviews(text):
    if not text:
        return None
    m = re.search(r"[\d,]+", text.replace("\u00a0", " "))
    if not m:
        return None
    try:
        return int(m.group(0).replace(",", ""))
    except ValueError:
        return None


def _parse_card_rating(text):
    """Rating + review count from a card's text (e.g. '4.5 (1,234)')."""
    if not text:
        return None, None
    clean = text.replace("\u00a0", " ")
    m = re.search(r"(\d[.,]\d)\s*\(([\d,]+)\)", clean)
    if m:
        try:
            return float(m.group(1).replace(",", ".")), int(m.group(2).replace(",", ""))
        except ValueError:
            pass
    return None, None


class GoogleMapsSpider(scrapy.Spider):
    name = "google_maps"

    custom_settings = {
        "ROBOTSTXT_OBEY": False,
        "DOWNLOAD_DELAY": 1.0,
        "RANDOMIZE_DOWNLOAD_DELAY": True,
        "CONCURRENT_REQUESTS_PER_DOMAIN": 1,
        "FEED_EXPORT_ENCODING": "utf-8",
        "LOG_LEVEL": "WARNING",
        "RETRY_TIMES": 2,
        "USER_AGENT": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/126.0.0.0 Safari/537.36"
        ),
    }

    def __init__(self, category="restaurants", location="India", max_results=25, headless=True, user_data_dir=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.category = (category or "restaurants").strip()
        self.location = (location or "India").strip()
        self.max_results = int(max_results or 25)
        # subprocess passes booleans as strings ("true"/"false")
        if isinstance(headless, str):
            self.headless = headless.lower() == "true"
        else:
            self.headless = bool(headless)
        self.user_data_dir = user_data_dir
        self.seen = set()
        self.count = 0
        self.pause_sec = 1.0      # human-ish pause after load
        self.scroll_delay = 0.8   # feed scroll interval
        self.detail_pause = 0.3   # pause before detail enrichment
        self.click_timeout = 10000
        self.detail_timeout = 10000
        self.concurrency = 4      # parallel detail tabs

    # ------------------------------------------------------------------
    # Entry point - regular Scrapy request (Playwright launched manually)
    # ------------------------------------------------------------------
    def start_requests(self):
        query = quote(f"{self.category} in {self.location}")
        url = f"https://www.google.com/maps/search/{query}/?hl=en"

        yield scrapy.Request(
            url,
            callback=self.parse_listing,
            errback=self.parse_listing,
            dont_filter=True,
            meta={"handle_httpstatus_all": True, "target_url": url},
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/126.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
        )

    # ------------------------------------------------------------------
    # Listing parse - launch Playwright, scroll feed, extract cards, enrich
    # ------------------------------------------------------------------
    def parse_listing(self, response):
        """Synchronous entry: runs the async Playwright scrape via asyncio.run()."""
        query = quote(f"{self.category} in {self.location}")
        target_url = f"https://www.google.com/maps/search/{query}/?hl=en"
        try:
            records = asyncio.run(self._scrape_with_playwright(target_url))
        except Exception as exc:
            self.logger.error(
                "google_maps_spider: Playwright scrape failed: %s", exc
            )
            return
        for rec in records:
            yield rec

    async def _scrape_with_playwright(self, search_url: str) -> list:
        """Async Playwright scrape with stealth improvements.
        Returns a list of normalized record dicts."""
        results = []
        launch_args = [
            "--disable-blink-features=AutomationControlled",
            "--disable-dev-shm-usage",
            "--no-sandbox",
            "--disable-setuid-sandbox",
            "--disable-gpu",
            "--disable-web-security",
            "--disable-features=IsolateOrigins,site-per-process",
            "--disable-background-timer-throttling",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-ipc-flooding-protection",
        ]

        # Use persistent user data directory if provided (cookies/session persist)
        launch_kwargs = {"headless": self.headless, "args": launch_args}
        proxy = playwright_proxy("GOOGLE_MAPS_PROXY_URL")
        if proxy:
            launch_kwargs["proxy"] = proxy
            self.logger.info("Google Maps: using proxy %s", proxy.get("server"))
        if self.user_data_dir:
            os.makedirs(self.user_data_dir, exist_ok=True)
            launch_kwargs["user_data_dir"] = self.user_data_dir

        async with async_playwright() as p:
            browser = await p.chromium.launch(**launch_kwargs)
            try:
                # More realistic context options
                context_options = {
                    "locale": "en-IN",
                    "timezone_id": "Asia/Kolkata",
                    "user_agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/126.0.0.0 Safari/537.36"
                    ),
                    "viewport": {"width": 1366, "height": 900},
                    "extra_http_headers": {
                        "Accept-Language": "en-IN,en;q=0.9",
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
                        "Accept-Encoding": "gzip, deflate, br",
                        "Upgrade-Insecure-Requests": "1",
                        "Sec-Fetch-Dest": "document",
                        "Sec-Fetch-Mode": "navigate",
                        "Sec-Fetch-Site": "none",
                        "Sec-Fetch-User": "?1",
                        "Cache-Control": "max-age=0",
                    },
                }
                # Only pass storage_state if user_data_dir is set (context
                # created from persistent context doesn't accept storage_state)
                context = await browser.new_context(**context_options)

                # Pre-accept Google's consent banner. Without these cookies the
                # first navigation often lands on consent.google.com and the
                # results feed is never rendered (the classic "0 places" run).
                try:
                    await context.add_cookies([
                        {"name": "CONSENT", "value": "YES+cb", "domain": ".google.com", "path": "/"},
                        {"name": "SOCS", "value": "CAESHAgBEhIaAB", "domain": ".google.com", "path": "/"},
                    ])
                except Exception:
                    pass

                page = await context.new_page()

                # Add stealth init script
                await page.add_init_script("""
                    Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                    Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
                    Object.defineProperty(navigator, 'languages', {get: () => ['en-IN', 'en']});
                    window.chrome = {runtime: {}};
                    Object.defineProperty(navigator, 'permissions', {
                        get: () => ({query: () => Promise.resolve({state: 'granted'})})
                    });
                """)

                try:
                    await page.goto(
                        search_url, wait_until="domcontentloaded", timeout=60000
                    )
                    # Human-like pause after page load
                    await asyncio.sleep(self.pause_sec)

                    # Simulate slight mouse movement (looks more human)
                    try:
                        await page.mouse.move(300, 200)
                        await asyncio.sleep(0.5)
                        await page.mouse.move(400, 300)
                    except Exception:
                        pass

                    # Dismiss consent dialog if present.
                    for sel in (
                        "button:has-text('Accept all')",
                        "button:has-text('Accept')",
                        "button:has-text('I agree')",
                        "button:has-text('OK')",
                        "[aria-label='Accept all']",
                    ):
                        try:
                            btn = await page.query_selector(sel)
                            if btn:
                                await btn.click(timeout=2000)
                                await asyncio.sleep(self.pause_sec * 0.5)
                                break
                        except Exception:
                            pass

                    # Wait for the feed or a single-place detail pane. Retry once
                    # with the plain ?q= URL if the first layout does not render.
                    feed_selector = "div[role='feed'], a.hfpxzc, h1.DUwDvf"
                    loaded = False
                    try:
                        await page.wait_for_selector(feed_selector, timeout=20000)
                        loaded = True
                    except Exception:
                        pass
                    if not loaded:
                        try:
                            retry_url = (
                                "https://www.google.com/maps?q="
                                f"{quote(f'{self.category} in {self.location}')}&hl=en"
                            )
                            await page.goto(retry_url, wait_until="domcontentloaded", timeout=45000)
                            await asyncio.sleep(self.pause_sec)
                            await page.wait_for_selector(feed_selector, timeout=15000)
                            loaded = True
                        except Exception:
                            loaded = False
                    if not loaded:
                        try:
                            title = await page.title()
                            body = (await page.inner_text("body"))[:300].replace("\n", " ")
                        except Exception:
                            title, body = "", ""
                        self.logger.warning(
                            "No results container found for %s in %s (url=%s, title=%s, body=%s)",
                            self.category, self.location, page.url, title, body,
                        )
                        return results

                    # Single-place result (no feed): enrich directly.
                    has_feed = await page.query_selector("div[role='feed']")
                    has_detail = await page.query_selector("h1.DUwDvf")
                    if not has_feed and has_detail:
                        rec = await self._read_detail_pane(page)
                        rec["category"] = rec.get("category") or self.category
                        if rec.get("business_name"):
                            item = self._normalize_record(rec)
                            if item:
                                results.append(item)
                        return results

                    if not has_feed:
                        self.logger.warning(
                            "Feed missing for %s in %s", self.category, self.location
                        )
                        return results

                    feed = await page.query_selector("div[role='feed']")

                    # Scroll the feed until it stops growing or we hit max_results.
                    links = await self._query_cards(page)
                    stable = 0
                    stable_needed = 4
                    scroll_cap = min(80, max(10, (self.max_results // 2) + 5))
                    for _ in range(scroll_cap):
                        if len(links) >= self.max_results:
                            break
                        prev = len(links)
                        try:
                            # More human-like scroll (not instant jump to bottom)
                            await page.evaluate(
                                "(el) => el.scrollBy(0, el.clientHeight * 0.7)", feed
                            )
                        except Exception:
                            break
                        await asyncio.sleep(self.scroll_delay)
                        links = await self._query_cards(page)
                        if len(links) <= prev:
                            stable += 1
                            if stable == 2:
                                try:
                                    await page.evaluate(
                                        "(el) => el.scrollTo(0, Math.max(0, el.scrollHeight - 800))",
                                        feed,
                                    )
                                    await asyncio.sleep(self.scroll_delay)
                                    await page.evaluate(
                                        "(el) => el.scrollTo(0, el.scrollHeight)", feed
                                    )
                                    await asyncio.sleep(self.scroll_delay)
                                    links = await self._query_cards(page)
                                    if len(links) > prev:
                                        stable = 0
                                        continue
                                except Exception:
                                    pass
                            if stable >= stable_needed:
                                break
                        else:
                            stable = 0

                    self.logger.info(
                        "Feed loaded %d cards for %s in %s",
                        len(links), self.category, self.location,
                    )

                    # Snapshot list-level info from cards.
                    cards = []
                    for a in links[: self.max_results]:
                        try:
                            href = await a.get_attribute("href") or None
                            name = (await a.get_attribute("aria-label") or "").strip() or None
                            if not name:
                                el = await a.query_selector("div.fontHeadlineSmall")
                                name = (await el.inner_text()).strip() if el else None
                            lat, lng = _parse_latlng(href or "")
                            rating, reviews = None, None
                            try:
                                card_text = await a.evaluate(
                                    r"""(el, nm) => {
                                        if (!nm) return '';
                                        let n = el.parentElement, best = '';
                                        while (n && n !== document.body) {
                                            const t = n.innerText || '';
                                            if (t.includes(nm) && /(\d[.,]\d)\s*\(([\d,]+)\)/.test(t)) { best = t; break; }
                                            n = n.parentElement;
                                        }
                                        return best;
                                    }""",
                                    name,
                                ) or ""
                                rating, reviews = _parse_card_rating(card_text)
                            except Exception:
                                pass
                            cards.append(
                                {
                                    "_href": href,
                                    "business_name": name,
                                    "google_maps_link": href,
                                    "latitude": lat,
                                    "longitude": lng,
                                    "rating": rating,
                                    "total_reviews": reviews,
                                }
                            )
                        except Exception:
                            continue

                    # Enrich cards with a bounded number of parallel detail
                    # tabs (one browser, one context). Sequential enrichment
                    # took ~4s/listing and blew the wrapper's time budget.
                    sema = asyncio.Semaphore(self.concurrency)

                    async def _enrich_one(card, idx):
                        href = card.get("_href") or card.get("google_maps_link")
                        if not href:
                            return self._snapshot_list(card)
                        dpage = await context.new_page()
                        try:
                            await dpage.goto(
                                href, wait_until="domcontentloaded", timeout=45000
                            )
                            try:
                                await dpage.wait_for_selector(
                                    "h1.DUwDvf", timeout=self.detail_timeout
                                )
                            except Exception:
                                await asyncio.sleep(self.detail_pause)
                            detail = await self._read_detail_pane(dpage)
                            merged = {**card, **{k: v for k, v in detail.items() if v is not None}}
                            if not merged.get("business_name"):
                                merged["business_name"] = card.get("business_name")
                            merged.pop("_href", None)
                            merged["category"] = merged.get("category") or self.category
                            addr = merged.get("full_address") or ""
                            if addr and not merged.get("area_locality"):
                                merged["area_locality"] = self.location.split(",")[0].strip()
                            if addr and not merged.get("city_pincode"):
                                merged["city_pincode"] = self.location
                            merged["detail_failed"] = False
                            return merged if merged.get("business_name") else self._snapshot_list(card)
                        except Exception as exc:
                            self.logger.warning(
                                "Detail enrich %d failed, using list data: %s", idx, exc
                            )
                            return self._snapshot_list(card)
                        finally:
                            try:
                                await dpage.close()
                            except Exception:
                                pass

                    async def _bounded(card, idx):
                        async with sema:
                            if idx:
                                await asyncio.sleep(min(idx * 0.15, 1.5))
                            return await _enrich_one(card, idx)

                    enriched = await asyncio.gather(
                        *(_bounded(c, i) for i, c in enumerate(cards))
                    )
                    for rec in enriched:
                        if not rec:
                            continue
                        item = self._normalize_record(rec)
                        if item:
                            results.append(item)

                finally:
                    await context.close()
            finally:
                await browser.close()

        return results

    async def _query_cards(self, page):
        """Return result card anchors, tolerating Google Maps UI changes."""
        for sel in (
            "a.hfpxzc",
            "div[role='feed'] a[href*='/maps/place/']",
            "div[role='feed'] div.Nv2PK a",
            "div[role='article'] a[href*='/maps/place/']",
        ):
            try:
                cards = await page.query_selector_all(sel)
                if cards:
                    return cards
            except Exception:
                continue
        return []

    def _snapshot_list(self, card):
        """Fallback when detail enrichment fails: return list-level data."""
        snap = {k: v for k, v in card.items() if v is not None}
        snap.pop("_href", None)
        snap["category"] = snap.get("category") or self.category
        snap["detail_failed"] = True
        return snap if snap.get("business_name") else None

    # ------------------------------------------------------------------
    # Detail pane reader
    # ------------------------------------------------------------------
    async def _read_detail_pane(self, page):
        async def _txt(sel):
            try:
                el = await page.query_selector(sel)
                t = (await el.inner_text()).strip() if el else None
                return t or None
            except Exception:
                return None

        async def _attr(sel, attr):
            try:
                el = await page.query_selector(sel)
                v = await el.get_attribute(attr) if el else None
                return v or None
            except Exception:
                return None

        name = await _txt("h1.DUwDvf")
        category = await _txt("button.DkEaL")
        rating_raw = await _txt("div.F7nice span[aria-hidden='true']")
        reviews_raw = await _txt("div.F7nice button, div.F7nice span.HHYRVe")
        if reviews_raw is None:
            reviews_raw = await _attr("div.F7nice button[aria-label*='review' i]", "aria-label")
        if rating_raw is None or reviews_raw is None:
            try:
                el = await page.query_selector("div.F7nice")
                block = await el.inner_text() if el else ""
                if rating_raw is None:
                    rating_raw = block.split("\n")[0] if block else None
                if reviews_raw is None and block:
                    m = re.search(r"\(([\d,]+)\)", block.replace("\u00a0", " "))
                    if m:
                        reviews_raw = m.group(1)
            except Exception:
                pass

        address = phone = website = hours = status = None
        try:
            el = await page.query_selector("button[data-item-id='address'] div.Io6YTe")
            address = (await el.inner_text()).strip() if el else None
        except Exception:
            pass
        try:
            el = await page.query_selector("button[data-item-id^='phone'] div.Io6YTe")
            phone = (await el.inner_text()).strip() if el else None
        except Exception:
            pass
        try:
            website = await _attr("a[data-item-id='authority']", "href")
        except Exception:
            pass
        try:
            el = await page.query_selector("div[data-item-id='oh']")
            if el:
                hours = " ".join((await el.inner_text()).split()) or None
        except Exception:
            pass
        try:
            for sel in ("div.MkV9Kd", "span.MkV9Kd", "div.o0Svhf"):
                el = await page.query_selector(sel)
                if el and (await el.inner_text()).strip():
                    status = (await el.inner_text()).strip().split("\n")[0]
                    break
        except Exception:
            pass

        lat, lng = _parse_latlng(page.url or "")

        return {
            "business_name": name,
            "category": category,
            "full_address": address,
            "area_locality": None,
            "city_pincode": None,
            "phone_number": phone,
            "website": website,
            "rating": _parse_rating(rating_raw),
            "total_reviews": _parse_reviews(reviews_raw),
            "opening_hours": hours,
            "business_status": status or "Operational",
            "latitude": lat,
            "longitude": lng,
            "google_maps_link": page.url or None,
            "place_id": None,
        }

    # ------------------------------------------------------------------
    # Normalize into the shape google_maps_scraper.py expects
    # ------------------------------------------------------------------
    def _normalize_record(self, rec):
        """Map detail/list record to the common shape used by the pipeline."""
        name = (rec.get("business_name") or rec.get("name") or "").strip()
        if not name or len(name) < 2:
            return None
        key = name.lower()
        if key in self.seen:
            return None
        self.seen.add(key)
        self.count += 1
        if self.count > self.max_results:
            return None

        rating = rec.get("rating")
        reviews = rec.get("total_reviews")
        rating_str = ""
        if rating is not None:
            rating_str = f"{rating}"
            if reviews is not None:
                rating_str += f" ({reviews} reviews)"

        return {
            "name": name,
            "address": rec.get("full_address") or "",
            "rating": rating_str,
            "reviews": str(rec.get("total_reviews")) if rec.get("total_reviews") is not None else "",
            "place_url": rec.get("google_maps_link") or "",
            "source": "google_maps",
            "scraped_at": datetime.now(timezone.utc).isoformat(),
            # Enrichment extras preserved for the pipeline:
            "phone": rec.get("phone_number") or "",
            "website": rec.get("website") or "",
            "hours": rec.get("opening_hours") or "",
            "status": rec.get("business_status") or "",
            "latitude": rec.get("latitude"),
            "longitude": rec.get("longitude"),
            "category": rec.get("category") or self.category,
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def errback(self, failure):
        self.logger.error("google_maps_spider request failed: %s", failure.value)


