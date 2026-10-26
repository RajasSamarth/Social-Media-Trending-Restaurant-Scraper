import json
import sys
import time
sys.path.insert(0, '.')

config = json.load(open("config.json", encoding="utf-8"))
from scrapers.reddit_scraper import RedditScraper

r = RedditScraper(config, location="Nagpur")
t0 = time.time()
posts = r.run_sync(category="restaurants", location="Nagpur")
elapsed = time.time() - t0

print("\n=== RESULT ===")
print("Records:", len(posts))
print("Elapsed: %.1fs" % elapsed)
print()

for p in posts[:15]:
    if p.get("spot"):
        print("  [%s] %s | sentiment=%.2f" % (
            p.get("subreddit", "?"), p["spot"], p.get("sentiment", 0.0)
        ))
        print("     %s" % p.get("context", "")[:110])
    else:
        print("  [%s] (text-only) sentiment=%.2f" % (
            p.get("subreddit", "?"), p.get("sentiment", 0.0)
        ))
        print("     %s" % p.get("text", "")[:140])
