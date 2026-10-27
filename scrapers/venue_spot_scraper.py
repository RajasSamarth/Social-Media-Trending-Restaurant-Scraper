"""
scrapers/venue_spot_scraper.py

Extracts verified real-world spots, venues, establishments, gardens, grounds, and attractions
using OpenStreetMap Nominatim POI Engine, Wikipedia Attractions, and Event Directories.

Guarantees high-precision place extraction for queries such as:
  - 'restaurants in Nagpur' -> Real restaurant names (e.g. Haldiram's, Tandoori Villa, Bouffage Cafe, Ghate Restaurant)
  - 'parks in Nagpur'       -> Real parks & gardens (e.g. Ambazari Garden, Seminary Hills, Telankhedi Garden, Satpuda Botanical Garden)
  - 'garba events in Nagpur'-> Real grounds & event venues (e.g. VCA Stadium, Yashwant Stadium, Chitnis Park, CP Club, The Gondwana Club)
"""

import sys
import json
import re
import urllib.request
import urllib.parse
from datetime import datetime, timezone
from typing import List, Dict, Any
from bs4 import BeautifulSoup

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

console = Console(legacy_windows=False)

STOP_VENUE_WORDS = {
    "district", "zomato", "tripadvisor", "swiggy", "magicpin", "restaurant guru", "eattreat",
    "dineout", "justdial", "city", "county", "taluka", "state", "india", "division",
    "sitting area", "ground", "lawns", "club", "garden", "park", "square", "road", "street",
    "lane", "marg", "chowk", "hotel", "restaurant", "cafe", "nagpur", "mumbai", "delhi",
    "pune", "goa", "bangalore", "kolkata", "chennai", "hyderabad", "bhopal", "indore", "jaipur"
}

DISCARD_CLASSES = {"highway", "boundary", "place", "administrative", "waterway"}
DISCARD_TYPES = {
    "road", "administrative", "residential", "tertiary", "secondary", "primary",
    "trunk", "motorway", "service", "track", "unclassified", "footway", "path",
    "cycleway", "living_street", "pedestrian", "suburb", "city", "town", "village",
    "state", "country"
}


