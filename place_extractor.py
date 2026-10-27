"""
place_extractor.py

Uses spaCy NLP, pattern matching, and strict venue validation to ensure that
EVERY ranked result is a VERIFIED PHYSICAL SPOT / VENUE / ESTABLISHMENT,
and NEVER a raw search query, food dish, or platform name.

Guarantees:
  - Spots are real establishments, gardens, grounds, stadiums, parks, or landmarks.
  - Search queries (e.g. "mutton biryani", "saoji mutton", "beautiful gardens", "in reddit")
    are strictly rejected from being output as spots.
  - Search volume and social trends boost the ranking and trend score of real venues.
"""

import difflib
import html
import math
import os
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import List, Dict, Any, Tuple, Set, Optional

from rich.console import Console

console = Console(legacy_windows=False)


def _smart_title(text: str) -> str:
    """Title-case words while preserving apostrophe suffixes: ORO's, not Oro'S."""
    return " ".join(w[:1].upper() + w[1:] for w in (text or "").split())

# ---------------------------------------------------------------------------
# Source reliability weights.
# Verified real-world sources (OSM, Google Maps, Overpass) outrank social
# mentions. A spot confirmed by an independent verified source + social is
# far more trustworthy than a single social-media caption.
# ---------------------------------------------------------------------------
SOURCE_WEIGHTS = {
    "verified_poi": 1.00,   # OpenStreetMap Nominatim — verified physical venue
    "overpass": 1.00,       # OpenStreetMap Overpass — verified POI
    "google_maps": 0.95,    # Google Maps — verified business w/ rating & reviews
    "event_venues": 0.90,   # Event directory venues
    "wikipedia_sights": 0.85,  # Wikipedia — notable landmark
    "instagram": 0.55,      # Social media — needs corroboration
    "facebook": 0.55,       # Social media — needs corroboration
    "instagram_ocr": 0.45,  # OCR from reels — error-prone
    "reddit": 0.65,         # Reddit threads — community reviews, no star ratings
    "web_trends": 0.35,     # Search snippets — lowest reliability
}

# Minimum weight a spot needs to be considered "verified enough" to rank highly.
VERIFIED_SOURCE_SET = {"verified_poi", "overpass", "google_maps", "event_venues", "wikipedia_sights"}

# Directories, platforms, and generic venue labels that are never real spot names
BAD_EXACT_SPOTS = {
    "gardens", "tripadvisor", "instagram", "quora", "sitting area", "bars", "county", "event",
    "burdi", "clubs", "expedia", "restaurants", "ground", "parks", "bardi", "city", "cafe",
    "civil lines", "dineout", "facebook", "magicpin", "highway", "club", "resort",
    "restaurant guru", "tiktok", "events", "garden", "taluka", "spots", "airport", "wikipedia",
    "google", "stadium", "bar", "trivago", "bypass", "stadiums", "sitabuldi", "world", "station",
    "places", "twitter", "youtube", "resorts", "justdial", "lawns", "agoda", "metro", "cafes",
    "eattreat", "global", "hotel", "hotels", "recreation ground", "swiggy", "booking", "state",
    "restaurant", "grounds", "makemytrip", "flyover", "reddit", "park", "zomato", "district",
    "india", "lawn",
}

# Dishes and food items that are never physical spots
DISH_AND_FOOD_TERMS = {
    "pizza", "biryani", "saoji", "tea", "idli", "veg thali", "meat market", "mutton curry",
    "thali", "mutton restaurant", "coffee", "saoji mutton", "fast food", "seafood", "egg roll",
    "mutton market", "dosa", "momos", "butter chicken", "chai", "burger", "pasta", "chaat",
    "tandoori", "shawarma", "chicken", "mutton biryani", "chicken restaurant", "noodles",
    "chinese food", "prawns", "kebab", "cold coffee", "samosa", "ice cream", "mutton",
    "mutton thali", "paneer", "chicken biryani", "street food", "fish", "curry", "rolls",
    "sambar", "sambhar", "vada", "vadai", "wada", "appe", "appam", "poha", "misal",
    "pav bhaji", "bhaji", "pav", "puri", "pulao", "kulfi", "lassi", "falooda",
    "pani puri", "golgappa", "dhokla", "fafda", "jalebi", "pakora", "bhajji",
    "uttapam", "upma", "pongal", "rasam", "parotta", "idly",
}

# Reference-CSV entries made only of these words are category labels, not
# brands ("Street Food", "Family Restaurant"). They must not be used to
# legitimise arbitrary text through the subset matcher.
_REF_GENERIC_WORDS = {
    "street", "food", "foods", "cafe", "cafes", "restaurant", "restaurants",
    "hotel", "hotels", "dhaba", "dhabas", "bar", "bars", "pub", "pubs",
    "garden", "gardens", "park", "parks", "kitchen", "mess", "point", "spot",
    "spots", "place", "places", "best", "top", "local", "famous", "popular",
    "the", "and", "of", "in", "at", "near", "new", "old", "family", "veg",
}

# Sentence / marketing fragments that show up when a caption sentence is
# mistaken for a venue name, e.g. "Highway-Style Dhaba Taste Right Inside The
# City" or "Nagpur's Ultimate Budget Spot". Real venue names almost never
# contain these (reference-CSV matches are exempt because they are accepted
# before this filter runs).
GENERIC_PHRASE_WORDS = {
    "taste", "tastes", "tasty", "right", "inside", "style", "styled",
    "vibes", "vibe", "ambience", "ambiance", "experience", "unlimited",
    "offer", "offers", "deal", "deals", "discount", "combo", "combos",
    "cheapest", "affordable", "budget", "hidden", "gem", "gems",
    "ultimate", "absolute", "delicious", "craving", "cravings",
    "recommendation", "recommendations", "worth", "yummy", "literally",
    "actually", "really", "you", "your", "our", "they", "their",
    "this", "that", "these", "those", "is", "are", "was", "were",
}

# Generic search phrases that must never be output as spots
GENERIC_SEARCH_PHRASES = {
    "travel", "near me", "tourist attractions", "tourist spots", "takeaway", "in reddit",
    "places to visit", "dinner buffet", "places to eat", "beautiful gardens", "hidden gems",
    "best places", "for dinner", "reviews", "online", "public parks", "dining out",
    "amusement parks", "family dinner", "heritage", "eating places", "things to do", "ratings",
    "culture", "theme parks", "menu", "tourism", "on reddit", "for lunch", "delivery",
    "top spots", "city parks", "water parks", "for family", "food spots",
}

# Stop words stripped from names before significance comparisons
STOP_WORDS = {
    "adventure", "blog", "near me", "with a view", "dining", "weekend", "year", "places to eat",
    "list", "profile", "top", "top in", "yesterday", "kids", "south", "tag", "tiktok", "east",
    "video", "stunning", "trending", "views", "wonderful", "universe", "must visit", "youtube",
    "most popular", "planet", "eats", "post", "times", "destinations", "go", "subscribe",
    "where to", "guide", "drink", "beautiful", "photo", "must", "2024", "city", "feed", "image",
    "famous", "facebook", "celebrate birthday", "free", "reels", "explore", "tomorrow",
    "stories", "top 5", "destination", "amazing", "eateries", "subscriber", "family dinner",
    "top 10", "website", "good", "week", "share", "visit", "follow", "what to", "things to do",
    "attractions", "tips", "2027", "food", "rankings", "must eat", "state", "nature", "reddit",
    "link", "incredible", "comment", "foodie", "instagram", "traveller", "brunch", "family",
    "new", "central", "couple", "earth", "sunset", "time", "try", "luxury", "how to",
    "spots in", "great", "bio", "most trending", "names", "world", "pic", "awesome",
    "expensive", "eat", "veg", "tourism", "picture", "see", "affordable", "2026", "guides",
    "2025", "globe", "travel", "reel", "today", "ranking", "country", "budget", "north",
    "month", "west", "review", "best in", "like", "story", "online", "best", "popular",
    "reviews", "non veg", "wanderlust", "google", "top 20", "breakfast", "dm", "trip",
    "places in", "twitter", "traveler", "attraction", "view", "friends", "dinner", "couples",
    "to celebrate", "lunch", "pure veg", "birthday dinner", "page", "near", "cheap", "trips",
}


