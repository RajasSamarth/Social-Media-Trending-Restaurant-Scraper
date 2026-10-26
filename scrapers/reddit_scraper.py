"""
scrapers/reddit_scraper.py

Reddit scraper WITHOUT PRAW and WITHOUT Playwright.

Backends
--------
1. ARCTIC SHIFT ARCHIVE API (primary)
     https://arctic-shift.photon-reddit.com/api/posts/search
     https://arctic-shift.photon-reddit.com/api/comments/search
   No auth, no OAuth, no shared Reddit rate limit. Recent posts are sampled
   across several time windows and filtered locally (the archive's full-text
   `query` endpoint times out). Venue names are then extracted from the
   per-thread comments -- which is where recommendations actually live.

2. REDDIT RSS (fallback, used only if Arctic Shift returns nothing)
     https://www.reddit.com/search.rss?q=...        global thread search
     https://www.reddit.com/comments/{id}/.rss      per-thread comments
     https://www.reddit.com/r/{sub}/top.rss         subreddit fallback
   Works intermittently; 429s are common. Retried once with backoff.

Deliberately NOT used (all verified broken from this environment):

  - /search.json                 -> 403 for unauthenticated clients
  - /r/{sub}/search/.rss         -> 429 almost always
  - /r/{sub}/search.rss          -> 429 almost always
  - /r/{sub}/.rss (hot)          -> intermittent 429
  - old.reddit.com/*.rss         -> returns HTML ("Welcome to Reddit")
  - DuckDuckGo HTML search       -> HTTP 202 "anomaly" bot block after a few hits
  - Brave / Mojeek / Startpage   -> 429 / 403 / JS challenge
  - Pullpush                     -> 429 (paid scraping gate)
  - Playwright fallback          -> NotImplementedError on Windows event loops
  - PRAW                         -> requires OAuth credentials

Safety:
  - Requests spaced by `request_delay_sec` (default 3s for Arctic, 12s RSS)
  - Retries with backoff on 422/429/5xx; hard request cap per run
  - Disk cache under data/cache/reddit/ (24h TTL); empty results not cached
  - Global wall-clock cap (`run_timeout_sec`, default 150s)
  - Always degrades gracefully to [] -- never crashes or hangs the pipeline
"""

import asyncio
import functools
import hashlib
import html
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from rich.console import Console

console = Console()

# ---------------------------------------------------------------------------
# City -> subreddit mapping (Indian cities)
# ---------------------------------------------------------------------------
CITY_SUBREDDITS: Dict[str, List[str]] = {
    "mumbai": ["mumbai", "Bombay"],
    "delhi": ["delhi", "DelhiSocial"],
    "bangalore": ["bangalore", "bengaluru"],
    "bengaluru": ["bangalore", "bengaluru"],
    "goa": ["goa"],
    "hyderabad": ["hyderabad"],
    "chennai": ["chennai"],
    "kolkata": ["kolkata"],
    "pune": ["pune"],
    "ahmedabad": ["ahmedabad"],
    "jaipur": ["jaipur"],
    "kochi": ["kochi"],
    "varanasi": ["varanasi"],
    "agra": ["agra"],
    "chandigarh": ["chandigarh"],
    "lucknow": ["lucknow"],
    "udaipur": ["udaipur"],
    "manali": ["manali"],
    "shimla": ["shimla"],
    "rishikesh": ["rishikesh"],
    "ooty": ["ooty"],
    "pondicherry": ["pondicherry"],
    "puducherry": ["puducherry"],
    "kerala": ["kerala"],
    "amritsar": ["amritsar"],
    "mysore": ["mysore"],
    "gurugram": ["gurugram"],
    "noida": ["noida"],
    "navi mumbai": ["navimumbai"],
    "nagpur": ["nagpur"],
    "nashik": ["nashik"],
    "aurangabad": ["aurangabad"],
    "surat": ["surat"],
    "vadodara": ["vadodara"],
    "indore": ["indore"],
    "bhopal": ["bhopal"],
    "gwalior": ["gwalior"],
    "jabalpur": ["jabalpur"],
    "raipur": ["raipur"],
    "bhilai": ["bhilai"],
    "bilaspur": ["bilaspur"],
    "patna": ["patna"],
    "ranchi": ["ranchi"],
    "jamshedpur": ["jamshedpur"],
    "bhubaneswar": ["bhubaneswar"],
    "cuttack": ["cuttack"],
    "guwahati": ["guwahati"],
    "shillong": ["shillong"],
    "imphal": ["imphal"],
    "aizawl": ["aizawl"],
    "agartala": ["agartala"],
    "kohima": ["kohima"],
    "gangtok": ["gangtok"],
    "siliguri": ["siliguri"],
    "ludhiana": ["ludhiana"],
    "jalandhar": ["jalandhar"],
    "dehradun": ["dehradun"],
    "haridwar": ["haridwar"],
}

GENERAL_FOOD_SUBS = ["IndianFood", "indianfoodies", "India", "food"]

KNOWN_CITY_WORDS: Set[str] = {
    "mumbai", "bombay", "delhi", "new delhi", "noida", "gurgaon", "gurugram",
    "bangalore", "bengaluru", "hyderabad", "chennai", "madras", "kolkata",
    "calcutta", "pune", "poona", "ahmedabad", "surat", "vadodara", "baroda",
    "jaipur", "jodhpur", "udaipur", "ajmer", "kota", "lucknow", "kanpur",
    "nagpur", "nashik", "aurangabad", "solapur", "amravati", "akola", "kolhapur",
    "wardha", "bhandara", "gondia", "chandrapur", "yavatmal", "buldhana", "washim",
    "kamptee", "kalmeshwar", "butibori",
    "indore", "bhopal", "gwalior", "jabalpur", "raipur", "bhilai", "bilaspur",
    "patna", "ranchi", "jamshedpur", "bhubaneswar", "cuttack", "guwahati",
    "shillong", "imphal", "aizawl", "agartala", "kohima", "gangtok", "siliguri",
    "chandigarh", "ludhiana", "amritsar", "jalandhar", "dehradun", "haridwar",
    "goa", "kerala", "rajasthan", "maharashtra", "punjab", "gujarat",
    "karnataka", "tamil nadu", "west bengal", "odisha", "assam",
    "bihar", "jharkhand", "uttar pradesh", "madhya pradesh",
    "telangana", "andhra pradesh", "himachal pradesh", "uttarakhand",
    "jammu and kashmir", "ladakh", "sikkim", "meghalaya", "manipur",
    "mizoram", "tripura", "nagaland", "arunachal pradesh",
    "india", "world", "global", "worldwide",
}

