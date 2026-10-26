"""
Offline regression tests for the Reddit scraper and spot-name validation.

Run:  python test_reddit_unit.py
(No network access required.)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from scrapers.reddit_scraper import RedditScraper
from place_extractor import PlaceExtractor

CONFIG = json.load(open("config.json", encoding="utf-8"))

RS = RedditScraper(CONFIG, location="Nagpur")
PE = PlaceExtractor(CONFIG, location="Nagpur")

PASSED = 0
FAILED = []


def check(label, condition, detail=""):
    global PASSED
    if condition:
        PASSED += 1
    else:
        FAILED.append(f"{label}: {detail}")


# ---------------------------------------------------------------------------
# Venue-name extraction
# ---------------------------------------------------------------------------
def test_extraction_keeps_real_venues():
    text = (
        "I recently tried a new spot called ORO's, and their Margherita pizza is "
        "amazing. People hype up Marco's. Lalamama Brewery is also good."
    )
    names = RS._extract_venue_names(text, "Nagpur")
    for expected in ("ORO's", "Marco's", "Lalamama Brewery"):
        check("real venue kept", expected in names, f"{expected} not in {names}")
    check("dish not extracted", "Margherita" not in names, str(names))


def test_extraction_bolded_and_single_word():
    text = (
        "I found out about **Perkleaf from Instagram**, and it has never "
        "disappointed. My go-to drinks are Mont Blanc, Cranberry Cold Brew."
    )
    names = RS._extract_venue_names(text, "Nagpur")
    check("bolded venue kept", "Perkleaf" in names, str(names))
    check("multiword venue kept", "Mont Blanc" in names, str(names))
    check("social platform filtered", not any("instagram" in n.lower() for n in names), str(names))
    check("dish filtered", not any("cranberry" in n.lower() for n in names), str(names))


def test_extraction_rejects_junk():
    junk_texts = [
        "You can try kathmando momos at Bajaj Nagar.",
        "I'm building Nothing Added - a clean-label snack brand from India.",
        "Today's weather was just too good to ignore, so I decided to step out.",
        "Look I am not any Brand Ambassador of any hotel but i genuinely liked their taste",
        "Avoid Rooftop Cafes or Nagpur Same.",
        "Sub Rules and Reddit 101. Please read before posting!",
    ]
    for text in junk_texts:
        names = RS._extract_venue_names(text, "Nagpur")
        check("junk rejected", names == [], f"{text!r} -> {names}")


# ---------------------------------------------------------------------------
# Relevance gate
# ---------------------------------------------------------------------------
def test_relevance_accepts_food_threads():
    post = {
        "title": "Best veg restaurants in Nagpur?",
        "text": "Best veg restaurants in Nagpur? I want recommendations",
        "subreddit": "nagpur",
    }
    check("food thread accepted", RS._is_relevant(post, "Nagpur", "restaurants"))


def test_relevance_rejects_meta_and_offtopic():
    meta = {
        "title": "Sub Rules and Reddit 101",
        "text": "Sub Rules and Reddit 101. Please read before posting!",
        "subreddit": "nagpur",
    }
    check("meta rejected", not RS._is_relevant(meta, "Nagpur", "restaurants"))

    housing = {
        "title": "Moving to Nagpur - best areas for a bachelor",
        "text": "Moving to Nagpur - best areas, nightlife and restaurants",
        "subreddit": "nagpur",
    }
    check("body-only topic rejected", not RS._is_relevant(housing, "Nagpur", "restaurants"))

    other_city = {
        "title": "Best restaurants in Mumbai",
        "text": "Best restaurants in Mumbai",
        "subreddit": "IndianFood",
    }
    check("cross-city rejected", not RS._is_relevant(other_city, "Nagpur", "restaurants"))


# ---------------------------------------------------------------------------
# Sentiment
# ---------------------------------------------------------------------------
def test_sentiment():
    check("positive sentiment", RS._sentiment("This place is amazing, must try!") > 0)
    check("negative sentiment", RS._sentiment("Terrible food, never again, avoid this place") < 0)


# ---------------------------------------------------------------------------
# Context-aware spot validation
# ---------------------------------------------------------------------------
def test_context_validation():
    check("venue word in name", PE.is_valid_spot_name("Hotel Ashoka", "restaurants", "Nagpur"))
    check(
        "bare name with food context",
        PE.is_valid_spot_name(
            "Whisk Taker", "restaurants", "Nagpur",
            "Whisk Taker is a home bakery with a new dessert drop",
        ),
    )
    check(
        "cafe context",
        PE.is_valid_spot_name("Mont Blanc", "restaurants", "Nagpur", "my go-to coffee place"),
    )
    check(
        "bare name without context rejected",
        not PE.is_valid_spot_name("Whisk Taker", "restaurants", "Nagpur", "random unrelated text"),
    )
    check(
        "generic phrase rejected",
        not PE.is_valid_spot_name("Rooftop Cafes", "restaurants", "Nagpur", "avoid rooftop cafes"),
    )


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    for fn in [
        test_extraction_keeps_real_venues,
        test_extraction_bolded_and_single_word,
        test_extraction_rejects_junk,
        test_relevance_accepts_food_threads,
        test_relevance_rejects_meta_and_offtopic,
        test_sentiment,
        test_context_validation,
    ]:
        fn()

    print(f"\n{PASSED} checks passed")
    if FAILED:
        print(f"{len(FAILED)} FAILED:")
        for f in FAILED:
            print("  -", f)
        sys.exit(1)
    print("ALL TESTS PASSED")
