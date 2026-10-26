"""
scrapers/google_trends_scraper.py

Fetches trending place-related and category-related search queries from:
  1. Google Trends (via pytrends) — rising queries & regional interest
  2. Google Live Search Suggestions (Autocomplete API with geolocation)
  3. Web Search Trend Snippets — extracts specific trending establishments/spots

Supports dynamic user inputs:
  - category: e.g. "restaurants", "cafes", "tourist spots", "hotels", "street food"
  - location: e.g. "India", "World", "Mumbai", "Goa", "Delhi", "Paris", "New York"
"""

import time
import json
import urllib.request
import urllib.parse
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional

import urllib3.util.retry

# Monkey-patch urllib3 Retry to fix pytrends 'method_whitelist' incompatibility with urllib3 >= 2.0
if not hasattr(urllib3.util.retry.Retry, "method_whitelist"):
    orig_init = urllib3.util.retry.Retry.__init__
    def patched_retry_init(self, *args, **kwargs):
        if "method_whitelist" in kwargs:
            kwargs["allowed_methods"] = kwargs.pop("method_whitelist")
        orig_init(self, *args, **kwargs)
    urllib3.util.retry.Retry.__init__ = patched_retry_init

from pytrends.request import TrendReq
from rich.console import Console
from bs4 import BeautifulSoup

console = Console(legacy_windows=False)

COUNTRY_GEO_MAP = {
    "india": "IN",
    "united states": "US",
    "usa": "US",
    "us": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "great britain": "GB",
    "canada": "CA",
    "australia": "AU",
    "germany": "DE",
    "france": "FR",
    "italy": "IT",
    "spain": "ES",
    "japan": "JP",
    "uae": "AE",
    "united arab emirates": "AE",
    "dubai": "AE",
    "singapore": "SG",
    "thailand": "TH",
    "indonesia": "ID",
    "bali": "ID",
    "malaysia": "MY",
    "brazil": "BR",
    "mexico": "MX",
    "world": "",
    "global": "",
    "worldwide": "",
}

INDIAN_CITIES = {
    "mumbai", "delhi", "bangalore", "bengaluru", "goa", "hyderabad",
    "chennai", "kolkata", "pune", "ahmedabad", "jaipur", "kochi",
    "varanasi", "agra", "chandigarh", "lucknow", "udaipur", "manali",
    "shimla", "rishikesh", "ooty", "pondicherry", "puducherry", "kerala",
    "amritsar", "mysore", "gurugram", "noida", "navi mumbai"
}