# Generic venue suffixes that alone don't make a venue name
_GENERIC_VENUE_SUFFIXES = {
    "restaurant", "restaurants", "cafe", "cafes", "café", "dhaba", "dhabas",
    "hotel", "hotels", "eatery", "eateries", "kitchen", "bistro", "bar", "pub",
    "lounge", "grill", "bakery", "sweets", "pizzeria", "brewery", "club",
    "resort", "canteen", "corner", "hub", "joint", "diner", "mess", "thali",
    "biryani", "pizza", "food", "foods", "court", "plaza", "towers", "point",
    "spot", "places", "place", "station", "stand", "stall", "mall",
    "shop", "store", "outlet", "centre", "center",
}

# Words that appear in post titles/snippets but aren't venue names
_TITLE_STOP_WORDS = {
    "best", "top", "famous", "popular", "must", "try", "visit", "go", "places",
    "spots", "restaurants", "cafes", "food", "in", "at", "of", "and", "the",
    "a", "an", "for", "to", "near", "me", "my", "city", "street", "local",
    "recommendations", "recommendation", "list", "guide", "2024", "2025",
    "2026", "2027", "this", "that", "these", "those", "hidden", "gems",
    "underrated", "overrated", "budget", "affordable", "cheap", "expensive",
    "fine", "dining", "street", "fast", "veg", "non-veg", "non veg", "pure",
    "authentic", "traditional", "modern", "casual", "family", "couple",
    "friends", "date", "birthday", "anniversary", "dinner", "lunch", "breakfast",
    "brunch", "snacks", "sweets", "tea", "coffee", "chai", "delivery", "takeaway",
    "takeout", "online", "order", "menu", "reviews", "rating", "ratings",
    "things", "do", "see", "eat", "drinking", "drinks", "nightlife", "party",
    "pubs", "bars", "clubs", "lounges", "rooftop", "terrace", "view", "scenic",
    "same", "heading", "posted", "submit", "submitted", "link", "comments",
    "share", "add", "reply", "edit", "read", "more", "continue", "source",
    "reddit", "thread", "discussion", "recommend", "suggest", "suggestion",
    "opinion", "experience", "thanks", "thank", "please", "help", "need",
    "looking", "want", "good", "great", "nice", "new", "old", "open", "closed",
}

# Negation cues that flip sentiment
_NEGATION = {"not", "no", "never", "don't", "dont", "do not", "isn't", "isnt",
             "aren't", "arent", "wasn't", "wasnt", "weren't", "werent",
             "hasn't", "hasnt", "haven't", "havent", "won't", "wont",
             "wouldn't", "wouldnt", "couldn't", "couldnt", "shouldn't",
             "shouldnt", "without", "lack", "lacking"}

# Positive / negative sentiment keywords
_POSITIVE = {
    "best", "must try", "recommend", "worth", "amazing", "great", "excellent",
    "fantastic", "superb", "love", "loved", "awesome", "top", "favorite",
    "favourite", "go-to", "go to", "hidden gem", "underrated", "authentic",
    "delicious", "tasty", "yummy", "fresh", "hygienic", "clean", "friendly",
    "value", "affordable", "cheap", "budget", "packed", "busy", "popular",
    "famous", "legendary", "iconic", "must-visit", "must visit",
}

_NEGATIVE = {
    "worst", "avoid", "terrible", "bad", "awful", "horrible", "disgusting",
    "rude", "dirty", "unhygienic", "stale", "overrated", "overhyped", "hyped",
    "never again", "waste", "expensive", "overpriced", "scam", "ripoff",
    "food poisoning", "sick", "stomach", "flies", "cockroach", "mouse",
    "slow", "slow service", "wait", "ignored", "unresponsive", "arrogant",
    "disappointing", "mediocre", "average", "bland", "tasteless", "oily",
    "salty", "burnt", "raw", "cold", "small portion", "tiny", "skimpy",
}

# Strong food/venue hints: enough on their own to say "this post is about food".
_STRONG_HINTS = {
    "restaurant", "restaurants", "cafe", "cafes", "coffee", "food", "foods",
    "eat", "eating", "dining", "dinner", "lunch", "breakfast", "brunch",
    "snack", "snacks", "street food", "biryani", "pizza", "burger", "dhaba",
    "hotel", "bakery", "sweets", "dessert", "desserts", "kitchen", "menu",
    "dish", "dishes", "cuisine", "buffet", "thali", "momos", "sushi",
    "chinese", "south indian", "north indian", "veg", "nonveg", "non-veg",
    "foodie", "foodies", "taste", "tasty", "delicious", "flavour", "flavor",
    "eatery", "eateries", "bistro", "lounge", "grill", "pizzeria", "brewery",
    "canteen", "diner", "resort", "catering", "chai", "mocktail", "cocktail",
    "beverage", "drinks", "pub", "bar", "chicken", "rice", "fried rice",
    "paneer", "meal", "meals", "juice", "ice cream", "dosa", "idli", "vada",
    "samosa", "chaat", "paratha", "kebab", "tandoor", "roll", "shawarma",
    "noodles", "momos", "mess", "joint", "eats",
}

# Weaker hints: need at least two distinct ones to qualify as a food thread.
_WEAK_HINTS = {
    "recommend", "recommendation", "recommendations", "review", "overrated",
    "underrated", "ambience", "ambiance", "service", "staff", "waiter",
    "chef", "must try", "worth", "value", "portion", "hygiene", "crowd",
}

# Common capitalized English words that start sentences and are not venues.
_COMMON_CAPITALIZED = {
    "the", "this", "that", "these", "those", "there", "their", "then", "than",
    "when", "what", "where", "which", "while", "with", "would", "could",
    "should", "have", "here", "just", "like", "love", "make", "many", "most",
    "much", "my", "new", "not", "now", "one", "only", "other", "our", "out",
    "over", "some", "still", "such", "take", "very", "want", "well", "were",
    "will", "your", "also", "after", "again", "all", "any", "are", "because",
    "been", "before", "being", "both", "but", "can", "did", "does", "down",
    "each", "even", "every", "for", "from", "get", "got", "had", "has", "her",
    "him", "his", "how", "into", "its", "last", "more", "never", "next", "off",
    "old", "once", "same", "see", "she", "too", "two", "under", "use", "was",
    "way", "who", "why", "yes", "yet", "you", "rain", "bliss", "unexpected",
    "love", "emergency", "real",
    "affordable", "bro", "everyone", "people", "someone", "anyone", "nothing",
    "something", "anything", "everything", "today", "tomorrow", "yesterday",
    "morning", "evening", "night", "weekend", "monday", "tuesday", "wednesday",
    "thursday", "friday", "saturday", "sunday", "january", "february", "march",
    "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "instagram", "facebook", "reddit", "google",
    "youtube", "zomato", "swiggy", "porter", "whatsapp", "telegram",
}

