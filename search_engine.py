"""
search_engine.py

Orchestrates the dynamic trending places & spots pipeline across:
  - Verified POI & Venue Engine (OpenStreetMap Nominatim, Event Venues & Grounds, Wikipedia Sights)
  - Google Trends & Search Suggestions
  - Instagram Explore
  - Facebook Search
  - spaCy NLP Spot Extraction & Deduplication
  - CSV & JSON Data Storage
"""

import sys
import json
import time
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from concurrent.futures import ThreadPoolExecutor, as_completed

# Ensure UTF-8 output on Windows consoles
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box

from scrapers.venue_spot_scraper import VenueSpotScraper
from scrapers.google_trends_scraper import GoogleTrendsScraper
from scrapers.google_maps_scraper import GoogleMapsScraper
from scrapers.instagram_scraper import InstagramScraper
from scrapers.facebook_scraper import FacebookScraper
from scrapers.reddit_scraper import RedditScraper
from scrapers.overpass_scraper import OverpassScraper
from scrapers.media_processor import cleanup_all_temp_files
from place_extractor import PlaceExtractor
from storage import DataStorage

console = Console(legacy_windows=False)

CONFIG_PATH = Path(__file__).parent / "config.json"


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _run_source_job(name: str, fn: callable) -> List[Dict[str, Any]]:
    """Run a single scraper job and return its raw records."""
    return fn()


def run_spot_search(
    category: str = "restaurants",
    location: str = "India",
    sources: Optional[List[str]] = None,
    pipeline: str = "social",
    use_llm: bool = False,
    save_to_disk: bool = True,
) -> Dict[str, Any]:
    """
    Executes a complete dynamic search for trending spots matching
    the user's specified category and location.

    pipeline:
        "social"     - Social-first pipeline: instagram + facebook + google
                       (top priority: live posts, reels, check-ins, recommendations)
        "optimized"  - Same as social (no static OSM/map data, no browser
                       google_maps scraping)
        "google_maps" - Full pipeline: instagram + facebook + google_maps +
                        venues + google (includes browser scraping + static POIs)
    """
    config = load_config()

    # Pipeline-based defaults when no explicit sources are provided.
    # Social sources (instagram, facebook) are top priority for trending data —
    # these are what users actually browse to find trending restaurants & spots.
    # Google Trends adds live search context; Google Maps adds verified ratings.
    # Overpass is intentionally NOT in the defaults (public instances are
    # unreliable from India). Add it manually with --sources overpass if needed.
    if pipeline in ("social", "optimized"):
        sources = sources or ["instagram", "facebook", "google_maps", "google", "reddit"]
    else:
        sources = sources or ["instagram", "facebook", "google_maps", "google", "venues", "reddit"]

    loc_display = location.strip() if location.strip() else "Global / Worldwide"
    cat_display = category.strip() if category.strip() else "Trending Spots"

    try:
        console.print(Panel.fit(
            f"[bold cyan]Trending Spots Search Engine[/bold cyan]\n"
            f"Category: [bold yellow]{cat_display}[/bold yellow]\n"
            f"Location: [bold yellow]{loc_display}[/bold yellow]\n"
            f"Sources: [dim]{', '.join(sources)}[/dim]\n"
            f"Started: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            border_style="cyan",
            box=box.ROUNDED,
        ))
    except Exception:
        print(f"--- Search: Category='{cat_display}', Location='{loc_display}' ---")

    all_raw_records = []

    # Build the list of (source_name, scraper_callable) to run.
    # Each source is independent and I/O bound, so we run them concurrently.
    source_jobs: List[Tuple[str, callable]] = []

    use_venues = (
        "venues" in sources
        or "poi" in sources
        or "places" in sources
    )
    if use_venues:
        source_jobs.append(
            ("venues", lambda: VenueSpotScraper(config).run(category=cat_display, location=location))
        )

    if "google_maps" in sources or "maps" in sources:
        source_jobs.append(
            ("google_maps", lambda: GoogleMapsScraper(config).run(category=cat_display, location=location))
        )

    if "overpass" in sources:
        source_jobs.append(
            ("overpass", lambda: OverpassScraper(config).run(category=cat_display, location=location))
        )

    if "google" in sources:
        source_jobs.append(
            ("google", lambda: GoogleTrendsScraper(config).run(category=cat_display, location=location))
        )

    if "instagram" in sources:
        source_jobs.append(
            ("instagram", lambda: InstagramScraper(config, use_llm=use_llm).run(category=cat_display, location=location))
        )

    if "facebook" in sources:
        source_jobs.append(
            ("facebook", lambda: FacebookScraper(config).run(category=cat_display, location=location))
        )

    if "reddit" in sources:
        source_jobs.append(
            ("reddit", lambda: RedditScraper(config).run_sync(category=cat_display, location=location))
        )

    # Per-source hard timeout (seconds).  On Apify the actor timeout is usually
    # 3600 s; we guard each scraper individually so one slow source cannot block
    # the rest.  Instagram / Facebook / Google Maps browser scrapes are the most
    # likely to hang (datacenter IP blocks, consent pages, etc.).
    _SOURCE_TIMEOUT = {
        "instagram": 120,
        "facebook":  90,
        "google_maps": 180,
        "google":     60,
        "venues":     60,
        "reddit":     60,
        "overpass":   60,
    }
    _DEFAULT_TIMEOUT = 90

    # Run independent scrapers concurrently (max 4 workers to respect rate limits).
    with ThreadPoolExecutor(max_workers=min(4, len(source_jobs) or 1)) as executor:
        future_to_name = {
            executor.submit(_run_source_job, name, fn): name for name, fn in source_jobs
        }
        for future in as_completed(future_to_name):
            name = future_to_name[future]
            timeout = _SOURCE_TIMEOUT.get(name, _DEFAULT_TIMEOUT)
            try:
                records = future.result(timeout=timeout)
                if records:
                    all_raw_records.extend(records)
                    print(f"[green]✔ {name}: collected {len(records)} records.[/green]")
                print()
            except TimeoutError:
                print(f"[!] {name} scraper timed out after {timeout}s — skipping.")
            except Exception as e:
                print(f"[!] {name} scraper notice: {e}")

    # 5. Spot Extraction & NLP Ranking
    extractor = PlaceExtractor(config, location=location)
    ranked_spots = extractor.process(
        all_raw_records,
        category=cat_display,
        location=location,
    )

    # 6. Save Results (skip local disk writes when running on Apify — ephemeral container)
    if save_to_disk:
        try:
            storage = DataStorage(config)
            paths = storage.save_search_run(
                spots=ranked_spots,
                raw_records=all_raw_records,
                category=cat_display,
                location=loc_display,
                sources=sources,
            )
        except Exception as storage_exc:
            print(f"[!] Local disk save notice (non-fatal): {storage_exc}")
            paths = {}
    else:
        paths = {}

    # Clean up any leftover temp files from OCR/video processing
    cleanup_all_temp_files()

    return {
        "status": "ok",
        "category": cat_display,
        "location": loc_display,
        "total_spots": len(ranked_spots),
        "total_raw_records": len(all_raw_records),
        "spots": ranked_spots,
        "scraped_at": datetime.utcnow().isoformat(),
        "files": {
            "spots_json": str(paths["spots_path"]),
            "session_csv": str(paths["session_csv_path"]),
            "session_csv_filename": paths.get("session_csv_filename", ""),
            "raw_json": str(paths["raw_path"]),
            "cumulative_csv": str(storage.data_dir / "places_all.csv"),
            "csv": str(paths["session_csv_path"]),
        },
    }