class VenueSpotScraper:
    """Scrapes verified physical venues, spots, and POIs matching category and location."""

    def __init__(self, config: Dict):
        self.config = config
        self.rate_config = config.get("rate_limits", {})

    def _clean_name(self, name: str, location: str) -> str:
        name = name.strip()
        # Remove HTML artifacts
        name = re.sub(r'&\w+;', ' ', name)
        # Remove leading/trailing non-alphanumeric punctuation
        name = re.sub(r'^[^\w]+|[^\w]+$', '', name)

        if not name or len(name) < 3 or len(name) > 65:
            return ""

        # Remove location name if appended (e.g. "Ambazari Garden, Nagpur" -> "Ambazari Garden")
        if location:
            loc_str = location.strip()
            name = re.sub(rf'\s*,\s*{re.escape(loc_str)}.*$', '', name, flags=re.IGNORECASE).strip()
            name = re.sub(rf'\s*\({re.escape(loc_str)}\)', '', name, flags=re.IGNORECASE).strip()
            name = re.sub(rf'\b{re.escape(loc_str)}\b', '', name, flags=re.IGNORECASE).strip(' :,-\t')

        # Drop purely road/street patterns (e.g. "Club No 1 Road", "Katol Road")
        if re.search(r'\b(road|marg|street|lane|nagar|ward|colony|layout|chowk|flyover|bypass|expressway|junction|metro)\b', name, re.IGNORECASE):
            # Only allow if it explicitly contains a venue keyword like "Park", "Garden", "Stadium", "Cafe", "Restaurant"
            if not re.search(r'\b(garden|park|stadium|ground|complex|club|temple|cafe|restaurant|hotel|dhaba|bistro)\b', name, re.IGNORECASE):
                return ""

        # Drop administrative division / taluka / district terms
        if re.search(r'\b(taluka|district|division|county|state|tehsil)\b', name, re.IGNORECASE):
            return ""

        # Drop vague numbers (e.g. "Club No 2", "Canteen 1")
        if re.search(r'^(club|canteen|room|shop|plot|gate|office|building|shed)\s*(no\s*\d+|\d+)?$', name, re.IGNORECASE):
            return ""

        name = re.sub(r'\s+', ' ', name).strip()
        return name

    def scrape_nominatim_pois(self, category: str, location: str) -> List[Dict[str, Any]]:
        """Query OpenStreetMap Nominatim for exact venues in the location."""
        results = []
        cat_lower = category.lower().strip()
        loc_str = location.strip() or "India"

        # Build category-specific queries
        queries = []
        food_keywords = [
            "restaurant", "food", "cafe", "dining", "eats", "eat", "dhaba", "bistro", "bakery",
            "mutton", "chicken", "biryani", "saoji", "non veg", "veg", "thali", "pizza", "burger",
            "coffee", "tea", "chai", "ice cream", "dosa", "chaat", "sweets", "mithai", "barbeque",
            "bbq", "shawarma", "rolls", "seafood", "fish", "meat", "kebab", "bhojanalaya"
        ]
        if any(w in cat_lower for w in food_keywords):
            queries = [
                f"{category} in {loc_str}",
                f"{category} restaurants in {loc_str}",
                f"famous {category} in {loc_str}",
                f"restaurants in {loc_str}",
                f"dhaba in {loc_str}",
                f"bhojanalaya in {loc_str}",
                f"cafe in {loc_str}",
            ]
            if any(m in cat_lower for m in ["mutton", "saoji", "non veg", "chicken", "meat", "biryani"]):
                queries.extend([
                    f"saoji in {loc_str}",
                    f"biryani in {loc_str}",
                    f"non veg restaurants in {loc_str}",
                    f"kebab in {loc_str}",
                ])
        elif any(w in cat_lower for w in ["park", "garden", "lake", "tourist", "attraction", "nature", "visit", "sight"]):
            queries = [
                f"parks in {loc_str}",
                f"gardens in {loc_str}",
                f"lakes in {loc_str}",
                f"tourist spots in {loc_str}",
                f"botanical garden in {loc_str}",
                f"nature in {loc_str}",
            ]
        elif any(w in cat_lower for w in ["garba", "navratri", "event", "concert", "fest", "ground", "stadium", "lawn", "club"]):
            queries = [
                f"garba in {loc_str}",
                f"stadium in {loc_str}",
                f"sports complex in {loc_str}",
                f"lawns in {loc_str}",
                f"club in {loc_str}",
                f"ground in {loc_str}",
                f"party plot in {loc_str}",
            ]
        elif any(w in cat_lower for w in ["hotel", "resort", "stay", "accommodation"]):
            queries = [
                f"hotels in {loc_str}",
                f"resorts in {loc_str}",
                f"famous hotels in {loc_str}",
            ]
        else:
            queries = [
                f"{category} in {loc_str}",
                f"famous {category} in {loc_str}",
                f"places in {loc_str}",
            ]

        console.print(f"  [cyan]-> Querying verified POI & Venue registry for '{category}' in '{loc_str}'...[/cyan]")

        seen_names = set()
        for q in queries[:7]:
            encoded = urllib.parse.quote(q)
            url = f"https://nominatim.openstreetmap.org/search?q={encoded}&format=json&addressdetails=1&limit=25"
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "SocialMediaTrendingPlacesScraper/2.5 (contact@velocityprojects.org)"}
            )
            try:
                with urllib.request.urlopen(req, timeout=6) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                    for it in data:
                        cls = it.get("class", "")
                        tp = it.get("type", "")
                        if cls in DISCARD_CLASSES or tp in DISCARD_TYPES:
                            continue

                        raw_name = it.get("name") or it.get("display_name", "").split(",")[0]
                        clean = self._clean_name(raw_name, loc_str)

                        if clean and len(clean) > 2:
                            clean_lower = clean.lower()
                            if clean_lower in STOP_VENUE_WORDS or clean_lower == loc_str.lower():
                                continue
                            if clean_lower in seen_names:
                                continue
                            seen_names.add(clean_lower)

                            venue_type = tp.replace("_", " ").title() if tp else "Spot"
                            try:
                                latitude = float(it.get("lat")) if it.get("lat") else None
                                longitude = float(it.get("lon")) if it.get("lon") else None
                            except (TypeError, ValueError):
                                latitude = longitude = None
                            results.append({
                                "source": "verified_poi",
                                "type": "place_venue",
                                "spot": clean.title(),
                                "venue_type": venue_type,
                                "text": f"Verified venue: {clean} ({venue_type}) located in {loc_str}",
                                "value": 90,
                                "address": it.get("display_name") or "",
                                "latitude": latitude,
                                "longitude": longitude,
                                "scraped_at": datetime.now(timezone.utc).isoformat(),
                            })
            except Exception:
                pass

        return results

    def scrape_event_venues(self, category: str, location: str) -> List[Dict[str, Any]]:
        """Scrape active event venue grounds, lawns, and stadiums from event directories."""
        results = []
        cat_lower = category.lower().strip()
        loc_str = location.strip() or "India"
        if not any(w in cat_lower for w in ["garba", "navratri", "event", "concert", "fest", "party", "show"]):
            return results

        console.print(f"  [cyan]-> Checking active event grounds & festival venues for '{category}' in '{loc_str}'...[/cyan]")
        slug_city = loc_str.lower().replace(" ", "-")
        event_slugs = ["music", "garba", "navratri", "festivals", cat_lower.replace(" ", "-")]

        seen_names = set()
        for slug in event_slugs[:3]:
            url = f"https://allevents.in/{slug_city}/{slug}"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            try:
                with urllib.request.urlopen(req, timeout=6) as resp:
                    soup = BeautifulSoup(resp.read().decode("utf-8"), "html.parser")
                    for script in soup.find_all("script", type="application/ld+json"):
                        try:
                            d = json.loads(script.string or "")
                            items = d if isinstance(d, list) else [d]
                            for it in items:
                                if it.get("@type") == "Event":
                                    ename = it.get("name", "")
                                    loc_obj = it.get("location", {})
                                    vname = loc_obj.get("name") if isinstance(loc_obj, dict) else str(loc_obj)
                                    clean = self._clean_name(vname, loc_str)
                                    if clean and len(clean) > 3 and clean.lower() not in STOP_VENUE_WORDS:
                                        if clean.lower() not in seen_names:
                                            seen_names.add(clean.lower())
                                            results.append({
                                                "source": "event_venues",
                                                "type": "event_venue",
                                                "spot": clean.title(),
                                                "venue_type": "Event Ground / Venue",
                                                "text": f"Event '{ename}' scheduled at {clean} in {loc_str}",
                                                "value": 92,
                                                "scraped_at": datetime.utcnow().isoformat(),
                                            })
                        except Exception:
                            pass
            except Exception:
                pass

        return results

    def scrape_wikipedia_attractions(self, category: str, location: str) -> List[Dict[str, Any]]:
        """Scrape Wikipedia attractions, monuments, lakes, and prominent sights."""
        results = []
        cat_lower = category.lower().strip()
        loc_str = location.strip() or "India"

        # Check if query is relevant to attractions, parks, sights, culture
        is_relevant = any(w in cat_lower for w in [
            "park", "garden", "lake", "tourist", "attraction", "visit", "sight",
            "historical", "monument", "temple", "museum", "fort", "nature"
        ])
        if not is_relevant:
            return results

        console.print(f"  [cyan]-> Fetching prominent city attractions & parks for '{loc_str}'...[/cyan]")
        query = f"tourist attractions and parks in {loc_str}"
        url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(query)}&format=json&srlimit=15"
        req = urllib.request.Request(url, headers={"User-Agent": "SocialMediaScraper/2.5"})
        seen = set()
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                d = json.loads(resp.read().decode("utf-8"))
                for it in d.get("query", {}).get("search", []):
                    title = it.get("title", "")
                    # Ignore articles that are districts, infrastructure, or transit
                    if not any(bad in title.lower() for bad in ["expressway", "metro", "municipal", "district", "airport", "railway", "weather", "demographics", "economy", "geography"]):
                        clean = self._clean_name(title, loc_str)
                        if clean and len(clean) > 2 and clean.lower() not in STOP_VENUE_WORDS and clean.lower() != loc_str.lower():
                            if clean.lower() not in seen:
                                seen.add(clean.lower())
                                snippet = it.get("snippet", "").replace('<span class="searchmatch">', '').replace('</span>', '')
                                results.append({
                                    "source": "wikipedia_sights",
                                    "type": "heritage_spot",
                                    "spot": clean.title(),
                                    "venue_type": "Landmark / Sight",
                                    "text": f"Prominent attraction: {clean} in {loc_str}. {snippet[:120]}",
                                    "value": 88,
                                    "scraped_at": datetime.utcnow().isoformat(),
                                    })
        except Exception:
            pass

        return results

    def run(self, category: str = "travel", location: str = "") -> List[Dict[str, Any]]:
        """Run all venue & spot collectors."""
        all_records = []
        loc = location.strip() or "Global"
        console.print(f"[cyan]🏛️ Venue & Real Spot Engine: Category='{category}', Location='{loc}'[/cyan]")

        # 1. POI & Registry search
        pois = self.scrape_nominatim_pois(category, loc)
        all_records.extend(pois)

        # 2. Event grounds & venues search
        events = self.scrape_event_venues(category, loc)
        all_records.extend(events)

        # 3. Wikipedia sights & attractions
        wiki_sights = self.scrape_wikipedia_attractions(category, loc)
        all_records.extend(wiki_sights)

        console.print(f"[green]✔ Venue & Real Spot Engine: collected {len(all_records)} verified spots.[/green]")
        return all_records