# Words that are never part of a venue name. Used to trim junk from the
# edges of a capitalized phrase (e.g. "East India Company Not" -> "East India Company").
_NON_NAME_WORDS = {
    "not", "no", "and", "or", "but", "has", "have", "had", "is", "was",
    "are", "were", "be", "been", "being", "this", "that", "these", "those",
    "i", "i'm", "im", "you", "we", "they", "he", "she", "it", "yes", "yeah",
    "new", "old", "user", "users", "flairs", "meta", "sub", "rules", "rule",
    "read", "please", "before", "posting", "post", "thread", "physical",
    "menu", "unpleasant", "entitled", "pos", "share", "add", "comment",
    "reply", "edit", "more", "continue", "source", "reddit", "discussion",
    "suggest", "suggestion", "opinion", "experience", "thanks", "thank",
    "help", "need", "looking", "want", "good", "great", "nice", "best",
    "worst", "amazing", "awesome", "terrible", "bad", "delicious", "tasty",
    "famous", "popular", "top", "must", "try", "visit", "go", "went",
    "place", "places", "spot", "spots", "thing", "things", "time", "day",
    "today", "yesterday", "tomorrow", "week", "month", "year", "people",
    "friend", "friends", "family", "parents", "birthday", "anniversary",
    "mall", "road", "area", "market", "nagar", "colony", "square",
    "any", "i've", "find", "pure", "vegetarian", "veg", "nonveg",
    "non-veg", "buffet", "cuisine", "style", "type", "kind", "sort",
    "hello", "hi", "hey", "tier", "list", "ranking", "rankings",
    "personal", "brand", "it's", "its", "we're", "you're", "they're",
    "festival", "for", "from", "with", "about", "also", "just", "only",
    "still", "even", "back", "again", "now", "here", "there",
    "meetup", "meet", "gym", "nothing", "something", "anything",
    "snack", "snacks", "bakery", "bakeries",
    # Cuisines / descriptors that are not venue names
    "asian", "italian", "chinese", "indian", "japanese", "korean", "thai",
    "mexican", "continental", "american", "european", "mughlai", "punjabi",
    "neapolitan", "spanish", "french", "german", "arabian", "lebanese",
    "turkish", "vietnamese", "bengali", "gujarati", "rajasthani",
    "maharashtrian", "hyderabadi", "lucknowi", "awadhi", "kolhapuri",
    # Foreign places frequently mentioned in comparison
    "vietnam", "bali", "thailand", "singapore", "dubai", "london", "paris",
    "tokyo", "rome", "italy",
    "waiter", "waiters", "rajapeth", "porter",
}

# Common dish/menu items that show up capitalized but are not venue names.
_DISH_WORDS = {
    "biryani", "pizza", "burger", "dosa", "samosa", "thali", "chaat",
    "kebab", "curry", "momos", "noodles", "pasta", "sushi", "tacos",
    "shawarma", "roll", "rolls", "cheesecake", "americano", "latte",
    "mocha", "cappuccino", "espresso", "sandwich", "wrap", "wraps",
    "falooda", "kulfi", "gulab", "jamun", "rasmalai", "paneer", "tikka",
    "naan", "roti", "paratha", "pav", "bhaji", "vada", "idli", "uttapam",
    "margherita", "pepperoni", "alfredo", "carbonara", "ramen", "dimsum",
    "mohito", "mojito", "smoothie", "milkshake", "frappe", "cold", "brew",
    "saoji", "tarri", "poha", "jalebi", "samosa", "chole", "bhature",
    "cranberry", "tiramisu", "blueberry", "lemon", "cheesecake", "latte",
    "margherita", "pepperoni", "bbq", "barbecue", "tandoori", "masala",
}

# Titles that are clearly meta/announcement threads rather than recommendations.
_META_TITLE_WORDS = {
    "rules", "rule", "megathread", "flair", "flairs", "meta", "announcement",
    "wiki", "weekly", "daily", "monthly", "mod", "mods", "moderator", "intro",
    "introduction", "welcome", "pinned", "guidelines", "vacancy", "vacancies",
    "hiring", "job", "jobs", "salary", "intern", "internship", "paid",
}

# Neighborhood names that are locations, not venues. Skipped only when the
# whole extracted phrase is just the area name.
_AREA_NAMES = {
    "civil lines", "dhantoli", "dharampeth", "sadar", "sitabuldi", "manish nagar",
    "wardha road", "hingna road", "kamptee road", "ramdaspeth", "bajaj nagar",
    "nandanvan", "khamla", "pratap nagar", "trimurti nagar", "gokulpeth",
    "shankar nagar", "laxmi nagar", "hudkeshwar", "besa", "pipla", "mihan",
    "koradi road", "amravati road", "katol road", "sakkardara", "jaripatka",
}

# Browser-like headers (Reddit accepts these for RSS)
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/atom+xml, application/xml, text/xml, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.reddit.com/",
}


# Word-boundary hint matching. Plain substring checks are disastrous here:
# "eat" matches "great", "pub" matches "public", "tea" matches "teacher".
@functools.lru_cache(maxsize=None)
def _hints_re(hints: tuple):
    parts = sorted(hints, key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(re.escape(p) for p in parts) + r")\b", re.IGNORECASE)


def _has_hint(text: str, hints) -> bool:
    if not text or not hints:
        return False
    return bool(_hints_re(tuple(sorted(hints))).search(text))


# ---------------------------------------------------------------------------
# Cache helpers
# ---------------------------------------------------------------------------
def _cache_path(cache_dir: Path, key: str) -> Path:
    h = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    return cache_dir / f"{h}.json"


