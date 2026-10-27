"""
scrapers/google_maps_scraper.py

Wrapper that runs the Scrapy Google Maps spider and normalizes its output
into the same record shape used by the other scrapers (venue_spot_scraper,
google_trends_scraper, etc.) so place_extractor.py can consume it
seamlessly.

Record shape expected by place_extractor:
    {
        "source": "google_maps",
        "type": "place_venue",
        "spot": "<place name>",            # <- used for ranking/dedup
        "venue_type": "Restaurant / Cafe", # <- context label
        "text": "Human readable context",  # <- sample_context
        "value": 88,                       # <- base trend value (0-100)
        "scraped_at": "ISO timestamp",
        # Google Maps-specific extras (preserved but not required):
        "address": "...",
        "rating": "...",
        "reviews": "...",
        "place_url": "...",
    }
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any

from rich.console import Console

console = Console()

SPIDER_MODULE = Path(__file__).parent / "google_maps_spider.py"


class GoogleMapsScraper:
    """Scrapy-backed Google Maps places scraper.

    Runs `scrapy runspider google_maps_spider.py` as a subprocess so the
    Twisted reactor is fully isolated per search (safe to call repeatedly
    from the FastAPI dashboard and the CLI).
    """

    def __init__(self, config: Dict):
        self.config = config
        gm_cfg = config.get("google_maps", {})
        self.max_results = gm_cfg.get("max_results", 25)
        self.headless = gm_cfg.get("headless", True)
        self.user_data_dir = gm_cfg.get("user_data_dir", None)
        # Each enriched listing costs a detail-page visit (~2-4s), so the
        # subprocess budget must scale with max_results. A fixed 180s cap
        # silently returned [] on every full-size run.
        self.timeout_sec = int(
            gm_cfg.get("timeout_sec") or max(240, self.max_results * 15)
        )
        self.rate_config = config.get("rate_limits", {})

    # ------------------------------------------------------------------
    # Public API - mirrors other scrapers: run(category, location)
    # ------------------------------------------------------------------
    def run(self, category: str = "restaurants", location: str = "India") -> List[Dict[str, Any]]:
        cat = (category or "restaurants").strip()
        loc = (location or "India").strip()
        console.print(f"[cyan]ðŸ—ºï¸  Google Maps: '{cat}' in '{loc}'[/cyan]")

        records = self._run_spider(cat, loc)
        if not records:
            # Fallback to direct Playwright scrape if Scrapy subprocess produced no records
            records = self._run_playwright_direct(cat, loc)

        normalized = [self._normalize_record(r) for r in records if r]
        console.print(f"[green]âœ” Google Maps: collected {len(normalized)} places.[/green]")
        return normalized

    def _run_playwright_direct(self, category: str, location: str) -> List[Dict[str, Any]]:
        """Direct Playwright scraper fallback if Scrapy subprocess yields no records."""
        try:
            import asyncio
            from urllib.parse import quote
            from scrapers.google_maps_spider import GoogleMapsSpider
            spider = GoogleMapsSpider(
                category=category,
                location=location,
                max_results=self.max_results,
                headless=self.headless,
                user_data_dir=self.user_data_dir,
            )
            query = quote(f"{category} in {location}")
            target_url = f"https://www.google.com/maps/search/{query}/?hl=en"
            return asyncio.run(spider._scrape_with_playwright(target_url))
        except Exception as exc:
            console.print(f"[dim]  ! Google Maps direct scrape notice: {exc}[/dim]")
            return []

    # ------------------------------------------------------------------
    # Subprocess execution
    # ------------------------------------------------------------------
    def _run_spider(self, category: str, location: str) -> List[Dict[str, Any]]:
        if not SPIDER_MODULE.exists():
            console.print(f"[yellow]  ! Spider module not found: {SPIDER_MODULE}[/yellow]")
            return []

        # NOTE: do NOT use %TEMP% here. In this environment Scrapy's feed
        # export to the system temp dir silently produces no file, which
        # made every run look like "Google blocked us" (0 places). Keep the
        # feed inside the project so the file is always readable.
        out_dir = Path.cwd() / "data" / "tmp"
        out_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = out_dir / f"gm_{os.getpid()}_{int(time.time())}.json"

        cmd = [
            sys.executable, "-m", "scrapy", "runspider",
            str(SPIDER_MODULE),
            "-a", f"category={category}",
            "-a", f"location={location}",
            "-a", f"max_results={self.max_results}",
            "-a", f"headless={self.headless}",
        ]
        if self.user_data_dir:
            cmd.append("-a")
            cmd.append(f"user_data_dir={self.user_data_dir}")

        cmd.extend([
            # -O (capital) overwrites; -o appends and fails on a fresh path.
            "-O", str(tmp_path),
            "-s", "FEED_EXPORT_ENCODING=utf-8",
            "-s", "LOG_LEVEL=WARNING",
            "--nolog",
        ])

        try:
            result = subprocess.run(
                cmd,
                cwd=str(Path(__file__).parent.parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=self.timeout_sec,
            )
            if result.returncode != 0:
                console.print(f"[yellow]  ! Scrapy exited {result.returncode}[/yellow]")
                if result.stderr.strip():
                    console.print(f"[dim]{result.stderr.strip()[:500]}[/dim]")
                # Don't return early â€” scrapy may still have written the output file.
        except subprocess.TimeoutExpired:
            console.print("[yellow]  ! Scrapy scrape timed out.[/yellow]")
            return []
        except FileNotFoundError:
            console.print(
                "[yellow]  ! `scrapy` not installed. Run: pip install scrapy[/yellow]"
            )
            return []

        # Scrapy -o writes a JSON array (or [] when empty).
        if not tmp_path.exists():
            return []

        try:
            with open(tmp_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
            if not content:
                return []
            data = json.loads(content)
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, ValueError, FileNotFoundError) as e:
            console.print(f"[yellow]  ! Failed to parse scrapy output JSON: {e}[/yellow]")
            return []
        finally:
            try:
                tmp_path.unlink(missing_ok=True)  # type: ignore[arg-type]
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Normalization into the common record shape
    # ------------------------------------------------------------------
    def _normalize_record(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        # The spider emits business_name/full_address/total_reviews/
        # google_maps_link; older callers may pass name/address/reviews/
        # place_url. Accept both shapes.
        def _s(value) -> str:
            if value is None:
                return ""
            return str(value).strip()

        name = _s(raw.get("name")) or _s(raw.get("business_name"))
        if not name:
            return {}

        address = _s(raw.get("address")) or _s(raw.get("full_address"))
        rating = _s(raw.get("rating"))
        if "(" in rating:  # "4.5 (4438 reviews)" -> "4.5"
            rating = rating.split("(", 1)[0].strip()
        reviews = _s(raw.get("reviews")) or _s(raw.get("total_reviews"))
        place_url = _s(raw.get("place_url")) or _s(raw.get("google_maps_link"))
        phone = _s(raw.get("phone")) or _s(raw.get("phone_number"))
        website = _s(raw.get("website"))
        hours = _s(raw.get("hours")) or _s(raw.get("opening_hours"))
        category = _s(raw.get("category"))

        # Venue type hint from category, kept generic.
        venue_type = "Google Maps Place"

        # Build a human-readable context line.
        context_parts = [p for p in [address, rating, reviews] if p]
        context = f"Google Maps place: {name}" + (f" - {' | '.join(context_parts)}" if context_parts else "")
        if place_url:
            context += f" ({place_url})"

        # Derive a base trend value from rating if available.
        value = self._value_from_rating(rating)

        return {
            "source": "google_maps",
            "type": "place_venue",
            "spot": name,
            "venue_type": venue_type,
            "text": context,
            "value": value,
            "scraped_at": raw.get("scraped_at") or datetime.now(timezone.utc).isoformat(),
            "address": address,
            "rating": rating,
            "reviews": reviews,
            "place_url": place_url,
            "phone": phone,
            "website": website,
            "hours": hours,
            "category": category,
            "latitude": raw.get("latitude"),
            "longitude": raw.get("longitude"),
        }

    @staticmethod
    def _value_from_rating(rating: str) -> int:
        """Convert a Google Maps rating string into a 0-100 base value."""
        if not rating:
            return 80
        try:
            # Handle "4.5", "4.5 (120 reviews)", "4.5â˜…"
            m = re.search(r"(\d+(?:\.\d+)?)", rating)
            if not m:
                return 80
            stars = float(m.group(1))
            # Map 1-5 stars -> 60-95 value
            return int(min(95, max(60, 60 + (stars - 1) * 8.75)))
        except (ValueError, TypeError):
            return 80


# Allow `python scrapers/google_maps_scraper.py` for quick smoke tests.
if __name__ == "__main__":  # pragma: no cover
    import json as _json

    import re  # noqa: E402  (used above in _value_from_rating; imported here for the guard)

    from rich.console import Console as _C

    _c = _C()
    config = {"google_maps": {"max_results": 10}, "rate_limits": {}}
    scraper = GoogleMapsScraper(config)
    spots = scraper.run(category="cafes", location="Nagpur")
    _c.print(_json.dumps(spots, indent=2, ensure_ascii=False)[:2000])

