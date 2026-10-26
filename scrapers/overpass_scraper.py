"""
scrapers/overpass_scraper.py

Queries OpenStreetMap Overpass API for amenities (restaurants, cafes, parks, etc.)
around a given location. No headless browser, no API key, returns structured POI
records in under a second.

Record shape (matches other scrapers for place_extractor.py):
    {
        "source": "overpass",
        "type": "place_venue",
        "spot": "<place name>",
        "venue_type": "Restaurant / Cafe / ...",
        "text": "Human readable context",
        "value": 88,
        "lat": <float>,           # optional
        "lon": <float>,           # optional
        "address": "...",         # optional
        "scraped_at": "ISO timestamp",
    }
"""

import json
import urllib.request
import urllib.parse
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple

from rich.console import Console

console = Console(legacy_windows=False)

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.nchc.org.tw/api/interpreter",
]

# Map user-facing category -> OSM amenity value
AMENITY_MAP = {
    "restaurant": "restaurant",
    "restaurants": "restaurant",
    "dine in": "restaurant",
    "dining": "restaurant",
    "cafe": "cafe",
    "cafes": "cafe",
    "coffee": "cafe",
    "coffee shop": "cafe",
    "park": "park",
    "parks": "park",
    "garden": "park",
    "gardens": "park",
    "fast food": "fast_food",
    "pub": "pub",
    "bar": "bar",
    "hotel": "hotel",
    "resort": "resort",
    "tourism": "tourism",
    "attraction": "attraction",
    "landmark": "attraction",
}


class OverpassScraper:
    """Fetch verified POIs from OpenStreetMap via Overpass API."""

    def __init__(self, config: Dict):
        self.config = config
        self.rate_config = config.get("rate_limits", {})

    def _geocode(self, location: str) -> Optional[Tuple[float, float]]:
        """Resolve a location name to lat/lon using Nominatim."""
        if not location or location.lower() in ("world", "global", "worldwide", "all"):
            return None
        url = "https://nominatim.openstreetmap.org/search"
        params = urllib.parse.urlencode(
            {"q": location, "format": "json", "limit": 1}
        )
        req = urllib.request.Request(
            f"{url}?{params}",
            headers={
                "User-Agent": "SocialMediaScraper/2.5 (contact@velocityprojects.org)"
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                if data:
                    return float(data[0]["lat"]), float(data[0]["lon"])
        except Exception as e:
            console.print(f"[yellow]  ! Overpass geocode notice for '{location}': {e}[/yellow]")
        return None

    def _overpass_query(
        self, lat: float, lon: float, amenity: str, radius: int = 5000
    ) -> List[Dict[str, Any]]:
        """Run Overpass API query for amenities around a coordinate.
        Tries multiple endpoints with retries if one times out."""
        query = f"""[out:json][timeout:25];
(
  node["amenity"="{amenity}"](around:{radius},{lat},{lon});
  way["amenity"="{amenity}"](around:{radius},{lat},{lon});
);
out center tags limit 50;
"""
        post_data = urllib.parse.urlencode({"data": query}).encode("utf-8")
        headers = {
            "User-Agent": "SocialMediaScraper/2.5",
            "Content-Type": "application/x-www-form-urlencoded",
        }
        results: List[Dict[str, Any]] = []

        last_error = None
        for endpoint in OVERPASS_ENDPOINTS:
            req = urllib.request.Request(
                endpoint,
                data=post_data,
                headers=headers,
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=45) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    for element in data.get("elements", []):
                        tags = element.get("tags", {}) or {}
                        name = tags.get("name")
                        if not name:
                            continue
                        lat_val = element.get("lat") or (element.get("center") or {}).get("lat")
                        lon_val = element.get("lon") or (element.get("center") or {}).get("lon")

                        street = tags.get("addr:street", "")
                        house = tags.get("addr:housenumber", "")
                        address = f"{street} {house}".strip() if street or house else ""

                        results.append(
                            {
                                "source": "overpass",
                                "type": "place_venue",
                                "spot": name.strip(),
                                "venue_type": tags.get("amenity", "Venue").title(),
                                "text": f"Verified {tags.get('amenity', 'venue')} from OpenStreetMap"
                                + (f" at {address}" if address else ""),
                                "value": 88,
                                "lat": lat_val,
                                "lon": lon_val,
                                "address": address,
                                "scraped_at": datetime.utcnow().isoformat(),
                            }
                    )
                    if results:
                        console.print(f"[green]  ✔ Overpass ({endpoint}): {len(results)} places[/green]")
                        return results
            except Exception as e:
                last_error = e
                console.print(f"[yellow]  ! Overpass ({endpoint}) notice: {e}[/yellow]")
                continue

        if last_error:
            console.print(f"[yellow]  ! Overpass all endpoints failed: {last_error}[/yellow]")
        return results

    def run(self, category: str = "restaurants", location: str = "") -> List[Dict[str, Any]]:
        """Main entry: geocode location, query Overpass, return normalized records."""
        cat = (category or "restaurants").strip()
        loc = (location or "India").strip()
        console.print(f"[cyan]🗺️  Overpass API: '{cat}' around '{loc}'[/cyan]")

        amenity = AMENITY_MAP.get(cat.lower(), cat.lower().split()[0] if cat.split() else "restaurant")

        coords = self._geocode(loc)
        if not coords:
            console.print("[yellow]  ⚠ Could not geocode location; skipping Overpass.[/yellow]")
            return []

        lat, lon = coords
        results = self._overpass_query(lat, lon, amenity)
        console.print(f"[green]✔ Overpass API: collected {len(results)} places.[/green]")
        return results