def _cache_get(cache_dir: Path, key: str, ttl_sec: float) -> Optional[list]:
    p = _cache_path(cache_dir, key)
    if not p.exists():
        return None
    try:
        if time.time() - p.stat().st_mtime > ttl_sec:
            return None
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _cache_put(cache_dir: Path, key: str, data: list) -> None:
    if not data:
        return  # never cache empty results -- one block shouldn't poison 24h
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with open(_cache_path(cache_dir, key), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def _reddit_post_id(url: str) -> str:
    m = re.search(r"/comments/([a-z0-9]+)", url or "", re.IGNORECASE)
    return m.group(1) if m else ""


def _reddit_subreddit(url: str) -> str:
    m = re.search(r"/r/([^/]+)/", url or "", re.IGNORECASE)
    return m.group(1) if m else ""


def _clean_title(title: str) -> str:
    title = (title or "").strip()
    title = re.sub(r"^title\s*:\s*", "", title, flags=re.IGNORECASE)
    return title


# ---------------------------------------------------------------------------
# Rate limiter
# ---------------------------------------------------------------------------
class _RateLimiter:
    """Ensures a minimum delay between consecutive requests."""

    def __init__(self, min_interval_sec: float):
        self.min_interval_sec = min_interval_sec
        self._last_call: Optional[float] = None
        self._lock = asyncio.Lock()

    async def acquire(self):
        async with self._lock:
            now = time.time()
            if self._last_call is not None:
                remaining = self.min_interval_sec - (now - self._last_call)
                if remaining > 0:
                    await asyncio.sleep(remaining)
            self._last_call = time.time()


# ---------------------------------------------------------------------------
# RedditScraper
# ---------------------------------------------------------------------------
class RedditScraper:
    """Reddit discovery via global search RSS + subreddit top RSS."""

    def __init__(self, config: Dict[str, Any], location: str = ""):
        cfg = config.get("reddit", {}) if isinstance(config, dict) else {}
        self.config = cfg
        self.location = location.strip()

        self.enabled = bool(cfg.get("enabled", True))
        self.subreddits_extra = cfg.get("subreddits_extra", []) or []
        self.backend = (cfg.get("backend") or "arctic").lower()
        self.arctic_base = (cfg.get("arctic_base") or "https://arctic-shift.photon-reddit.com/api").rstrip("/")
        self.post_windows_days = cfg.get("post_windows_days") or [0, 30, 90, 180, 365]
        self.posts_per_page = int(cfg.get("posts_per_page", 100) or 100)
        self.max_post_age_days = int(cfg.get("max_post_age_days", 730) or 730)
        self.max_posts_per_query = int(cfg.get("max_posts_per_query", 25) or 25)
        self.request_delay_sec = float(cfg.get("request_delay_sec", 3.0) or 3.0)
        self.retry_backoff_sec = float(cfg.get("retry_backoff_sec", 6.0) or 6.0)
        self.run_timeout_sec = float(cfg.get("run_timeout_sec", 120.0) or 120.0)
        self.cache_ttl_hours = float(cfg.get("cache_ttl_hours", 24.0) or 24.0)
        self.max_http_requests = int(cfg.get("max_http_requests", 12) or 12)
        self.max_queries = int(cfg.get("max_queries", 1) or 1)
        self.max_comment_threads = int(cfg.get("max_comment_threads", 3) or 3)
        self.comments_per_thread = int(cfg.get("comments_per_thread", 100) or 100)
        self.time_filter = cfg.get("time_filter", "year") or "year"

        self.cache_dir = Path("data/cache/reddit")
        self.user_agent = cfg.get("user_agent") or _HEADERS["User-Agent"]
        self._limiter = _RateLimiter(self.request_delay_sec)

        # Runtime state
        self._blocked_streak = 0
        self._http_requests = 0
        self._partial_records: List[Dict[str, Any]] = []

    # ------------------------------------------------------------------
    # Subreddit selection
    # ------------------------------------------------------------------
    def _city_subreddit(self, loc: str) -> str:
        subs = CITY_SUBREDDITS.get(loc.lower().strip(), [])
        if subs:
            return subs[0]
        return ""

    def _target_subreddit(self, loc: str) -> str:
        city = self._city_subreddit(loc)
        if city:
            return city
        if self.subreddits_extra:
            return self.subreddits_extra[0]
        return GENERAL_FOOD_SUBS[0]

    # ------------------------------------------------------------------
    # Arctic Shift archive API (primary backend, no auth, no RSS limits)
    # ------------------------------------------------------------------
    async def _fetch_json(self, url: str, cache_key: str, label: str) -> List[dict]:
        cached = _cache_get(self.cache_dir, cache_key, self.cache_ttl_hours * 3600)
        if cached is not None:
            return cached

        import httpx

        for attempt in range(3):
            if self._http_requests >= self.max_http_requests:
                return []
            await self._limiter.acquire()
            self._http_requests += 1
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(60.0),
                    headers={"User-Agent": "TrendingPlaces/1.0", "Accept": "application/json"},
                    follow_redirects=True,
                ) as client:
                    resp = await client.get(url)
            except Exception as e:
                console.print(f"[yellow]  [reddit] {label} error: {e}[/yellow]")
                return []

            if resp.status_code == 200:
                try:
                    data = resp.json().get("data") or []
                except Exception:
                    return []
                if data:
                    _cache_put(self.cache_dir, cache_key, data)
                return data

            # 422 = "Timeout. Maybe slow down a bit" from Arctic Shift.
            if resp.status_code in (422, 429, 500, 502, 503, 504):
                console.print(
                    f"[yellow]  [reddit] {label} HTTP {resp.status_code}, "
                    f"retry {attempt + 1}/3[/yellow]"
                )
                if attempt < 2:
                    await asyncio.sleep(self.retry_backoff_sec * (attempt + 1))
                    continue
                return []

            console.print(f"[yellow]  [reddit] {label} HTTP {resp.status_code}[/yellow]")
            return []

        return []

    @staticmethod
    def _normalize_arctic_post(p: dict) -> dict:
        title = _clean_title(p.get("title") or "")
        selftext = p.get("selftext") or ""
        if selftext.strip().lower() in ("[removed]", "[deleted]"):
            selftext = ""
        permalink = p.get("permalink") or ""
        if permalink and not permalink.startswith("http"):
            permalink = "https://www.reddit.com" + permalink
        return {
            "post_id": p.get("id") or "",
            "title": title,
            "text": f"{title} {selftext}".strip(),
            "selftext": selftext,
            "permalink": permalink,
            "subreddit": p.get("subreddit") or "",
            "upvotes": int(p.get("score") or 0),
            "num_comments": int(p.get("num_comments") or 0),
            "created_utc": int(p.get("created_utc") or 0),
            "stickied": bool(p.get("stickied")),
            "over_18": bool(p.get("over_18")),
        }

    @staticmethod
    def _normalize_arctic_comment(c: dict) -> Optional[dict]:
        body = c.get("body") or ""
        if not body or body.strip().lower() in ("[deleted]", "[removed]"):
            return None
        permalink = c.get("permalink") or ""
        if permalink and not permalink.startswith("http"):
            permalink = "https://www.reddit.com" + permalink
        return {
            "text": body,
            "link": permalink,
            "author": c.get("author") or "",
            "score": int(c.get("score") or 0),
        }

    async def _arctic_posts(self, subreddit: str) -> List[dict]:
        """Sample recent posts across several time windows (FTS is unusable)."""
        now = int(time.time())
        by_id: Dict[str, dict] = {}

        for days in self.post_windows_days:
            try:
                days = int(days)
            except (TypeError, ValueError):
                continue
            params = {
                "subreddit": subreddit,
                "limit": str(self.posts_per_page),
                "sort": "desc",
            }
            if days > 0:
                params["before"] = str(now - days * 86400)
            url = f"{self.arctic_base}/posts/search?{urllib.parse.urlencode(params)}"
            raw = await self._fetch_json(
                url, f"arctic:posts:{subreddit}:{days}", f"posts r/{subreddit} -{days}d"
            )
            for p in raw:
                post = self._normalize_arctic_post(p)
                if not post["post_id"] or not post["title"]:
                    continue
                if post["stickied"] or post["over_18"]:
                    continue
                if post["created_utc"]:
                    age_days = (now - post["created_utc"]) / 86400.0
                    if age_days > self.max_post_age_days:
                        continue
                by_id.setdefault(post["post_id"], post)

        return list(by_id.values())

    async def _arctic_comments(self, post_id: str) -> List[dict]:
        params = {
            "link_id": f"t3_{post_id}",
            "limit": str(max(10, self.comments_per_thread)),
        }
        url = f"{self.arctic_base}/comments/search?{urllib.parse.urlencode(params)}"
        raw = await self._fetch_json(
            url, f"arctic:comments:{post_id}", f"comments {post_id}"
        )
        out: List[dict] = []
        for c in raw:
            norm = self._normalize_arctic_comment(c)
            if norm:
                out.append(norm)
        return out

    # ------------------------------------------------------------------
    # RSS fetching (single choke point for rate limits / retries)
    # ------------------------------------------------------------------
    async def _fetch_feed(
        self, url: str, cache_key: str, label: str, parser=None
    ) -> List[dict]:
        cached = _cache_get(self.cache_dir, cache_key, self.cache_ttl_hours * 3600)
        if cached is not None:
            return cached

        import httpx

        for attempt in range(2):
            if self._blocked_streak >= 3:
                return []
            if self._http_requests >= self.max_http_requests:
                return []

            await self._limiter.acquire()
            self._http_requests += 1

            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(25.0),
                    headers={**_HEADERS, "User-Agent": self.user_agent},
                    follow_redirects=True,
                ) as client:
                    resp = await client.get(url)
            except Exception as e:
                console.print(f"[yellow]  [reddit] {label} error: {e}[/yellow]")
                return []

            if resp.status_code == 200:
                self._blocked_streak = 0
                posts = (parser or self._parse_atom_entries)(resp.text)
                if posts:
                    _cache_put(self.cache_dir, cache_key, posts)
                return posts

            if resp.status_code in (429, 403, 503):
                self._blocked_streak += 1
                console.print(
                    f"[yellow]  [reddit] {label} blocked "
                    f"({resp.status_code}), streak={self._blocked_streak}[/yellow]"
                )
                if attempt == 0 and self._blocked_streak < 2:
                    await asyncio.sleep(self.retry_backoff_sec)
                    continue
                return []

            console.print(f"[yellow]  [reddit] {label} HTTP {resp.status_code}[/yellow]")
            return []

        return []

    async def _search_rss(self, query: str) -> List[dict]:
        params = urllib.parse.urlencode({
            "q": query,
            "limit": str(max(10, self.max_posts_per_query)),
            "sort": "relevance",
            "t": self.time_filter,
        })
        url = f"https://www.reddit.com/search.rss?{params}"
        return await self._fetch_feed(url, f"search:{query}", f'search "{query}"')

    async def _top_rss(self, subreddit: str) -> List[dict]:
        params = urllib.parse.urlencode({
            "t": self.time_filter,
            "limit": str(max(10, self.max_posts_per_query)),
        })
        url = f"https://www.reddit.com/r/{subreddit}/top.rss?{params}"
        return await self._fetch_feed(url, f"top:{subreddit}:{self.time_filter}", f"r/{subreddit} top")

    async def _comments_rss(self, post_id: str) -> List[dict]:
        """Fetch a thread's comments via RSS. This is where venue names live."""
        if not post_id:
            return []
        url = f"https://www.reddit.com/comments/{post_id}/.rss?limit={max(10, self.comments_per_thread)}"
        return await self._fetch_feed(
            url, f"comments:{post_id}", f"comments {post_id}",
            parser=self._parse_comment_entries,
        )

    @staticmethod
    def _parse_comment_entries(xml_text: str) -> List[dict]:
        comments: List[dict] = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return comments

        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns):
            content_el = entry.find("a:content", ns)
            raw = content_el.text if content_el is not None and content_el.text else ""
            text = _strip_html(raw)
            if not text or len(text) < 5:
                continue
            if text.strip().lower() in ("[deleted]", "[removed]", "deleted", "removed"):
                continue
            link_el = entry.find("a:link", ns)
            link = link_el.get("href", "") if link_el is not None else ""
            author_el = entry.find("a:author/a:name", ns)
            author = author_el.text if author_el is not None and author_el.text else ""
            comments.append({"text": text, "link": link, "author": author})
        return comments

    @staticmethod
    def _parse_atom_entries(xml_text: str) -> List[dict]:
        posts: List[dict] = []
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError:
            return posts

        ns = {"a": "http://www.w3.org/2005/Atom"}
        for entry in root.findall("a:entry", ns):
            def get_text(tag: str) -> str:
                el = entry.find(f"a:{tag}", ns)
                return el.text.strip() if el is not None and el.text else ""

            title = _clean_title(get_text("title"))
            content = _strip_html(get_text("content"))
            link_el = entry.find("a:link", ns)
            link = link_el.get("href", "") if link_el is not None else ""
            if "/comments/" not in link:
                continue  # subreddit/user listing link, not a thread

            cat_el = entry.find("a:category", ns)
            subreddit = cat_el.get("term", "") if cat_el is not None else ""
            if not subreddit:
                subreddit = _reddit_subreddit(link)

            posts.append({
                "title": title,
                "text": f"{title} {content}".strip(),
                "selftext": content,
                "permalink": link.split("?")[0],
                "post_id": _reddit_post_id(link),
                "subreddit": subreddit,
                "upvotes": 0,
                "num_comments": 0,
            })
        return posts

    # ------------------------------------------------------------------
    # Relevance filtering
    # ------------------------------------------------------------------
    def _topic_ok(self, text: str, category: str) -> bool:
        if _has_hint(text, _STRONG_HINTS):
            return True
        cat_words = [w for w in re.findall(r"[a-z]+", category.lower()) if len(w) > 3]
        if any(re.search(r"\b" + re.escape(c) + r"\b", text) for c in cat_words):
            return True
        weak_hits = {h for h in _WEAK_HINTS if re.search(r"\b" + re.escape(h) + r"\b", text)}
        return len(weak_hits) >= 2

    def _has_strong_topic(self, text: str, category: str) -> bool:
        """True when the text itself names food/venue terms (no weak hints)."""
        if _has_hint(text, _STRONG_HINTS):
            return True
        cat_words = [w for w in re.findall(r"[a-z]+", category.lower()) if len(w) > 3]
        return any(re.search(r"\b" + re.escape(c) + r"\b", text) for c in cat_words)

    def _is_relevant(self, post: dict, loc: str, category: str) -> bool:
        title = (post.get("title") or "")
        text = (title + " " + (post.get("text") or "")).lower()
        title_low = title.lower()
        loc_l = loc.lower().strip()
        sub = (post.get("subreddit") or "").lower()

        if not text.strip():
            return False

        # Meta / announcement threads never name venues.
        title_words = set(re.findall(r"[a-z]+", title_low))
        if title_words & _META_TITLE_WORDS:
            return False

        # --- Topic gate: the TITLE must be food-related -------------------
        # Body-only mentions ("moving to Nagpur, any restaurants near X?")
        # produce far more noise than signal, so they don't qualify.
        if not self._has_strong_topic(title_low, category):
            return False

        city_subs = [s.lower() for s in CITY_SUBREDDITS.get(loc_l, [])]
        is_city_sub = sub in city_subs

        # --- Location gate ------------------------------------------------
        if loc_l not in ("india", "world", "global", "worldwide", ""):
            if not is_city_sub:
                # General subreddit (r/IndianFood, r/travelindia, ...):
                # the city must be in the title, and no other city may be.
                if loc_l not in title_low:
                    return False
                for city in KNOWN_CITY_WORDS:
                    if len(city) < 4 or city == loc_l:
                        continue
                    if re.search(r"\b" + re.escape(city) + r"\b", title_low):
                        return False

        # --- Body topic gate ---------------------------------------------
        return self._topic_ok(text, category)

    # ------------------------------------------------------------------
    # Venue extraction
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_text(text: str) -> str:
        if not text:
            return ""
        # Normalize curly quotes so "I’ve" matches "i've" in stop-word sets.
        text = text.replace("\u2019", "'").replace("\u2018", "'")
        text = text.replace("\u201c", '"').replace("\u201d", '"')
        text = re.sub(r"https?://\S+", " ", text)
        text = re.sub(r"/u/\w+", " ", text)
        text = re.sub(r"/r/\w+", " ", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"\s+", " ", text).strip()
        return text

    def _extract_venue_names(self, text: str, location: str = "") -> List[str]:
        text = self._clean_text(text)
        if not text:
            return []

        low_text = text.lower()
        if not _has_hint(low_text, _STRONG_HINTS):
            return []

        def _single_ok(word: str) -> bool:
            low = word.lower().replace("’", "'")
            if len(low) < 4 or len(low) > 25:
                return False
            if low in _NON_NAME_WORDS or low in _TITLE_STOP_WORDS:
                return False
            if low in _GENERIC_VENUE_SUFFIXES or low in KNOWN_CITY_WORDS:
                return False
            if low in _DISH_WORDS or low in _COMMON_CAPITALIZED:
                return False
            if low in _AREA_NAMES:
                return False
            if any(ch.isdigit() for ch in low):
                return False
            base = low[:-2] if low.endswith("'s") else low
            if base in _NON_NAME_WORDS or base in _TITLE_STOP_WORDS:
                return False
            if base in _COMMON_CAPITALIZED or base in _GENERIC_VENUE_SUFFIXES:
                return False
            if base in KNOWN_CITY_WORDS or base in _DISH_WORDS:
                return False
            if base in {
                "there", "it", "that", "here", "what", "she", "he", "who",
                "this", "where", "when", "how", "let", "everyone", "someone",
                "nothing", "something", "anything", "everything", "life",
            }:
                return False
            return True

        def _accept(cand: str) -> Optional[str]:
            """Trim and validate a candidate name; return display form or None."""
            orig_words = cand.split()
            # Neighborhood names are locations, not venues. Check before
            # trimming ("Bajaj Nagar" must not collapse to "Bajaj").
            if " ".join(orig_words).lower().strip(" .,!?") in _AREA_NAMES:
                return None

            words = list(orig_words)
            removed: List[str] = []
            while words and words[0].lower().strip("'’") in _NON_NAME_WORDS:
                removed.append(words.pop(0))
            while words and words[-1].lower().strip("'’") in _NON_NAME_WORDS:
                removed.append(words.pop())
            if not words or len(words) > 4:
                return None

            # Edge-trimming must not turn a multi-word phrase into a lone
            # generic word ("Nothing Added" -> "Added"). Articles are fine:
            # "The Ashok" -> "Ashok".
            if (
                len(orig_words) > 1
                and len(words) == 1
                and any(w.lower().strip("'’") not in {"the", "a", "an"} for w in removed)
            ):
                return None

            low_words = [w.lower().replace("’", "'") for w in words]
            if any(w in _NON_NAME_WORDS for w in low_words):
                return None
            # Imperative/negative openers are not venue names:
            # "Avoid Rooftop Cafes", "Try this place" (name is elsewhere).
            if low_words[0] in _NEGATION or low_words[0] in {
                "avoid", "skip", "don't", "dont", "never", "go", "visit",
                "try", "check", "see", "eat", "order", "share", "add",
                "closed", "shut", "worst", "best",
            }:
                return None
            if any(re.search(r"\d", w) for w in words):
                return None
            if any(w in _DISH_WORDS for w in low_words):
                return None
            if all(w in KNOWN_CITY_WORDS for w in low_words):
                return None
            meaningful = [
                w for w in low_words
                if w not in _GENERIC_VENUE_SUFFIXES
                and w not in _TITLE_STOP_WORDS
                and w not in KNOWN_CITY_WORDS
            ]
            if not meaningful:
                return None
            if len(words) == 1 and not _single_ok(words[0]):
                return None
            phrase = " ".join(words)
            if len(phrase) < 4 or len(phrase) > 60:
                return None
            if phrase.lower() in _AREA_NAMES:
                return None
            # Preserve internal caps/apostrophes: "ORO's", not "Oro'S".
            return " ".join(w[:1].upper() + w[1:] for w in words)

        venues: List[str] = []

        # 1) Capitalized multi-word phrases (2-4 words).
        for m in re.finditer(
            r"\b([A-Z][a-zA-Z'’]+(?:\s+[A-Z][a-zA-Z'’]+){1,3})\b", text
        ):
            name = _accept(m.group(1))
            if name:
                venues.append(name)

        # 2) Bolded names: "**Perkleaf from Instagram**" -> Perkleaf.
        for m in re.finditer(r"\*\*([^*\n]{2,60})\*\*", text):
            lead = re.match(
                r"([A-Z][a-zA-Z'’]+(?:\s+[A-Z][a-zA-Z'’]+){0,3})", m.group(1).strip()
            )
            if not lead:
                continue
            name = _accept(lead.group(1))
            if name:
                venues.append(name)

        # 3) Explicitly introduced: "a new spot called ORO's".
        for m in re.finditer(
            r"\b(?:called|named)\s+(?:the\s+)?"
            r"([A-Z][a-zA-Z'’]+(?:\s+[A-Z][a-zA-Z'’]+){0,3})",
            text,
        ):
            name = _accept(m.group(1))
            if name:
                venues.append(name)

        # 4) Possessives: "ORO's", "Marco's" (but not "There's", "It's").
        for m in re.finditer(r"\b([A-Z][a-zA-Z]{2,20}'s)\b", text):
            name = _accept(m.group(1))
            if name:
                venues.append(name)

        # 5) Sentence-initial proper noun + is/are: "Dastarkhan is good".
        for m in re.finditer(
            r"(?:^|[.!?]\s+)([A-Z][a-zA-Z'’]{3,20})\s+(?:is|are|was|were)\b", text
        ):
            name = _accept(m.group(1))
            if name:
                venues.append(name)

        # 6) Single word followed by a venue suffix: "Perkleaf cafe".
        for m in re.finditer(
            r"\b([A-Z][a-zA-Z'’]{3,20})\s+"
            r"(?:cafe|restaurant|hotel|dhaba|bakery|brewery|bistro|lounge|"
            r"kitchen|eatery|diner|grill|bar|pub)\b",
            text,
        ):
            name = _accept(m.group(1))
            if name:
                venues.append(name)

        # Dedupe preserving order
        seen: Set[str] = set()
        out: List[str] = []
        for v in venues:
            k = v.lower()
            if k in seen:
                continue
            seen.add(k)
            out.append(v)
        return out

    def _sentiment(self, text: str) -> float:
        low = text.lower()
        # Strip punctuation so "amazing," / "try!" match the keyword sets.
        tokens = re.findall(r"[a-z]+(?:'[a-z]+)?", low)
        score = 0.0
        for i, tok in enumerate(tokens):
            is_pos = tok in _POSITIVE
            is_neg = tok in _NEGATION or tok in _NEGATIVE
            if not (is_pos or is_neg):
                continue
            base = 1.0 if (is_pos and tok not in _NEGATIVE) else -1.0
            window = " ".join(tokens[max(0, i - 2):i + 3])
            for phrase in ("must try", "go to", "go-to", "never again",
                           "food poisoning", "slow service", "value for money",
                           "worth it", "hidden gem"):
                if phrase in window:
                    base *= 1.5
                    break
            segment = " ".join(tokens[max(0, i - 6):i])
            if any(neg in segment for neg in _NEGATION):
                base = -base
            score += base
        if score == 0:
            return 0.0
        return max(-1.0, min(1.0, score / max(1, len(tokens) * 0.1)))

    # ------------------------------------------------------------------
    # Record building
    # ------------------------------------------------------------------
    @staticmethod
    def _thread_score(post: dict, loc: str) -> int:
        """Rank threads by how likely their comments contain recommendations."""
        title = (post.get("title") or "").lower()
        text = (post.get("text") or "").lower()
        score = 0
        if re.search(
            r"\b(best|recommend|recommendations|suggest|suggestions|"
            r"favourite|favorite|top|must|where|which|what)\b",
            title,
        ):
            score += 5
        if loc.lower() in title:
            score += 3
        if len(text) > 150:
            score += 2
        if re.search(r"\b(restaurant|cafe|food|eat|dining|dhaba)\b", title):
            score += 2
        city_subs = [s.lower() for s in CITY_SUBREDDITS.get(loc.lower(), [])]
        if (post.get("subreddit") or "").lower() in city_subs:
            score += 10  # the city's own subreddit is by far the best signal
        # Engagement: threads with many comments contain many recommendations.
        score += min(20, (post.get("num_comments") or 0) // 3)
        score += min(6, (post.get("upvotes") or 0) // 25)
        if any(w in title.split() for w in ("closed", "shut", "avoid", "worst", "bad")):
            score -= 3
        return score

    def _comment_matches_city(self, text: str, loc: str) -> bool:
        low = text.lower()
        loc_l = loc.lower().strip()
        if loc_l in ("india", "world", "global", "worldwide", ""):
            return True
        if loc_l in low:
            return True
        for city in KNOWN_CITY_WORDS:
            if len(city) < 4 or city == loc_l:
                continue
            if re.search(r"\b" + re.escape(city) + r"\b", low):
                return False
        return True

    def _records_from_text(
        self, post: dict, text: str, loc: str, permalink: str
    ) -> List[Dict[str, Any]]:
        text = self._clean_text(text)
        if len(text) < 20:
            return []
        names = self._extract_venue_names(text, loc)
        if not names:
            return []
        sentiment = self._sentiment(text)
        base = {
            "source": "reddit",
            "text": text[:900],
            "context": (post.get("title") or "")[:200],
            "permalink": permalink or post.get("permalink", ""),
            "subreddit": post.get("subreddit", ""),
            "upvotes": post.get("upvotes", 0),
            "num_comments": post.get("num_comments", 0),
            "sentiment": sentiment,
            "reddit_post_id": post.get("post_id", ""),
        }
        return [{**base, "spot": n, "value": 55} for n in names]

    def _records_from_comments(
        self, post: dict, comments: List[dict], loc: str
    ) -> List[Dict[str, Any]]:
        """Aggregate venue mentions across a thread's comments."""
        stats: Dict[str, dict] = {}
        for c in comments:
            text = self._clean_text(c.get("text", ""))
            if len(text) < 10:
                continue
            if not self._comment_matches_city(text, loc):
                continue
            names = self._extract_venue_names(text, loc)
            if not names:
                continue
            sentiment = self._sentiment(text)
            for n in names:
                k = n.lower()
                st = stats.setdefault(k, {
                    "name": n,
                    "count": 0,
                    "sentiments": [],
                    "samples": [],
                    "link": c.get("link") or post.get("permalink", ""),
                })
                st["count"] += 1
                st["sentiments"].append(sentiment)
                if len(st["samples"]) < 2:
                    st["samples"].append(text)

        records: List[Dict[str, Any]] = []
        for st in stats.values():
            avg_sent = (
                sum(st["sentiments"]) / len(st["sentiments"]) if st["sentiments"] else 0.0
            )
            # More independent commenters recommending a place => stronger signal.
            value = min(80, 55 + 5 * (st["count"] - 1))
            records.append({
                "spot": st["name"],
                "source": "reddit",
                "text": " ".join(st["samples"])[:600],
                "context": (post.get("title") or "")[:200],
                "permalink": st["link"],
                "subreddit": post.get("subreddit", ""),
                "upvotes": post.get("upvotes", 0),
                "num_comments": post.get("num_comments", 0),
                "value": value,
                "sentiment": avg_sent,
                "reddit_post_id": post.get("post_id", ""),
                "mention_count": st["count"],
            })
        return records

    @staticmethod
    def _dedupe_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        seen: Set[tuple] = set()
        out: List[Dict[str, Any]] = []
        for r in records:
            key = ((r.get("spot") or "").lower(), r.get("permalink") or "")
            if key in seen:
                continue
            seen.add(key)
            out.append(r)
        return out

    # ------------------------------------------------------------------
    # Discovery
    # ------------------------------------------------------------------
    async def run(self, category: str = "restaurants", location: str = "") -> List[Dict[str, Any]]:
        if not self.enabled:
            return []
        loc = (location or self.location).strip()
        if not loc:
            return []

        try:
            return await asyncio.wait_for(
                self._run_inner(category, loc), timeout=self.run_timeout_sec
            )
        except asyncio.TimeoutError:
            console.print(
                f"[yellow]  [reddit] timed out after {self.run_timeout_sec:.0f}s "
                f"-- returning partial results[/yellow]"
            )
            return self._partial_records

    async def _run_inner(self, category: str, loc: str) -> List[Dict[str, Any]]:
        if self.backend == "arctic":
            records = await self._run_arctic(category, loc)
            if records:
                return records
        return await self._run_rss(category, loc)

    async def _run_arctic(self, category: str, loc: str) -> List[Dict[str, Any]]:
        """Arctic Shift archive API: sample recent posts, then fetch comments."""
        sub = self._target_subreddit(loc)
        posts = await self._arctic_posts(sub)
        if not posts:
            console.print(f"[yellow]  [reddit] Arctic Shift returned no posts for r/{sub}[/yellow]")
            return []

        relevant = [p for p in posts if self._is_relevant(p, loc, category)]
        relevant.sort(key=lambda p: self._thread_score(p, loc), reverse=True)
        if not relevant:
            console.print(
                f"[yellow]  [reddit] no relevant threads in "
                f"{len(posts)} r/{sub} posts[/yellow]"
            )
            return []

        records: List[Dict[str, Any]] = []
        # Post bodies (self posts that list venues).
        for p in relevant:
            records.extend(
                self._records_from_text(p, p.get("selftext", ""), loc, p.get("permalink", ""))
            )

        # Comments are where the venue names live.
        threads_with_comments = 0
        for p in relevant:
            if threads_with_comments >= self.max_comment_threads:
                break
            if self._http_requests >= self.max_http_requests:
                break
            if (p.get("num_comments") or 0) <= 0:
                continue  # no comments to fetch
            comments = await self._arctic_comments(p["post_id"])
            if not comments:
                continue
            threads_with_comments += 1
            records.extend(self._records_from_comments(p, comments, loc))
            self._partial_records = self._dedupe_records(records)

        records = self._dedupe_records(records)
        self._partial_records = records
        if records:
            console.print(
                f"[green]  [reddit] {len(records)} venue records from "
                f"{len(relevant)} threads ({threads_with_comments} with comments)[/green]"
            )
        return records

    async def _run_rss(self, category: str, loc: str) -> List[Dict[str, Any]]:
        """Fallback: Reddit's own search/top/comment RSS (rate limited)."""
        merged: Dict[str, dict] = {}

        # --- 1) Global search RSS -----------------------------------------
        query = f"{loc} {category}"
        for p in await self._search_rss(query):
            merged[p["post_id"]] = p

        # --- 2) Fallback: city top feed when search yields nothing ---------
        relevant = [p for p in merged.values() if self._is_relevant(p, loc, category)]
        if not relevant and self._blocked_streak < 3:
            sub = self._target_subreddit(loc)
            for p in await self._top_rss(sub):
                merged.setdefault(p["post_id"], p)
            relevant = [p for p in merged.values() if self._is_relevant(p, loc, category)]

        # --- 3) Rank relevant threads --------------------------------------
        relevant.sort(key=lambda p: self._thread_score(p, loc), reverse=True)

        records: List[Dict[str, Any]] = []

        # Extract from post bodies first (self posts that list venues).
        for p in relevant:
            records.extend(
                self._records_from_text(p, p.get("selftext", ""), loc, p.get("permalink", ""))
            )

        # --- 4) Comment RSS for the most promising threads -----------------
        threads_with_comments = 0
        for p in relevant:
            if threads_with_comments >= self.max_comment_threads:
                break
            if self._blocked_streak >= 3:
                break
            if self._http_requests >= self.max_http_requests:
                break

            comments = await self._comments_rss(p["post_id"])
            if not comments:
                continue
            threads_with_comments += 1
            records.extend(self._records_from_comments(p, comments, loc))
            self._partial_records = self._dedupe_records(records)

        records = self._dedupe_records(records)
        self._partial_records = records
        if records:
            console.print(
                f"[green]  [reddit] {len(records)} venue records from "
                f"{len(relevant)} threads ({threads_with_comments} with comments)[/green]"
            )
        else:
            console.print(
                f"[yellow]  [reddit] no venue records "
                f"({len(relevant)} candidate threads)[/yellow]"
            )
        return records

    # ------------------------------------------------------------------
    # Sync wrapper
    # ------------------------------------------------------------------
    def run_sync(self, category: str = "restaurants", location: str = "") -> List[Dict[str, Any]]:
        return asyncio.run(self.run(category, location))
