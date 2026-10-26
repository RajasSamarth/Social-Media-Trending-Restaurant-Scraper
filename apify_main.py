"""
apify_main.py

Apify Actor entry point for the Social Media Places Scraper.

This wraps the existing search_engine.py pipeline so it can run as an Apify Actor.
Input is read from Apify's key-value store, results are pushed to the Apify Dataset.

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


def _validate_input(input_data: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize Actor input."""
    category = input_data.get("category", "restaurants") or "restaurants"
    location = input_data.get("location", "India") or "India"
    sources = input_data.get("sources") or ["instagram", "facebook", "google"]
    pipeline = input_data.get("pipeline", "social") or "social"
    max_spots = input_data.get("max_spots", 50) or 50

    # Validate pipeline choice
    if pipeline not in ("social", "optimized", "google_maps"):
        pipeline = "social"

    # Validate sources
    valid_sources = {"venues", "google", "google_maps", "instagram", "facebook", "overpass"}
    sources = [s for s in sources if s in valid_sources]
    if not sources:
        sources = ["instagram", "facebook", "google"]

    # Clamp max_spots
    try:
        max_spots = int(max_spots)
    except (TypeError, ValueError):
        max_spots = 50
    max_spots = max(1, min(max_spots, 200))

    return {
        "category": str(category).strip(),
        "location": str(location).strip(),
        "sources": sources,
        "pipeline": pipeline,
        "max_spots": max_spots,
    }


async def main() -> None:
    """Apify Actor entry point."""
    if Actor is None:
        print("apify-sdk not installed. Run: pip install apify-sdk")
        sys.exit(1)

    async with Actor:
        # Read input from Apify
        actor_input = await Actor.get_input() or {}
        params = _validate_input(actor_input)

        # Configure Instagram cookies if provided
        ig_cookies = actor_input.get("instagram_cookies")
        if ig_cookies and str(ig_cookies).strip():
            cookies_path = os.path.join(
                os.path.dirname(os.path.abspath(__file__)), "data", "instagram_cookies.txt"
            )
            os.makedirs(os.path.dirname(cookies_path), exist_ok=True)
            with open(cookies_path, "w", encoding="utf-8") as f:
                f.write(str(ig_cookies).strip())
            os.environ["INSTAGRAM_COOKIES_FILE"] = cookies_path
            Actor.log.info("Instagram cookies configured for authenticated Reel downloads.")

        # Setup Apify proxy if available.
        # IMPORTANT: Do NOT set HTTP_PROXY/HTTPS_PROXY globally here — that causes
        # the apify_client to route its own API requests through the proxy, which
        # fails with "Access to private IP addresses is not allowed." Instead, expose
        # the URL via APP_PROXY_URL so individual Playwright scrapers can opt in.
        proxy_url = None
        try:
            proxy_cfg = await Actor.create_proxy_configuration()
            if proxy_cfg:
                proxy_url = await proxy_cfg.new_url()
                if proxy_url:
                    os.environ["APP_PROXY_URL"] = proxy_url
                    Actor.log.info("Apify proxy URL exposed via APP_PROXY_URL for scrapers.")
        except Exception:
            pass

        Actor.log.info(f"Starting search: {params['category']} in {params['location']}")
        Actor.log.info(f"Pipeline: {params['pipeline']}, Sources: {params['sources']}")

        try:
            # Run the existing search engine pipeline.
            # On Apify, skip local disk writes (ephemeral container) — results go
            # to the Apify Dataset via push_data() instead.
            result = run_spot_search(
                category=params["category"],
                location=params["location"],
                sources=params["sources"],
                pipeline=params["pipeline"],
                save_to_disk=not IS_AT_HOME,
            )

            # Cap results to max_spots
            spots = result.get("spots", [])[: params["max_spots"]]

            # Prepare output record
            output_record = {
                "category": params["category"],
                "location": params["location"],
                "sources": params["sources"],
                "pipeline": params["pipeline"],
                "total_spots": len(spots),
                "total_raw_records": result.get("total_raw_records", 0),
                "scraped_at": result.get("scraped_at"),
                "spots": spots,
            }

            # Push items to default dataset (tabular format for clean CSV/Excel/JSON export).
            # Wrap in try/except so a storage/network hiccup never crashes the actor.
            try:
                if spots:
                    dataset_records = [
                        {
                            "search_category": params["category"],
                            "search_location": params["location"],
                            **spot,
                        }
                        for spot in spots
                    ]
                    await Actor.push_data(dataset_records)
                else:
                    await Actor.push_data(output_record)
            except Exception as push_exc:
                Actor.log.warning(f"push_data failed (non-fatal): {push_exc}")

            # Persist full summary to default Key-Value Store under 'OUTPUT'
            try:
                await Actor.set_value("OUTPUT", output_record)
            except Exception as kv_exc:
                Actor.log.warning(f"set_value OUTPUT failed (non-fatal): {kv_exc}")

            Actor.log.info(
                f"Search complete: {len(spots)} spots found for "
                f"{params['category']} in {params['location']}"
            )

        except Exception as exc:
            Actor.log.exception(f"Search failed: {exc}")
            raise


if __name__ == "__main__":
    asyncio.run(main())