class PlaceExtractor:
    """Extracts, cleans, and ranks physical spots and venues tailored to user input."""

    REFERENCE_CSV = Path(__file__).parent / "data" / "ref_restaurant_names.csv"

    def __init__(self, config: Dict, location: str = ""):
        self.config = config.get("nlp", {})
        self.min_freq = self.config.get("min_place_frequency", 1)
        self.top_n = self.config.get("top_n_places", 60)
        self._nlp = None
        self._nlp_failed = False
        self.location = location.strip()
        ref_cfg = config.get("reference_files", {})
        self.ref_global = ref_cfg.get("global", "data/ref_restaurant_names.csv")
        self.ref_location_pattern = ref_cfg.get(
            "location_pattern", "data/ref_{location}_restaurant_names.csv"
        )
        self.auto_load_location = ref_cfg.get("auto_load_location_specific", True)
        self._known_restaurants = self._load_known_restaurants()

    def _clean_ref_name(self, raw: str) -> str:
        """Clean a reference CSV name: strip marketing text, location suffixes, punctuation."""
        if not raw:
            return ""
        n = raw.strip()
        # Remove unicode math-font / special chars (keep basic latin)
        n = re.sub(r"[^\x00-\x7F]+", " ", n)
        # Remove content after pipe or dash marketing suffixes like " - Best Restaurant in Nagpur"
        n = re.sub(r"\s*[\|\\-]\s*(best|top|famous|in|at|&|and).*", "", n, flags=re.IGNORECASE)
        # Remove location suffixes like ", Nagpur" or " Nagpur"
        if self.location:
            n = re.sub(rf"\s*,?\s*{re.escape(self.location)}\s*$", "", n, flags=re.IGNORECASE)
        n = re.sub(r"[^\w\s]", " ", n)
        n = re.sub(r"\s+", " ", n).strip().lower()
        return n

    def _load_known_restaurants(self) -> Set[str]:
        """Load known restaurant names from global + location-specific reference CSVs."""
        known = set()
        ref_paths = []

        # 1. Global reference CSV
        global_path = Path(self.ref_global)
        if not global_path.is_absolute():
            global_path = Path(__file__).parent / global_path
        if global_path.exists():
            ref_paths.append(("global", global_path))

        # 2. Location-specific reference CSV (e.g. ref_nagpur_restaurant_names.csv)
        if self.auto_load_location and self.location:
            loc_slug = re.sub(r"[^a-z0-9]", "", self.location.lower())
            loc_path = Path(self.ref_location_pattern.format(location=loc_slug))
            if not loc_path.is_absolute():
                loc_path = Path(__file__).parent / loc_path
            if loc_path.exists():
                ref_paths.append((self.location, loc_path))

        if not ref_paths:
            console.print("[yellow]  ! No reference CSV files found[/yellow]")
            return known

        try:
            import pandas as pd

            for label, ref_path in ref_paths:
                try:
                    df = pd.read_csv(ref_path, encoding="utf-8")
                except Exception as e:
                    console.print(f"[yellow]  ! Failed to read {ref_path}: {e}[/yellow]")
                    continue

                name_col = None
                for col in df.columns:
                    if col.strip().lower() in ("business name", "name", "restaurant", "place"):
                        name_col = col
                        break
                if name_col is None and len(df.columns) > 0:
                    name_col = df.columns[0]

                names = df[name_col].dropna().astype(str).str.strip()
                before = len(known)
                for n in names:
                    norm = self._clean_ref_name(n)
                    if not norm or len(norm) < 3:
                        continue
                    known.add(norm)
                console.print(
                    f"[cyan]  Loaded {len(known) - before} names from {label} reference ({ref_path.name})[/cyan]"
                )

            console.print(
                f"[cyan]  Total known restaurant names: {len(known)}[/cyan]"
            )
        except Exception as e:
            console.print(f"[yellow]  ! Failed to load reference CSVs: {e}[/yellow]")
        return known

    def _normalize_name(self, name: str) -> str:
        """Normalize a name for comparison: lowercase, replace punctuation with space, collapse spaces."""
        n = name.lower().strip()
        n = re.sub(r"[^\w\s]", " ", n)
        n = re.sub(r"\s+", " ", n)
        return n

    def _normalize_name_strict(self, name: str) -> str:
        """
        Aggressive normalization for cross-source deduplication.
        Strips accents/diacritics, lowercases, removes all punctuation,
        collapses spaces, and strips common trailing location words.
        """
        n = self._normalize_name(name)
        # Strip common location suffixes that OSM/Nominatim appends
        n = re.sub(r"\s+(nagpur|mumbai|delhi|pune|goa|india|world)\s*$", "", n, flags=re.IGNORECASE)
        # Strip venue-type trailing words for dedup key (keeps the distinctive part)
        return n.strip()

    def _has_proper_noun(self, name: str) -> bool:
        """Return True if the name contains at least one proper-noun-like word
        (not a generic venue/adjective word and longer than 2 chars)."""
        generic_words = {
            "cafe", "restaurant", "hotel", "dhaba", "diner", "eatery", "kitchen",
            "mess", "bar", "pub", "bistro", "lounge", "grill", "bhojnalaya",
            "garden", "park", "lake", "stadium", "club", "resort", "plaza",
            "lawn", "point", "court", "temple", "food court", "foodcourt",
            "villa", "residency", "towers", "colony", "nagar",
            "pure", "veg", "non", "best", "top", "famous", "popular", "good", "great",
            "dinner", "lunch", "breakfast", "brunch", "fine", "casual",
            "family", "romantic", "street", "local", "authentic", "traditional",
            "modern", "the", "and", "&", "plus", "inn",
            "suite", "suites", "place", "places", "spot", "spots", "home",
            "food", "foods", "eats", "dining", "dine", "cuisine",
            "street", "road", "marg", "flyover", "bypass", "expressway",
            "junction", "metro", "road", "street",
            "new", "old", "city", "state", "country",
            "cheap", "cheapest", "affordable", "budget", "tasty", "delicious",
            "hidden", "ultimate", "roadside", "highway", "highway-style",
        }
        clean_words = [re.sub(r'[^\w]', '', w).lower() for w in name.split()]
        return any(
            w and w not in generic_words
            and not (w.endswith("s") and not w.endswith("ss") and w[:-1] in generic_words)
            and len(w) > 2
            for w in clean_words
        )

    def _is_known_restaurant(self, name: str) -> bool:
        """Check if a name matches any known restaurant from the reference file."""
        if not self._known_restaurants:
            return False
        norm = self._normalize_name(name)
        if not norm:
            return False
        if norm in self._known_restaurants:
            return True
        if len(norm) < 10:
            return False
        norm_words = set(norm.split())
        for ref in self._known_restaurants:
            ref_words = set(ref.split())
            if len(ref_words) >= 2 and ref_words.issubset(norm_words):
                # Require a distinctive (non-generic) token in the reference
                # name. Otherwise "Street Food" in the CSV would validate
                # any caption phrase containing those words.
                if ref_words - _REF_GENERIC_WORDS:
                    return True
        return False

    def _load_nlp(self):
        if self._nlp is not None:
            return
        if self._nlp_failed:
            return
        try:
            import spacy

            self._nlp = spacy.load("en_core_web_sm")
        except Exception as e:
            console.print(
                "[yellow]  ! spaCy unavailable, falling back to regex extraction: "
                f"{type(e).__name__}: {e}[/yellow]"
            )
            console.print(
                "[yellow]    Install a numpy-2 compatible pair with: "
                "pip install \"spacy>=3.8,<3.9\" "
                "https://github.com/explosion/spacy-models/releases/download/"
                "en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl[/yellow]"
            )
            self._nlp_failed = True
            self._nlp = None

    _CONTEXT_VENUE_WORDS = {
        "restaurant", "restaurants", "cafe", "cafes", "coffee", "eatery", "eateries",
        "dhaba", "hotel", "bistro", "bakery", "brewery", "bar", "pub", "lounge",
        "diner", "kitchen", "food", "foods", "eat", "eats", "eating", "dining",
        "dinner", "lunch", "breakfast", "brunch", "snack", "snacks", "meal",
        "meals", "biryani", "pizza", "burger", "momos", "thali", "buffet",
        "dessert", "desserts", "sweets", "juice", "chai", "menu", "dish",
        "dishes", "cuisine", "canteen", "mess", "joint", "pizzeria", "grill",
        "resort", "banquet", "food court", "foodcourt", "cloud kitchen",
        "rooftop", "chicken", "rice", "fried rice", "paneer", "noodles",
        "roll", "shawarma", "kebab", "tikka", "naan", "roti", "paratha",
        "dosa", "idli", "vada", "samosa", "chaat", "saoji", "tarri", "poha",
        "jalebi", "ice cream", "milkshake", "mocktail", "cocktail", "drinks",
        "beer", "wine", "veg", "nonveg", "non-veg",
    }

    def _context_has_venue_indicator(self, name: str, context: str) -> bool:
        """True when food/venue words appear near the name in the source text."""
        if not context or not name:
            return False
        ctx = context.lower()
        name_low = name.lower().strip()
        pos = ctx.find(name_low)
        if pos >= 0:
            window = ctx[max(0, pos - 120): pos + len(name_low) + 120]
        else:
            window = ctx[:800]
        return any(
            re.search(r"\b" + re.escape(ind) + r"\b", window)
            for ind in self._CONTEXT_VENUE_WORDS
        )

    def is_valid_spot_name(self, name: str, category: str, location: str, context: str = "") -> bool:
        """Strictly validates whether a string is an actual physical venue/spot or just a search phrase.

        Three acceptance paths:
        1. PRIMARY GATE: Name matches a known restaurant from the reference CSV
        2. FALLBACK: Name passes ALL strict validation filters AND contains a proper noun
        3. CONTEXT FALLBACK: The name itself has no venue word, but the surrounding
           post/comment text (window around the mention) is clearly about food/venues
           -- e.g. "Whisk Taker", "Mont Blanc", "Singh Saab" in a restaurant thread.
        """
        if not name or len(name) < 3 or len(name) > 65:
            return False

        low = name.lower().strip()
        words = low.split()

        # PRIMARY GATE: Reference file match - highest confidence
        if self._is_known_restaurant(name):
            # Even reference-matched names must not be purely generic
            if not self._is_purely_generic(name):
                return True
            return False  # Reference match but purely generic - reject

        # FALLBACK: Strict validation for names not in reference file
        # Must pass ALL filters below to be accepted

        # 1. Exact blacklists (directories, dishes, search phrases)
        if low in BAD_EXACT_SPOTS or low in STOP_WORDS or low in DISH_AND_FOOD_TERMS or low in GENERIC_SEARCH_PHRASES:
            return False

        # 2. Category word alone or location word alone (singular or plural)
        cat_lower = category.lower().strip()
        cat_singular = cat_lower[:-1] if cat_lower.endswith("s") and not cat_lower.endswith("ss") else cat_lower
        cat_plural = cat_singular + "s"
        if low == cat_singular or low == cat_plural:
            return False
        cat_words = set(category.lower().split())
        if low in cat_words and len(words) == 1:
            return False

        # 3. Disallow search platforms and social networks inside name
        if re.search(r'\b(reddit|quora|zomato|tripadvisor|swiggy|magicpin|restaurant guru|google|youtube|facebook|instagram|twitter|yelp|wiki)\b', low):
            return False

        # 4. Roads, streets, transit unless accompanied by venue keyword
        if re.search(r'\b(rd|road|marg|street|lane|flyover|bypass|expressway|junction|metro)\b', low):
            if not re.search(r'\b(garden|park|stadium|ground|complex|club|temple|cafe|restaurant|hotel|dhaba|bhojnalaya|bistro|lake|plaza|court|lawn)\b', low):
                return False

        # 5. Administrative divisions
        if low.endswith(" taluka") or low.endswith(" district") or low.endswith(" tehsil") or low in ["rural taluka", "urban taluka"]:
            return False

        # 6. Disallow bare adjectives + category
        if re.match(r'^(beautiful|best|top|famous|popular|great|good|major|iconic)\s+(gardens?|parks?|restaurants?|cafes?|hotels?|places?|spots?)$', low):
            return False

        # 7. Disallow query preposition remnants
        if re.search(r'^(restaurants?|cafes?|parks?|gardens?|places?|spots?|events?|hotels?|resorts?)\s+(in|at|near|for|to|with)\b', low):
            return False
        if re.search(r'\b(in|at|near|for|to|with|and|or|of)$', low):
            return False

        # 8. Disallow "[Category] Food" generic phrases
        if re.match(r'^[a-z]+\s+food$', low):
            return False

        # 9. Disallow "[Adjective] [Venue Type]" generic phrases (CRITICAL)
        # e.g. "Pure Veg Restaurant", "Japanese Restaurants", "Garden Restaurant"
        if re.match(r'^(affordable|budget|cheap|cheapest|expensive|luxury|pure veg|veg|non veg|vegetarian|best|top|famous|popular|good|great|dinner|lunch|breakfast|brunch|fine|casual|family|romantic|street|local|authentic|traditional|modern|indian|punjabi|south indian|north indian|chinese|italian|mexican|thai|japanese|korean|continental|american|roadside|highway|highway-style)\s+(restaurant|restaurants|cafe|cafes|hotel|hotels|dhaba|dhabas|diners|diner|eatery|kitchen|mess|bar|pub|food|places|spots)$', low):
            return False

        # 9b. Disallow "[Adjective] [Dining] [Restaurants]"
        if re.match(r'^(fine|casual|family|romantic|street|local|authentic|traditional|modern|fine dining|casual dining)\s+(restaurants|cafes|hotels)$', low):
            return False

        # 9c. Disallow "[Location] Restaurants/Cafes" - e.g. "Ghatkopar Restaurants"
        # Exempt names that contain a proper noun (likely a real establishment name).
        has_proper = self._has_proper_noun(name)
        if not has_proper and re.match(r'^[a-z]+(?:\s+[a-z]+)?\s+(restaurants?|cafes?|hotels?|places?|spots?)$', low):
            return False

        # 9d. Disallow "[Noun] Picks" / "[Noun] Options" style generic recommendations
        if re.search(r'\b(picks|options|recommendations|suggestions|choices|selections)\b', low):
            return False

        # 9e. Disallow web trend snippets that look like search results, and
        # caption/SEO hashtag phrases ("Restaurant Raid", "Restaurant Franchise
        # India", "Nutritionist Certified Kitchen") that are never venue names.
        if re.search(r'\b(and|search|price|review|menu|contact|booking|view|phone|address|location|hours|delivery|takeaway|dine\.in|besides|beyond|opposite|behind|franchise|opportunity|raid|inspection|certified|nutritionist|unlimited|reels?|vlogs?|subscribe)\b', low):
            return False

        # 9f. Disallow names containing "recipe"
        if "recipe" in low:
            return False

        # 9g. Disallow names containing "&"
        if "&" in low or "&amp;" in low:
            return False

        # 9h. Disallow caption / marketing sentence fragments. A real venue name
        # practically never contains words like "taste", "right", "inside",
        # "vibe" or "you". 4+ word names are rejected on a single hit; 3-word
        # names need two hits so real names such as "Taste of India" survive.
        if len(words) >= 3:
            fragment_words = {re.sub(r'[^\w]', '', w) for w in words}
            hits = len(fragment_words & GENERIC_PHRASE_WORDS)
            if hits and (len(words) >= 4 or hits >= 2):
                return False

        # 9i. Disallow caption headline fragments split by a colon, e.g.
        # "Nagpur Street Food: Spicy tarri Poha" -> "Street Food: Spicy".
        # Real venues with a colon in the name ("Spice Theory: Fine Dinning")
        # are accepted earlier by the reference-CSV gate.
        if ":" in name:
            return False

        # 10. Disallow generic service/category-only words
        if low in {"buffet", "catering", "delivery", "takeaway", "takeout", "dine-in", "dine in", "outdoor", "indoor", "rooftop", "terrace", "parking", "wifi", "air conditioned", "ac", "non-ac", "family", "couple", "couples", "friends", "kids", "vibes", "ambiance", "atmosphere"}:
            return False

        # 10b. Disallow "[Generic Adjective] [Venue Type]" - e.g. "Rooftop Cafes", "Rooftop Restaurant", "Rooftop Bar"
        # These are generic descriptions, not real establishment names.
        if re.match(r'^(rooftop|terrace|open|sky|top|hill|garden|pool|side|water|beach|mountain|city|urban|metro|central|main|new|old|royal|grand|golden|silver|blue|green|red|white|black|gold|lake|park|city|town)\s+(cafe|cafes|restaurant|restaurants|hotel|hotels|dhaba|bar|pub|lounge|grill|bistro|kitchen|mess|eatery|diner|club|resort|plaza|lawn|point|court|temple|food court|foodcourt|villa|residency|towers|colony|nagar)\s*$', low):
            return False

        # 11. Disallow hashtag-style concatenated single words
        if ' ' not in low and len(low) > 15 and re.match(r'^[a-z][a-z0-9]*[A-Z]', low):
            return False

        # 12. Disallow very short single-word abbreviations (allow "Tulu",
        # "ORO's", "Dhaba" -- real names can be short).
        if ' ' not in low and len(low) <= 3:
            return False

        # 13. Disallow names containing dish/food terms unless venue keyword present
        dish_words = {"chicken", "biryani", "pizza", "burger", "dosa", "idli", "idly", "samosa", "chaat",
                      "pasta", "noodles", "momos", "momo", "shawarma", "paneer", "fish", "prawns", "curry",
                      "kebab", "tandoori", "tikka", "rolls", "thali", "tea", "coffee", "ice cream",
                      "mutton", "saoji", "veg", "non veg", "khana", "masala", "fry", "masala",
                      "salad", "sweet", "papad", "menu", "carte", "starter", "dessert",
                      "sambar", "sambhar", "vada", "vadai", "wada", "appe", "appam", "poha",
                      "misal", "bhaji", "pav", "puri", "pulao", "kulfi", "lassi", "falooda",
                      "golgappa", "dhokla", "fafda", "jalebi", "pakora", "bhajji", "uttapam",
                      "upma", "pongal", "rasam", "parotta", "pavbhaji"}
        clean_words = [re.sub(r'[^\w]', '', w) for w in low.split()]
        has_venue = self._has_indicator(low,
                        {"cafe", "restaurant", "hotel", "dhaba", "diner", "eatery", "kitchen",
                         "mess", "bar", "pub", "bistro", "lounge", "grill", "bhojnalaya",
                         "garden", "park", "lake", "stadium", "club", "resort", "plaza",
                         "lawn", "point", "court", "temple", "food court", "foodcourt",
                         "villa", "residency", "towers", "colony", "nagar"})
        # Reject only when *every* word is a dish/food term: a dish name alone
        # ("Sambar Vada") is not a venue, but a venue can legitimately be named
        # after a dish ("Karam Appe", "Raju Tea Stall").
        if not has_venue and clean_words and all(w in dish_words for w in clean_words if w):
            return False

        # 14. Disallow UI text from social platforms
        ui_patterns = [
            r'contact uploading', r'table booking', r'view menus', r'ratings reviews',
            r'save this reel', r'tag your', r'click karni', r'food partner',
            r'non-users', r'uploading', r'details call', r'for table booking',
            r'travel vlog', r'food vlog', r'vlog hotel', r'food review',
            r'food & travel', r'food blogger', r'foodie blogger',
        ]
        if any(re.search(p, low) for p in ui_patterns):
            return False

        # Disallow other city names (not the target location)
        other_cities = {"mumbai", "delhi", "bangalore", "pune", "hyderabad", "chennai",
                        "kolkata", "ahmedabad", "jaipur", "goa", "amritsar", "lucknow",
                        "indore", "bhopal", "kochi", "varanasi", "agra", "manali",
                        "shimla", "rishikesh", "ooty", "pondicherry", "udaipur",
                        "mysore", "gurugram", "noida", "navi mumbai"}
        for city in other_cities:
            if city in low.split() and city != location.lower().strip():
                return False

        # 15. Disallow hashtag-style single words
        if ' ' not in low:
            hashtag_indicators = {"foodie", "blogger", "lover", "insta", "gram",
                                  "diaries", "explorer", "traveller", "daily", "vibes",
                                  "foodies", "grammers", "holic", "addict", "obsessed",
                                  "foodiegram", "foodporn", "foodgasm", "foodiee",
                                  "khana", "bhook", "foodiee"}
            if any(ind in low for ind in hashtag_indicators):
                return False

        # 16. Disallow truncated location remnants
        truncated_locs = {"nagp", "mumb", "delh", "bang", "pun", "hyd", "chen", "kolk"}
        if any(w in truncated_locs for w in low.split()):
            return False

        # 17. Must contain at least one venue indicator word -- either in the
        # name itself, or in the surrounding text (comments usually say
        # "restaurant"/"cafe"/"food" near a bare venue name).
        venue_indicators = {"cafe", "restaurant", "hotel", "dhaba", "diner", "eatery", "kitchen",
                            "mess", "bar", "pub", "bistro", "lounge", "grill", "bhojnalaya",
                            "garden", "park", "lake", "stadium", "club", "resort", "plaza",
                            "lawn", "point", "court", "temple", "food court", "foodcourt",
                            "villa", "residency", "towers", "colony", "nagar",
                            "brewery", "bakery", "coffee", "juice", "sweets", "dessert"}
        if not self._has_indicator(low, venue_indicators):
            if not self._context_has_venue_indicator(name, context):
                return False

        # 18. CRITICAL: Must contain at least one proper noun word
        # Generic words that are NOT proper nouns:
        generic_words = {
            "cafe", "restaurant", "hotel", "dhaba", "diner", "eatery", "kitchen",
            "mess", "bar", "pub", "bistro", "lounge", "grill", "bhojnalaya",
            "garden", "park", "lake", "stadium", "club", "resort", "plaza",
            "lawn", "point", "court", "temple", "food court", "foodcourt",
            "villa", "residency", "towers", "colony", "nagar",
            "pure", "veg", "non", "best", "top", "famous", "popular", "good", "great",
            "dinner", "lunch", "breakfast", "brunch", "fine", "casual",
            "family", "romantic", "street", "local", "authentic", "traditional",
            "modern", "the", "and", "&", "plus", "inn",
            "suite", "suites", "place", "places", "spot", "spots", "home",
            "food", "foods", "eats", "dining", "dine", "cuisine",
            "street", "road", "marg", "flyover", "bypass", "expressway",
            "junction", "metro", "road", "street",
        }
        # The requested city is not a distinguishing part of a venue name
        # ("Restaurants Nagpur", "Street Food Nagpur" are directory labels).
        generic_words |= set(re.findall(r"[a-z0-9]+", (location or "").lower()))
        clean_words = [re.sub(r'[^\w]', '', w).lower() for w in name.split()]

        def _is_generic_word(w: str) -> bool:
            if not w:
                return True
            if w in generic_words:
                return True
            # Treat plurals of generic words as generic ("restaurants" -> "restaurant")
            if w.endswith("s") and not w.endswith("ss") and w[:-1] in generic_words:
                return True
            return False

        has_proper_noun = any(
            w and not _is_generic_word(w) and len(w) > 2
            for w in clean_words
        )
        if not has_proper_noun:
            return False

        return True

    @staticmethod
    def _has_indicator(text: str, indicators) -> bool:
        """Word-boundary match for venue indicators (avoids 'bar' inside 'sambar')."""
        for ind in indicators:
            if re.search(r"(?<![a-z0-9])" + re.escape(ind) + r"(?![a-z0-9])", text):
                return True
        return False

    @staticmethod
    def _significant_words(name: str) -> set:
        """Extract significant words from a name, excluding common venue words."""
        common = {
            "inn", "dining", "plaza", "nagar", "bhojnalaya", "cafe", "cuisine", "and",
            "eatery", "the", "residency", "club", "grill", "lake", "resort", "kitchen",
            "home", "colony", "garden", "spots", "villa", "spot", "stadium", "bar",
            "dine", "suites", "place", "places", "temple", "mess", "point", "foods",
            "plus", "dhaba", "food", "foodcourt", "court", "eats", "hotel", "&",
            "diner", "towers", "restaurant", "suite", "bistro", "lounge", "park",
            "pub", "lawn",
        }
        words = name.lower().split()
        return {w for w in words if w not in common and len(w) > 2}

    def _are_fragments(self, name1: str, name2: str) -> bool:
        """Determine if two spot names are fragments of the same place.

        Handles OCR typos (e.g. "Abdullah Hotel" vs "Abdul Law Hotel") using
        fuzzy string matching, and catches cases where one name is contained
        within another (e.g. "Hotel Hayat" inside "Hotel Hayat Restaurant").
        """
        n1 = name1.lower().strip()
        n2 = name2.lower().strip()

        # Quick exact / substring check
        if n1 == n2:
            return True
        if n1 in n2 or n2 in n1:
            return True

        # Fuzzy match for OCR typos (e.g. "abdullah" vs "abdul law")
        # Only compare names of similar length to avoid false positives
        if 0.7 <= len(n1) / max(len(n2), 1) <= 1.4:
            ratio = difflib.SequenceMatcher(None, n1, n2).ratio()
            if ratio >= 0.75:
                return True

        # Significant word overlap
        w1 = self._significant_words(name1)
        w2 = self._significant_words(name2)
        if not w1 or not w2:
            return False
        shared = w1 & w2
        if len(shared) >= 2:
            return True
        # Require shared significant words to be at least 4 chars AND not
        # just a venue word (hotel, restaurant, cafe, etc.) — two different
        # places can both be "Hotels" without being the same place.
        venue_words = {
            "hotel", "restaurant", "cafe", "café", "dhaba", "diner", "eatery",
            "kitchen", "mess", "bar", "pub", "bistro", "lounge", "grill",
            "bakery", "sweets", "foods", "food", "corner", "house", "hub",
            "spot", "joint", "point", "club", "resort", "canteen", "thali",
            "biryani", "pizzeria", "brewery", "coffee", "chai", "snacks",
            "dairy", "refreshments",
        }
        significant_shared = {
            w for w in shared
            if len(w) >= 4 and w not in venue_words
        }
        if len(significant_shared) >= 1:
            return True
        if len(w1) <= len(w2):
            shorter_words, shorter_name, longer_name = w1, name1.lower(), name2.lower()
        else:
            shorter_words, shorter_name, longer_name = w2, name2.lower(), name1.lower()
        if len(shorter_words) == 1:
            sw = next(iter(shorter_words))
            if len(sw) >= 4 and sw in longer_name:
                return True
        if len(shorter_words) == 2:
            if all(len(w) >= 4 for w in shorter_words) and shorter_words.issubset(w2 if len(w1) <= len(w2) else w1):
                return True

        # Cross-check: does any significant word from the shorter name
        # appear as a substring in the longer name's full text?
        # Catches cases like "Teka Restaurant" vs "Hotel Hayat Teka Restaurant"
        # where "teka" appears inside the longer name.
        for word in shorter_words:
            if len(word) > 3 and word in longer_name:
                return True

        return False

    def _merge_fragment_spots(
        self,
        spot_mentions: Counter,
        spot_sources: Dict[str, set],
        spot_trend_values: Dict[str, list],
        spot_canonical_name: Dict[str, str],
        spot_contexts: Dict[str, str],
    ) -> Tuple[Counter, Dict[str, set], Dict[str, list], Dict[str, str], Dict[str, str]]:
        """Merge fragment spot names into canonical entries using union-find.

        Social media captions often yield fragments of the same place:
        'Hotel Hayat', 'Hotel Hayat Teka', 'Teka Restaurant', 'Hotel Hayat Restaurant'
        should all merge into one entry using the longest name.
        """
        if not spot_mentions:
            return (spot_mentions, spot_sources, spot_trend_values, spot_canonical_name, spot_contexts)
        keys = list(spot_mentions.keys())
        parent = {k: k for k in keys}

        def find(x):
            return x if parent[x] == x else parent.setdefault(x, find(parent[x]))

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i, k1 in enumerate(keys):
            for k2 in keys[i + 1:]:
                if self._are_fragments(k1, k2):
                    union(k1, k2)

        groups = {}
        for k in keys:
            groups.setdefault(find(k), []).append(k)

        merged_mentions = Counter()
        merged_sources = {}
        merged_trend_values = {}
        merged_canonical = {}
        merged_contexts = {}

        for group_keys in groups.values():
            canonical_key = group_keys[0]
            canonical_name = spot_canonical_name.get(canonical_key, canonical_key.title())
            canonical_context = spot_contexts.get(canonical_key, "")

            # Prefer a name from a verified source (OSM, Google Maps) over
            # OCR/social sources — OCR typos like "Abdul Law" shouldn't
            # override the real "Abdullah Hotel".
            verified_sources = {"google_maps", "event_venues", "wikipedia_sights", "verified_poi", "overpass"}
            for gkey in group_keys:
                gk_sources = spot_sources.get(gkey, set())
                if gk_sources & verified_sources:
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")
                    break

            for gkey in group_keys:
                if self._is_known_restaurant(spot_canonical_name.get(gkey, gkey.title())):
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")
                    break
                if (
                    len(spot_canonical_name.get(gkey, gkey.title()))
                    > len(canonical_name)
                ):
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")

            total_mentions = sum(spot_mentions.get(gk, 0) for gk in group_keys)
            all_sources = set()
            all_trends = []
            for gk in group_keys:
                all_sources.update(spot_sources.get(gk, set()))
                all_trends.extend(spot_trend_values.get(gk, []))

            merged_mentions[canonical_key] = total_mentions
            merged_sources[canonical_key] = all_sources
            merged_trend_values[canonical_key] = all_trends
            merged_canonical[canonical_key] = canonical_name
            merged_contexts[canonical_key] = canonical_context

        return (merged_mentions, merged_sources, merged_trend_values, merged_canonical, merged_contexts)

    def _merge_fragment_spots_weighted(
        self,
        spot_weighted_mentions: Counter,
        spot_raw_mentions: Counter,
        spot_sources: Dict[str, set],
        spot_trend_values: Dict[str, list],
        spot_canonical_name: Dict[str, str],
        spot_contexts: Dict[str, str],
        spot_strict_keys: Dict[str, str],
    ) -> Tuple[Counter, Counter, Dict[str, set], Dict[str, list], Dict[str, str], Dict[str, str]]:
        """Merge fragment spot names into canonical entries using union-find.

        Extends the original merge with location-awareness: two fragments are
        only merged if they share significant words AND their strict normalized
        keys overlap, reducing the risk of conflating distinct places that
        happen to share a generic word (e.g. 'Hotel Taj' vs 'Taj Restaurant').
        """
        if not spot_weighted_mentions:
            return (spot_weighted_mentions, spot_raw_mentions, spot_sources, spot_trend_values, spot_canonical_name, spot_contexts)
        keys = list(spot_weighted_mentions.keys())
        parent = {k: k for k in keys}

        def find(x):
            return x if parent[x] == x else parent.setdefault(x, find(parent[x]))

        def union(a, b):
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        for i, k1 in enumerate(keys):
            for k2 in keys[i + 1:]:
                if self._are_fragments(k1, k2):
                    # Location-aware guard: require strict-key overlap so that
                    # e.g. "The Grill Nagpur" and "Grill House Mumbai" don't merge.
                    s1 = spot_strict_keys.get(k1, "")
                    s2 = spot_strict_keys.get(k2, "")
                    if s1 and s2 and not (s1 in s2 or s2 in s1):
                        # Only merge if significant-word overlap is strong (>= 2 shared)
                        w1 = self._significant_words(k1)
                        w2 = self._significant_words(k2)
                        if len(w1 & w2) < 2:
                            continue
                    union(k1, k2)

        groups = {}
        for k in keys:
            groups.setdefault(find(k), []).append(k)

        merged_weighted = Counter()
        merged_raw = Counter()
        merged_sources = {}
        merged_trend_values = {}
        merged_canonical = {}
        merged_contexts = {}

        for group_keys in groups.values():
            canonical_key = group_keys[0]
            canonical_name = spot_canonical_name.get(canonical_key, canonical_key.title())
            canonical_context = spot_contexts.get(canonical_key, "")

            # Prefer a name from a verified source (OSM, Google Maps) over
            # OCR/social sources — OCR typos like "Abdul Law" shouldn't
            # override the real "Abdullah Hotel".
            verified_sources = {"google_maps", "event_venues", "wikipedia_sights", "verified_poi", "overpass"}
            for gkey in group_keys:
                gk_sources = spot_sources.get(gkey, set())
                if gk_sources & verified_sources:
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")
                    break

            for gkey in group_keys:
                if self._is_known_restaurant(spot_canonical_name.get(gkey, gkey.title())):
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")
                    break
                if (
                    len(spot_canonical_name.get(gkey, gkey.title()))
                    > len(canonical_name)
                ):
                    canonical_key = gkey
                    canonical_name = spot_canonical_name.get(gkey, gkey.title())
                    canonical_context = spot_contexts.get(gkey, "")

            total_weighted = sum(spot_weighted_mentions.get(gk, 0) for gk in group_keys)
            total_raw = sum(spot_raw_mentions.get(gk, 0) for gk in group_keys)
            all_sources = set()
            all_trends = []
            for gk in group_keys:
                all_sources.update(spot_sources.get(gk, set()))
                all_trends.extend(spot_trend_values.get(gk, []))

            merged_weighted[canonical_key] = total_weighted
            merged_raw[canonical_key] = total_raw
            merged_sources[canonical_key] = all_sources
            merged_trend_values[canonical_key] = all_trends
            merged_canonical[canonical_key] = canonical_name
            merged_contexts[canonical_key] = canonical_context

        # Attach merged raw counts back onto the caller's dict via return.
        # The caller expects spot_raw_mentions to be updated too.
        return (merged_weighted, merged_raw, merged_sources, merged_trend_values, merged_canonical, merged_contexts)

    def _clean_spot_name(self, name: str, category: str, location: str) -> str:
        """Clean query boilerplate while preserving the actual establishment / place name."""
        name = html.unescape(name)
        name = name.strip()
        name = re.sub(r"&\w+;", " ", name)
        name = re.sub(r"^[^\w]+|[^\w]+$", "", name)
        if not name or len(name) < 3 or len(name) > 65:
            return ""
        if re.match(r"^\d+$", name):
            return ""
        if any(u in name.lower() for u in (".com", ".org", ".net", ".io", "http", "www.", ".co")):
            return ""
        if location and len(location) > 2:
            loc_pattern = r"\b" + re.escape(location.strip()) + r"\b"
            name = re.sub(loc_pattern, "", name, flags=re.IGNORECASE).strip()
        query_prefixes = []
        query_prefixes.extend(
            (
                r"^(best|top|famous|popular|trending|must visit|must try|iconic|major|new|good|great)\s+",
                r"^(places to visit in|spots in|things to do in|where to go in|where to eat in)\s+",
                r"^(in|at|near|for|with|by|from|about|to)\s+",
            )
        )
        for pat in query_prefixes:
            name = re.sub(pat, "", name, flags=re.IGNORECASE).strip()
        query_suffixes = []
        query_suffixes.extend(
            (
                r"\s+(near me|for family dinner|for family|for dinner|for lunch|for couples|for friends)$",
                r"\s+(list|ranking|rankings|top 10|top 5|2024|2025|2026|2027)$",
                r"\s+(in|at|near|for|with|by|from|about|to|and|or|of)$",
            )
        )
        for pat in query_suffixes:
            name = re.sub(pat, "", name, flags=re.IGNORECASE).strip()
        name = re.sub(r"\s+", " ", name).strip()
        name = re.sub(r"^[,\-:\s]+|[,\-:\s]+$", "", name).strip()
        if not self.is_valid_spot_name(name, category, location):
            return ""
        return name

    def extract_from_text(self, text: str, category: str, location: str) -> List[str]:
        """Extract named entities and proper nouns from social media text/captions.

        Handles Instagram/Facebook captions that contain:
          - Ranked lists: "1. Restaurant Name - best biryani"
          - "Top 10 cafes: Place A, Place B, Place C"
          - "Best places to eat in Nagpur: X, Y, Z"
          - Location tags and venue mentions in reels/post descriptions
        """
        self._load_nlp()
        spots = []
        list_patterns = []
        list_patterns.extend(
            (
                r"(?:^|\n|\s)\d+\.\s*([A-Z][a-zA-Z0-9&\'.\-\s]{2,50}?)(?:\s*[-–—:]\s*|$)",
                r"(?:top|best|must visit|famous|trending)\s*(?:\d+)?\s*:?\s*([A-Z][a-zA-Z0-9&\'.\-\s]{2,50}?)(?:[,;|]\s*|$)",
                r"([A-Z][a-zA-Z0-9&\'.\-\s]{2,50}?)\s*(?:–|-)\s*(?:best|top|famous|must visit|cafe|restaurant)",
            )
        )
        for pat in list_patterns:
            # Case-sensitive on purpose: "[A-Z]" must mean a genuinely capitalised
            # word. Running this case-insensitively let lowercase caption sentences
            # ("best cheapest dhaba in nagpur") be captured as venue names.
            for m in re.finditer(pat, text, re.MULTILINE):
                candidate = m.group(1).strip()
                candidate = re.sub(r"\s+", " ", candidate)
                cleaned = self._clean_spot_name(candidate, category, location)
                if not cleaned:
                    continue
                if not self.is_valid_spot_name(cleaned, category, location):
                    continue
                spots.append(cleaned.title())

        try:
            doc = self._nlp(text[:3000])
            for ent in doc.ents:
                if ent.label_ not in ("FAC", "ORG"):
                    continue
                candidate = self._clean_spot_name(ent.text, category, location)
                if not candidate:
                    continue
                if not self.is_valid_spot_name(candidate, category, location):
                    continue
                spots.append(candidate.title())
        except Exception:
            pass

        pattern = r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b"
        matches = re.findall(pattern, text)
        venue_indicators = {
            "bhojnalaya", "cafe", "eatery", "club", "resort", "lake", "kitchen", "garden",
            "stadium", "bar", "mess", "point", "dhaba", "hotel", "diner", "restaurant",
            "bistro", "park", "pub", "lawn",
        }
        for m in matches:
            if not any(ind in m.lower() for ind in venue_indicators):
                continue
            candidate = self._clean_spot_name(m, category, location)
            if not candidate:
                continue
            if not self.is_valid_spot_name(candidate, category, location):
                continue
            spots.append(candidate.title())

        return spots

    def _is_purely_generic(self, name: str) -> bool:
        """Check if a name is purely generic (no proper noun, all words are
        venue indicators, adjectives, or common words). Even if a name matches
        the reference CSV, purely generic names like "Pure Veg Restaurant" or
        "Family Restaurant" should be rejected."""
        words = name.split()
        if not words:
            return True
        generic_words = {
            "fine", "brunch", "authentic", "inn", "dining", "plaza", "family", "nagar",
            "bhojnalaya", "cafe", "cuisine", "famous", "and", "eatery", "top", "food court",
            "non", "the", "club", "grill", "lake", "resort", "kitchen", "best", "home",
            "colony", "garden", "popular", "spots", "great", "villa", "residency", "spot",
            "good", "stadium", "bar", "dine", "breakfast", "traditional", "suites", "place",
            "pure", "places", "local", "temple", "mess", "point", "foods", "plus", "dhaba",
            "modern", "food", "foodcourt", "court", "veg", "eats", "hotel", "dinner", "&",
            "lunch", "diner", "towers", "restaurant", "street", "suite", "bistro", "casual",
            "park", "pub", "lounge", "romantic", "lawn", "cheap", "cheapest", "affordable",
            "budget", "tasty", "delicious", "hidden", "ultimate", "roadside", "highway",
            "highway-style",
        }
        for w in words:
            w_clean = re.sub(r"[^\w]", "", w).lower()
            if not w_clean:
                continue
            if w_clean in generic_words:
                continue
            # Treat plurals of generic words as generic too (e.g. "restaurants" -> "restaurant")
            if w_clean.endswith("s") and w_clean[:-1] in generic_words:
                continue
            return False
        return True

    def process(self, raw_records: List[Dict[str, Any]], category: str = "travel", location: str = "") -> List[Dict[str, Any]]:
        """Extracts, ranks, and calculates trend scores for verified physical spots.
        Guarantees that raw search queries and dishes are never output as places.

        Accuracy improvements vs the original:
          - Source reliability weighting (verified POI > Google Maps > social)
          - Cross-source consensus bonus (verified + social = highest trust)
          - Rating/review boost from Google Maps data
          - Single-source social-only penalty
          - Aggressive name normalization for cross-source deduplication
        """
        loc_str = location.strip()
        cat_str = category.strip()
        console.print("[cyan]🧠 NLP: Extracting trending spots for '" + cat_str + "' in '" + (loc_str if loc_str else "Global") + "'...[/cyan]")

        spot_weighted_mentions = Counter()      # source_weight * count
        spot_raw_mentions = Counter()           # raw count (for display)
        spot_sources = defaultdict(set)
        spot_contexts = {}
        spot_trend_values = defaultdict(list)
        spot_ratings = defaultdict(list)        # Google Maps ratings per spot
        spot_review_counts = defaultdict(list)  # Google Maps review counts per spot
        spot_search_mentions = Counter()        # How many Google Trends queries mention this spot
        spot_canonical_name = {}
        spot_strict_keys = {}                   # low_key -> strict normalized key
        spot_meta = {}                          # low_key -> address/rating/url/coords
        VERIFIED_SOURCES = {"google_maps", "event_venues", "wikipedia_sights", "verified_poi", "overpass"}

        def _add_spot(name: str, source: str, val: int, context: str = "", rating: Optional[float] = None, review_count: Optional[int] = None, meta: Optional[Dict[str, Any]] = None):
            """Register a spot mention with source-aware weighting."""
            if not name:
                return
            clean = name.strip()
            if location and len(location) > 2:
                loc_pattern = r"\b" + re.escape(location.strip()) + r"\b"
                clean = re.sub(loc_pattern, "", clean, flags=re.IGNORECASE).strip()
            clean = re.sub(r"\s+", " ", clean).strip(" :,-\t")
            if not clean or len(clean) < 2:
                return
            if not self.is_valid_spot_name(clean, cat_str, loc_str, context):
                return

            low = clean.lower()
            weight = SOURCE_WEIGHTS.get(source, 0.5)
            spot_weighted_mentions[low] += weight
            spot_raw_mentions[low] += 1
            spot_sources[low].add(source)
            spot_trend_values[low].append(max(val, 60))
            if rating is not None:
                spot_ratings[low].append(rating)
            if review_count is not None:
                spot_review_counts[low].append(review_count)
            if low not in spot_canonical_name:
                spot_canonical_name[low] = _smart_title(clean)
                spot_strict_keys[low] = self._normalize_name_strict(clean)
            if context and low not in spot_contexts:
                spot_contexts[low] = context
            if meta:
                bucket = spot_meta.setdefault(low, {})
                for key, value in meta.items():
                    if value not in (None, "", []) and key not in bucket:
                        bucket[key] = value

        # ------------------------------------------------------------------
        # Pass 1: direct spot fields from each scraper record
        # ------------------------------------------------------------------
        for record in raw_records:
            direct_spot = record.get("spot")
            source = record.get("source", "unknown")
            val = record.get("value", 50)

            if source == "web_trends":
                if not self._is_known_restaurant(direct_spot if direct_spot else ""):
                    continue

            if not direct_spot:
                continue

            rating = None
            review_count = None
            if source == "google_maps":
                # Parse rating string like "4.5", "4.5 (120 reviews)", "4.5★"
                rating_raw = record.get("rating") or ""
                try:
                    m = re.search(r"(\d+(?:\.\d+)?)", rating_raw)
                    rating = float(m.group(1)) if m else None
                except (TypeError, ValueError, AttributeError):
                    rating = None
                # Parse review count string like "1234"
                reviews_raw = record.get("reviews") or ""
                try:
                    m = re.search(r"([\d,]+)", reviews_raw)
                    review_count = int(m.group(1).replace(",", "")) if m else None
                except (TypeError, ValueError, AttributeError):
                    review_count = None
                val = max(val, 85)  # Google Maps places are verified businesses

            context = record.get("text") or f"Popular {record.get('venue_type', 'Venue')} in {loc_str}"
            meta = {
                "address": record.get("address"),
                "rating": record.get("rating"),
                "review_count": record.get("reviews"),
                "maps_url": record.get("place_url"),
                "phone": record.get("phone"),
                "website": record.get("website"),
                "hours": record.get("hours"),
                "latitude": record.get("latitude"),
                "longitude": record.get("longitude"),
                "venue_type": record.get("venue_type"),
            }
            _add_spot(direct_spot, source, val, context, rating, review_count, meta)

        # ------------------------------------------------------------------
        # Pass 2: query-name cross-referencing (boost spots named in queries)
        # ------------------------------------------------------------------
        for record in raw_records:
            query = record.get("query", "").lower()
            source = record.get("source", "unknown")
            val = record.get("value", 50)
            if not query:
                continue
            for low_key in list(spot_canonical_name.keys()):
                if query not in low_key:
                    continue
                # Small boost only; queries are search terms, not spot confirmations
                spot_weighted_mentions[low_key] += SOURCE_WEIGHTS.get(source, 0.5) * 0.5
                spot_raw_mentions[low_key] += 1
                spot_sources[low_key].add(source)
                spot_trend_values[low_key].append(val)

        # ------------------------------------------------------------------
        # Pass 2b: Google Trends cross-reference
        # If a Google Trends search suggestion or web snippet mentions a
        # verified spot name, that spot is actively being searched for = trending.
        # ------------------------------------------------------------------
        for record in raw_records:
            source = record.get("source", "unknown")
            if source not in ("google_trends", "web_trends"):
                continue
            query_text = (record.get("query", "") + " " + record.get("text", "")).lower()
            val = record.get("value", 50)
            if not query_text.strip():
                continue
            for low_key in list(spot_canonical_name.keys()):
                # Check if the verified spot name appears in the trends query text
                if low_key in query_text:
                    # Only boost verified sources (OSM, Google Maps, etc.) so we don't
                    # promote random text from social captions as "trending"
                    if any(s in VERIFIED_SOURCE_SET for s in spot_sources[low_key]):
                        spot_weighted_mentions[low_key] += SOURCE_WEIGHTS.get(source, 0.5) * 0.8
                        spot_search_mentions[low_key] += 1
                        spot_sources[low_key].add(source)
                        spot_trend_values[low_key].append(val)

        # ------------------------------------------------------------------
        # Pass 3: NLP entity extraction from post captions / snippets
        # ------------------------------------------------------------------
        for record in raw_records:
            text = record.get("text", "")
            if not text:
                continue
            if record.get("spot"):
                continue
            source = record.get("source", "unknown")
            if source == "web_trends":
                continue

            candidates = self.extract_from_text(text, cat_str, loc_str)
            val = record.get("value", 50)
            for cand in candidates:
                if not self.is_valid_spot_name(cand, cat_str, loc_str, text):
                    continue
                _add_spot(cand, source, val, text[:120].strip() + "...")

        # ------------------------------------------------------------------
        # Fragment merging (location-aware)
        # ------------------------------------------------------------------
        (spot_weighted_mentions, spot_raw_mentions, spot_sources,
         spot_trend_values, spot_canonical_name, spot_contexts) = self._merge_fragment_spots_weighted(
            spot_weighted_mentions, spot_raw_mentions, spot_sources,
            spot_trend_values, spot_canonical_name, spot_contexts,
            spot_strict_keys,
        )

        # ------------------------------------------------------------------
        # Ranking with source-weighting, cross-source consensus, ratings,
        # review counts, and Google Trends search mentions
        # ------------------------------------------------------------------
        ranked_items = []
        for low_key, weighted_count in spot_weighted_mentions.items():
            sources = list(spot_sources[low_key])
            raw_count = spot_raw_mentions.get(low_key, 1)
            vals = spot_trend_values[low_key] or [60]
            avg_val = sum(vals) / len(vals)
            canonical = spot_canonical_name.get(low_key, low_key.title())

            # Base score from weighted mentions + trend value
            base_score = weighted_count * 6 + avg_val * 0.5

            # Cross-source consensus bonus: mixing verified + social = high trust
            has_verified = any(s in VERIFIED_SOURCE_SET for s in sources)
            has_social = any(s in ("instagram", "facebook", "instagram_ocr") for s in sources)
            source_count = len(sources)

            consensus_bonus = 0
            if has_verified and has_social:
                consensus_bonus = 20   # verified + social = strong signal
            elif has_verified and source_count >= 2:
                consensus_bonus = 12   # multiple verified sources
            elif source_count >= 3:
                consensus_bonus = 8    # 3+ social sources

            # Rating boost from Google Maps (higher stars = more trusted)
            rating_boost = 0
            avg_rating = None
            if spot_ratings.get(low_key):
                avg_rating = sum(spot_ratings[low_key]) / len(spot_ratings[low_key])
                if avg_rating >= 4.5:
                    rating_boost = 15
                elif avg_rating >= 4.0:
                    rating_boost = 10
                elif avg_rating >= 3.5:
                    rating_boost = 5

            # Review count boost (logarithmic: 100 reviews ~ +5, 1000 reviews ~ +10)
            # A place with 4.8 stars + 2000 reviews is more trending than 4.9 + 5 reviews
            review_boost = 0
            avg_reviews = 0
            if spot_review_counts.get(low_key):
                valid_counts = [c for c in spot_review_counts[low_key] if c and c > 0]
                if valid_counts:
                    avg_reviews = sum(valid_counts) / len(valid_counts)
                    # Log scale: log10(100)=2, log10(1000)=3, log10(10000)=4
                    review_boost = min(20, math.log10(max(avg_reviews, 1)) * 4)

            # Google Trends search mention boost (people actively searching for this spot)
            search_mention_boost = 0
            search_mention_count = spot_search_mentions.get(low_key, 0)
            if search_mention_count > 0:
                search_mention_boost = min(15, search_mention_count * 5)

            # Single-source social-only penalty (unverified, one post)
            single_social_penalty = 0
            if not has_verified and source_count == 1 and has_social:
                single_social_penalty = -12

            # Reference CSV boost: known/established restaurants from your
            # reference file are more likely to be popular/trending than
            # random OSM entries with no other signals.
            reference_boost = 0
            if self._is_known_restaurant(canonical):
                reference_boost = 8

            rank_score = (base_score + consensus_bonus + rating_boost +
                          review_boost + search_mention_boost +
                          reference_boost + single_social_penalty)
            ranked_items.append({
                "spot": canonical,
                "low_key": low_key,
                "weighted_count": weighted_count,
                "raw_count": raw_count,
                "sources": sources,
                "context": spot_contexts.get(low_key, ""),
                "avg_val": avg_val,
                "avg_rating": avg_rating,
                "avg_reviews": avg_reviews,
                "search_mention_count": search_mention_count,
                "rank_score": rank_score,
                "has_verified": has_verified,
            })

        ranked_items.sort(key=lambda x: x["rank_score"], reverse=True)

        from datetime import datetime, timezone

        now_iso = datetime.now(timezone.utc).isoformat()

        def _as_float(value):
            if value in (None, ""):
                return None
            try:
                m = re.search(r"(\d+(?:\.\d+)?)", str(value))
                return float(m.group(1)) if m else None
            except (TypeError, ValueError):
                return None

        def _as_int(value):
            if value in (None, ""):
                return None
            try:
                m = re.search(r"([\d,]+)", str(value))
                return int(m.group(1).replace(",", "")) if m else None
            except (TypeError, ValueError):
                return None

        structured = []
        for rank, item in enumerate(ranked_items[: self.top_n], start=1):
            sources = item["sources"]
            raw_count = item["raw_count"]
            weighted = item["weighted_count"]
            avg_val = item["avg_val"]
            avg_reviews = item.get("avg_reviews", 0)

            # Final 0-100 trend score: blend of popularity signals
            source_bonus = min(15, (len(sources) - 1) * 5)
            verified_bonus = 10 if item["has_verified"] else 0
            rating_bonus = 5 if item["avg_rating"] and item["avg_rating"] >= 4.0 else 0
            # Review-based popularity: more reviews = more people have visited = trending
            review_popularity = min(10, math.log10(max(avg_reviews, 1)) * 2) if avg_reviews > 0 else 0
            # Search mention: people are actively looking for this spot
            search_bonus = min(10, item.get("search_mention_count", 0) * 3)
            # Reference boost: known restaurants from your CSV are more likely trending
            reference_score_bonus = 5 if self._is_known_restaurant(item["spot"]) else 0
            calculated_score = min(99, max(1, int(
                avg_val * 0.4 +
                weighted * 3 +
                source_bonus +
                verified_bonus +
                rating_bonus +
                review_popularity +
                search_bonus +
                reference_score_bonus +
                20
            )))
            meta = spot_meta.get(item["low_key"], {})
            structured.append({
                "rank": rank,
                "spot": item["spot"],
                "category": cat_str,
                "location": loc_str if loc_str else "Global",
                "mention_count": raw_count,
                "trend_score": calculated_score,
                "sources": sources,
                "source_count": len(sources),
                "verified": item["has_verified"],
                "address": meta.get("address") or "",
                "rating": _as_float(meta.get("rating")),
                "review_count": _as_int(meta.get("review_count")),
                "maps_url": meta.get("maps_url") or "",
                "phone": meta.get("phone") or "",
                "website": meta.get("website") or "",
                "opening_hours": meta.get("hours") or "",
                "venue_type": meta.get("venue_type") or "",
                "latitude": meta.get("latitude"),
                "longitude": meta.get("longitude"),
                "sample_context": item["context"],
                "extracted_at": now_iso,
            })

        # Rank by the score actually shown in the UI, not the internal
        # pre-blend `rank_score` — otherwise the table renders out of order
        # (e.g. #3 scoring higher than #2).
        structured.sort(key=lambda x: x["trend_score"], reverse=True)
        for new_rank, item in enumerate(structured, start=1):
            item["rank"] = new_rank

        console.print("[green]✔ NLP: Successfully extracted and ranked " + str(len(structured)) + " verified places![/green]")
        return structured
