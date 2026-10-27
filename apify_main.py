"""
apify_main.py

Apify Actor entry point for the Trending Places & Spots Scraper.

Reads input from the Apify key-value store, runs the multi-source scraping
pipeline (Instagram, Facebook, Google Trends, Google Maps, OpenStreetMap),
and pushes one flat record per trending place into the default dataset.

Run locally with Apify CLI:
    apify run

Deploy to Apify:
    apify push
"""

import asyncio
import os
import sys
from typing import Any, Dict

# Add project root to path so we can import search_engine
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from apify import Actor
except ImportError:
    Actor = None  # type: ignore[assignment]

from search_engine import run_spot_search

# Detect whether we are running on the Apify platform (vs local CLI).
IS_AT_HOME = os.environ.get("APIFY_IS_AT_HOME", "").lower() == "true"

VALID_PIPELINES = ("social", "optimized", "google_maps")
VALID_SOURCES = {
    "venues",
    "google",
    "google_maps",
    "instagram",
    "facebook",
    "overpass",
    "reddit",
}


def _validate_input(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize Actor input."""
    category = str(input_data.get("category") or "restaurants").strip() or "restaurants"
    location = str(input_data.get("location") or "India").strip() or "India"

    pipeline = input_data.get("pipeline") or "social"
    if pipeline not in VALID_PIPELINES:
        pipeline = "social"

    # Default sources are the pure social and search signals (Instagram, Facebook, Google Trends).
    # OpenStreetMap (venues) and Google Maps are opt-in verified POI sources.
    default_sources = ["instagram", "facebook", "google"]
    raw_sources = input_data.get("sources") or default_sources
    if isinstance(raw_sources, str):
        raw_sources = [raw_sources]
    sources = []
    for source in raw_sources:
        key = str(source).strip().lower()
        if key in VALID_SOURCES and key not in sources:
            sources.append(key)
    if not sources:
        sources = list(default_sources)

    try:
        max_spots = int(input_data.get("max_spots") or 50)
    except (TypeError, ValueError):
        max_spots = 50
    max_spots = max(1, min(max_spots, 200))

    return {
        "category": category,
        "location": location,
        "sources": sources,
        "pipeline": pipeline,
        "max_spots": max_spots,
    }


def _configure_instagram_cookies(cookies: Any) -> None:
    """Persist optional Instagram cookies for authenticated Reel downloads."""
    if not cookies or not str(cookies).strip():
        return
    cookies_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "data", "instagram_cookies.txt"
    )
    os.makedirs(os.path.dirname(cookies_path), exist_ok=True)
    with open(cookies_path, "w", encoding="utf-8") as handle:
        handle.write(str(cookies).strip())
    os.environ["INSTAGRAM_COOKIES_FILE"] = cookies_path


async def _configure_proxy(actor_input: Dict[str, Any]) -> None:
    """Expose an Apify proxy URL to the Playwright scrapers.

    IMPORTANT: Do NOT set HTTP_PROXY/HTTPS_PROXY globally - that would route
    the apify_client's own API requests through the proxy and fail. Instead the
    URL is exposed via APP_PROXY_URL so individual scrapers opt in.
    """
    if Actor is None:
        return
    proxy_input = actor_input.get("proxyConfiguration")
    try:
        proxy_cfg = await Actor.create_proxy_configuration(actor_proxy_input=proxy_input)
        if not proxy_cfg:
            return
        proxy_url = await proxy_cfg.new_url()
        if proxy_url:
            os.environ["APP_PROXY_URL"] = proxy_url
            Actor.log.info("Apify proxy URL exposed via APP_PROXY_URL for scrapers.")
    except Exception as exc:  # pragma: no cover - proxy is best-effort
        Actor.log.warning(f"Proxy setup skipped: {exc}")


def _dataset_records(spots, params) -> list:
    """Build flat, export-friendly dataset records (one per place)."""
    records = []
    for spot in spots:
        record = {
            "search_category": params["category"],
            "search_location": params["location"],
        }
        record.update(spot)
        records.append(record)
    return records


async def main() -> None:
    """Apify Actor entry point."""
    if Actor is None:
        print("apify SDK is not installed. Run: pip install apify")
        sys.exit(1)

    async with Actor:
        actor_input = await Actor.get_input() or {}
        params = _validate_input(actor_input)

        _configure_instagram_cookies(actor_input.get("instagram_cookies"))
        await _configure_proxy(actor_input)

        Actor.log.info(f"Starting search: {params['category']} in {params['location']}")
        Actor.log.info(f"Pipeline: {params['pipeline']}, Sources: {params['sources']}")

        try:
            # run_spot_search is synchronous and CPU/IO heavy. Run it in a
            # worker thread so the Actor's event loop (and its internal API
            # calls/timeout watchdog) keeps working during long scrapes.
            result = await asyncio.to_thread(
                run_spot_search,
                category=params["category"],
                location=params["location"],
                sources=params["sources"],
                pipeline=params["pipeline"],
                # On Apify the container disk is ephemeral - results belong in
                # the dataset / key-value store, not on local disk.
                save_to_disk=not IS_AT_HOME,
            )

            spots = (result.get("spots") or [])[: params["max_spots"]]

            summary = {
                "category": params["category"],
                "location": params["location"],
                "sources": params["sources"],
                "source_counts": result.get("source_counts", {}),
                "pipeline": params["pipeline"],
                "total_spots": len(spots),
                "total_raw_records": result.get("total_raw_records", 0),
                "scraped_at": result.get("scraped_at"),
            }

            # Push one flat item per spot to the default dataset, so JSON/CSV/
            # Excel exports are clean and tabular.
            if spots:
                await Actor.push_data(_dataset_records(spots, params))

            # Full run summary (including zero-result runs) goes to the KV store.
            await Actor.set_value("OUTPUT", {**summary, "spots": spots})

            if spots:
                Actor.log.info(
                    f"Search complete: {len(spots)} spots found for "
                    f"{params['category']} in {params['location']}"
                )
            else:
                Actor.log.warning(
                    "Search finished with 0 spots. Try a broader category/location, "
                    "enable more sources, or use an Apify proxy."
                )

        except Exception as exc:
            Actor.log.exception(f"Search failed: {exc}")
            raise


if __name__ == "__main__":
    asyncio.run(main())