class GoogleTrendsScraper:
    """Scrapes Google Trends and live search suggestions for specific category & location."""

    def __init__(self, config: Dict):
        self.config = config.get("google_trends", {})
        self.rate_config = config.get("rate_limits", {"delay_between_requests_sec": 1.5})
        self._pytrends = None

    def _get_pytrends(self):
        if self._pytrends is None:
            try:
                self._pytrends = TrendReq(hl="en-US", tz=360, timeout=(10, 25), retries=2)
            except Exception as e:
                console.print(f"[yellow]  ! Failed to initialize pytrends: {e}[/yellow]")
        return self._pytrends

    def _resolve_geo(self, location: str) -> str:
        """Resolve a location name to an ISO country code.

        Option B (India-specific): any location that is not explicitly a known
        foreign country defaults to geo="IN" so Google Trends returns
        India-specific results for any Indian city/town — even ones not in
        the INDIAN_CITIES list.
        """
        loc = location.strip().lower()
        if not loc or loc in ("world", "global", "worldwide", "all"):
            return ""
        if loc in COUNTRY_GEO_MAP:
            return COUNTRY_GEO_MAP[loc]
        # Everything else is treated as India (Option B)
        return "IN"

    def _generate_keywords(self, category: str, location: str) -> List[str]:
        """Generate targeted search queries based on user's category and location."""
        cat = category.strip() or "trending spots"
        loc = location.strip()
        is_global = not loc or loc.lower() in ("world", "global", "worldwide", "all")

        if is_global:
            return [
                f"best {cat} in the world",
                f"top {cat} destinations",
                f"famous {cat}",
                f"trending {cat}",
                f"must visit {cat}",
                f"hidden gems {cat}",
            ]
        else:
            return [
                f"best {cat} in {loc}",
                f"famous {cat} in {loc}",
                f"top {cat} in {loc}",
                f"must visit {cat} in {loc}",
                f"popular {cat} in {loc}",
                f"trending {cat} in {loc}",
                f"places to visit in {loc}",
            ]

    def scrape_live_suggestions(self, query: str, geo: str = "") -> List[Dict[str, Any]]:
        """
        Query Google's real-time Autocomplete API with country targeting.
        Returns live trending queries people are actively searching for right now.
        """
        results = []
        encoded = urllib.parse.quote(query)
        gl_param = f"&gl={geo.lower()}" if geo else ""
        url = f"https://suggestqueries.google.com/complete/search?client=firefox&hl=en{gl_param}&q={encoded}"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                suggestions = data[1] if len(data) > 1 else []
                for idx, item in enumerate(suggestions):
                    results.append({
                        "source": "google_trends",
                        "type": "live_suggestion",
                        "keyword": query,
                        "query": item,
                        "rank": idx + 1,
                        "value": 100 - (idx * 5),
                        "scraped_at": datetime.utcnow().isoformat(),
                    })
        except Exception as e:
            console.print(f"[yellow]  ! Live suggestion notice for '{query}': {e}[/yellow]")
        return results

    def scrape_web_trending_snippets(self, category: str, location: str) -> List[Dict[str, Any]]:
        """
        Fetches live web search snippets for top/famous spots in the target location.
        Enables spot name discovery (e.g. Bastian, Masque, Britto's, Dudhsagar Falls).
        """
        results = []
        query = f"top best famous {category} in {location}" if location else f"top best famous {category} in the world"
        url = "https://html.duckduckgo.com/html/"
        req = urllib.request.Request(
            url,
            data=urllib.parse.urlencode({"q": query}).encode("utf-8"),
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                soup = BeautifulSoup(resp.read().decode("utf-8"), "html.parser")
                for a in soup.find_all("a", class_="result__snippet"):
                    text = a.get_text(separator=" ", strip=True)
                    if len(text) > 20:
                        results.append({
                            "source": "web_trends",
                            "type": "search_snippet",
                            "keyword": query,
                            "text": text,
                            "scraped_at": datetime.utcnow().isoformat(),
                        })
                for a in soup.find_all("a", class_="result__url"):
                    text = a.get_text(strip=True)
                    if len(text) > 10:
                        results.append({
                            "source": "web_trends",
                            "type": "search_title",
                            "keyword": query,
                            "text": text,
                            "scraped_at": datetime.utcnow().isoformat(),
                        })
        except Exception:
            pass
        return results

    def scrape_pytrends_related(self, keyword: str, geo: str) -> List[Dict[str, Any]]:
        """Fetch rising and top related queries from pytrends."""
        results = []
        pytrends = self._get_pytrends()
        if not pytrends:
            return results

        try:
            pytrends.build_payload(
                kw_list=[keyword],
                cat=0,
                timeframe="now 7-d",
                geo=geo,
            )
            related = pytrends.related_queries()
            if keyword in related:
                rising = related[keyword].get("rising")
                if rising is not None and not rising.empty:
                    for _, row in rising.head(10).iterrows():
                        results.append({
                            "source": "google_trends",
                            "type": "rising_query",
                            "keyword": keyword,
                            "query": str(row["query"]),
                            "value": int(row["value"]) if str(row["value"]).isdigit() else 100,
                            "scraped_at": datetime.utcnow().isoformat(),
                        })

                top = related[keyword].get("top")
                if top is not None and not top.empty:
                    for _, row in top.head(10).iterrows():
                        results.append({
                            "source": "google_trends",
                            "type": "top_query",
                            "keyword": keyword,
                            "query": str(row["query"]),
                            "value": int(row["value"]) if str(row["value"]).isdigit() else 50,
                            "scraped_at": datetime.utcnow().isoformat(),
                        })
        except Exception as e:
            console.print(f"[yellow]  ! pytrends notice for '{keyword}': {e}[/yellow]")
        return results

    def run(self, category: str = "travel", location: str = "") -> List[Dict[str, Any]]:
        """
        Main execution: runs Google Trends, Live Search, and Web Snippets
        tailored to the user's category and location.
        """
        all_results = []
        geo = self._resolve_geo(location)
        keywords = self._generate_keywords(category, location)
        delay = self.rate_config.get("delay_between_requests_sec", 1.5)

        loc_label = location if location else "Global / Worldwide"
        console.print(f"[cyan]📈 Google Trends & Search: Category='{category}', Location='{loc_label}' (geo='{geo}')[/cyan]")

        # 1. Live Google Search Suggestions (high-yield, instant, real-time)
        console.print("  → Fetching real-time Google search suggestions...")
        for q in keywords[:6]:
            suggs = self.scrape_live_suggestions(q, geo=geo)
            all_results.extend(suggs)
            time.sleep(0.2)

        # 2. Web search trending snippets (finds specific spot names)
        console.print("  → Fetching web trend snippets & spot mentions...")
        snippets = self.scrape_web_trending_snippets(category, location)
        all_results.extend(snippets)

        # 3. pytrends rising search queries
        console.print("  → Checking Google Trends rising queries...")
        for kw in keywords[:2]:
            try:
                related = self.scrape_pytrends_related(kw, geo)
                all_results.extend(related)
                time.sleep(delay)
            except Exception:
                pass

        console.print(f"[green]✔ Google Trends & Search: collected {len(all_results)} records.[/green]")
        return all_results
