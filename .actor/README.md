# Trending Places & Spots Scraper

Trending Places & Spots Scraper turns a category and location into a clean, structured dataset of verified restaurants, cafes, parks, attractions and event venues you can filter, export, and monitor.

Give it a category (for example `restaurants`, `cafes`, `parks`, `garba events`) and a location (for example `Nagpur`, `Mumbai`, `Goa`, `Dubai`) and it returns one row per place with the name, trend score, address, rating, review count, Google Maps link, phone, website, opening hours and coordinates where available.

It combines Instagram hashtags, Facebook public posts, Google Trends search signals and OpenStreetMap verified POIs, then uses NLP to deduplicate and rank real venues by how often and where they are mentioned. Because it runs on Apify, you also get scheduling, run monitoring, proxy rotation, an API and integrations without maintaining a server.

## What data can you extract?

| Field | Example | Meaning |
|-------|---------|---------|
| rank | 1 | Position in the ranked result list |
| spot | Tandoori Villa | Verified place name |
| category | restaurants | Search category |
| location | Nagpur | Search location |
| trend_score | 86 | 0–100 ranking score (higher = more trending) |
| mention_count | 4 | How often the place appeared across sources |
| sources | verified_poi, instagram, google_trends | Which sources mentioned the place |
| source_count | 3 | Number of distinct sources |
| verified | true | Whether a verified place source confirmed the venue |
| address | West High Court Road, Dharampeth, Nagpur | Street address when available |
| rating | 4.2 | Google Maps rating when available |
| review_count | 669 | Google Maps review count when available |
| maps_url | https://www.google.com/maps/place/... | Google Maps link when available |
| phone | +91 98765 43210 | Phone number when available |
| website | https://example.com | Website when available |
| opening_hours | Mon–Sun: 11:00–23:00 | Opening hours when available |
| venue_type | Restaurant | Type of venue |
| latitude | 21.1381 | Latitude when available |
| longitude | 79.0558 | Longitude when available |
| sample_context | Verified venue: Tandoori Villa (Restaurant) located in Nagpur | Snippet from the source that mentioned the place |
| extracted_at | 2026-10-27T10:15:42+00:00 | When the spot was extracted |

Each run also writes:

- **Dataset** — one row per place, ready for CSV, Excel, Sheets, BigQuery or an API.
- **SUMMARY** — search metadata, total spots found, source breakdown and raw record count.
- **OUTPUT** — the same dataset rows, stored in the key-value store for easy download.

## Why use this Actor?

- **Real places, not directory spam.** OpenStreetMap and Google Maps verify that every result is a real physical venue, not just a platform name like Zomato or Tripadvisor.
- **Social trend signals.** Instagram hashtags and Facebook posts show what people are recommending right now, not what a static directory lists.
- **Live search context.** Google Trends and autocomplete show what people are actively searching for in your location.
- **NLP trend score.** Mentions are deduplicated and weighted by source reliability, so a cafe named on Instagram *and* confirmed by OpenStreetMap ranks above a one-off mention.
- **Rich contact details.** Address, rating, reviews, phone, website, opening hours and coordinates where available.
- **Excel ready.** Every run saves a clean dataset you can download as CSV, Excel or JSON, or pull through the Apify API.
- **Apify Proxy on by default.** Browser traffic is routed through Apify Proxy, the main lever against Instagram and Google Maps returning empty results to datacenter IPs.
- **Any category, any city.** Works for restaurants, cafes, street food, parks, tourist attractions, garba events, gyms, salons and more.
- **No login required.** Public hashtag and directory data is collected without any Instagram or Facebook account. Cookies are optional and only needed for authenticated Reel downloads.

## How to use it

1. Enter a **category** (for example `restaurants`) and a **location** (for example `Nagpur`).
2. Keep the default **sources** (Instagram, Facebook, Google Trends, OpenStreetMap) or add Reddit and optional Google Maps.
3. Set **Maximum places** (default 50) and run.
4. Open the **Dataset** tab, or download the results as JSON, CSV or Excel.
5. For monitoring, attach a **schedule** and a **webhook** so you get notified when new trending places appear.

No Instagram or Facebook login, and no API key, is required.

## Inputs

| Input | Type | What it does |
|-------|------|--------------|
| category | string | Type of place to find, e.g. restaurants, cafes, parks, garba events |
| location | string | City, region or country, e.g. Nagpur, Mumbai, Goa, Dubai, India |
| sources | array | Instagram, Facebook, Google Trends, OpenStreetMap, Reddit, Google Maps, Overpass |
| pipeline | enum | social (recommended), optimized or google_maps |
| max_spots | integer | 1–200 places to return in the dataset |
| proxyConfiguration | object | Apify Proxy settings; Apify Proxy is used by default |
| instagram_cookies | string | Optional Instagram session cookies for authenticated Reel downloads |

## Example inputs

### Restaurants in Nagpur (default, social-first)

```json
{
  "category": "restaurants",
  "location": "Nagpur",
  "sources": ["instagram", "facebook", "google", "venues"],
  "pipeline": "social",
  "max_spots": 50
}
```

### Cafes in Goa with Google Maps contact details

```json
{
  "category": "cafes",
  "location": "Goa",
  "sources": ["instagram", "facebook", "google", "venues", "google_maps"],
  "pipeline": "google_maps",
  "max_spots": 100
}
```

### Parks and gardens with Reddit community discussion

```json
{
  "category": "parks",
  "location": "Nagpur",
  "sources": ["instagram", "facebook", "google", "venues", "reddit"],
  "pipeline": "social",
  "max_spots": 50
}
```

### Weekly trend watch (scheduled)

```json
{
  "category": "restaurants",
  "location": "Dubai",
  "sources": ["instagram", "facebook", "google", "venues"],
  "pipeline": "social",
  "max_spots": 100
}
```

Save this as a task and attach an Apify schedule to run weekly.

## Output

### Dataset

One row per place. Rows are ordered by trend score unless capped by max_spots. Places with no verified source are still returned but flagged with `verified: false`, so you can filter them out downstream.

```json
{
  "rank": 1,
  "spot": "Tandoori Villa",
  "category": "restaurants",
  "location": "Nagpur",
  "mention_count": 4,
  "trend_score": 86,
  "sources": ["verified_poi", "instagram", "google_trends"],
  "source_count": 3,
  "verified": true,
  "address": "West High Court Road, Dharampeth, Nagpur",
  "rating": 4.2,
  "review_count": 669,
  "maps_url": "https://www.google.com/maps/place/...",
  "phone": "+91 98765 43210",
  "website": "https://example.com",
  "opening_hours": "Mon–Sun: 11:00–23:00",
  "venue_type": "Restaurant",
  "latitude": 21.1381,
  "longitude": 79.0558,
  "sample_context": "Verified venue: Tandoori Villa (Restaurant) located in Nagpur",
  "extracted_at": "2026-10-27T10:15:42+00:00"
}
```

### SUMMARY

A compact JSON record stored in the key-value store under `OUTPUT` with the search parameters, total_spots, total_raw_records, source_counts, pipeline and scraped_at.

### OUTPUT

The same dataset rows are also available in the key-value store for easy download as JSON, CSV, Excel or XML.

## How the trend score works

The Actor combines:

- **Source reliability** — verified map data counts more than a single social post.
- **Cross-source consensus** — a place mentioned on Instagram *and* confirmed by OpenStreetMap ranks highest.
- **Search interest** — mentions in Google Trends and autocomplete boost the score.
- **Ratings and reviews** — optional Google Maps data adds a popularity signal.
- **Mention frequency** — repeated social mentions raise the score.
- **Single-source penalty** — unverified one-off social mentions are pushed down, which filters out noise.

Scores are relative to the current search. They are useful for sorting and comparison, not as an absolute metric across different runs.

## Scheduling

Create a schedule in Apify Console → Schedules and point it at this Actor. Use the same input JSON each time to track how trending places change week over week:

```json
{
  "category": "restaurants",
  "location": "Nagpur",
  "sources": ["instagram", "facebook", "google", "venues"],
  "pipeline": "social",
  "max_spots": 50
}
```

A weekly run every Monday gives you a simple trending-places report without any server.

## How much does it cost?

This Actor is paid per result, with a small per-run start fee:

| Event | Price |
|-------|-------|
| Place result | $5 per 1,000 rows ($0.005 per row) |
| Actor start | $0.00 (free to start) |

A typical 50-place run costs about **$0.25**; a 200-place run costs about **$1.00**. The per-result price includes the dataset rows and all extracted fields. Apify platform usage is included in the per-event price.

You are charged only for places that are saved to the dataset.  
A run that returns no places is charged only the start fee (if any).  
Set **max_spots** to cap the cost of a run.  
Apify's **Maximum charge** setting caps your spend per run. If the cap is reached, the Actor stops saving rows, so you are not charged for data you did not receive.

## FAQ

**Do I need a proxy?**  
Apify Proxy is on by default and recommended. Instagram and Google sometimes serve empty results or consent screens to datacenter IPs. If a run returns nothing, retry, switch the proxy group, or run without a proxy from a residential IP.

**Why did I get zero places?**  
The most common causes are a proxy/IP block, a social-platform consent screen, or a category/location with almost no public mentions. Check the run log — it shows how many records each source returned.

**Is this an official Instagram, Facebook or Google API?**  
No. It reads publicly available search results and directory data. It is not affiliated with, endorsed by or sponsored by Meta, Google or OpenStreetMap. "Instagram", "Facebook" and "Google" are trademarks of their respective owners, used here only to describe the data sources.

**Is scraping social media legal?**  
That depends on your jurisdiction and your use. You are responsible for complying with each platform's Terms of Service and applicable data-protection law. Use the data for legitimate research, market intelligence or your own location planning, and do not overload the platforms' infrastructure.

**How many results can I get?**  
Set max_spots up to 200. The Actor returns what the sources provide for the category and location.

**Can I get phone numbers and websites?**  
Yes, when available. OpenStreetMap provides addresses and coordinates; Google Maps adds ratings, reviews, phone, website and opening hours when enabled.

**Can I call it from Python, JavaScript or an automation tool?**  
Yes. Every Apify Actor has a REST API and official Python and JavaScript clients. You can also connect it to Make, n8n, Zapier or the Apify MCP server for AI agents. Results land in the dataset and key-value store either way.

**Does it book tables or tickets?**  
No. It only reads public search results and directory data. Reservations, payment and bookings are out of scope.

**Why is it slower than a pure-HTTP scraper?**  
It drives a real browser for Instagram, Facebook and optional Google Maps, which renders the same page a person sees. That is more robust to JavaScript-only content but slower than calling an internal API directly.

## Limitations

- Browser-based — slower and heavier than pure-HTTP scrapers.
- Instagram and Facebook UI changes can break selectors; retries and diagnostics are built in, but a major redesign may require an update.
- Places are snapshots — popularity and mentions change over time.
- Multi-source consensus improves accuracy, but no social scrape is 100% complete.
- Not every place has a phone, website or rating — those fields are empty when unavailable.
- Result depth is limited to what each source exposes for the category and location.

## Support

Found a bug or need an extra field? Open an issue on the Actor's Issues tab in Apify Console and include:

- your input JSON (remove secrets),
- the run ID,
- what you expected versus what you got.

## Disclaimer

This Actor accesses publicly available place and social-media data for legitimate research, market-intelligence and business-analysis purposes. It is not affiliated with, endorsed by or sponsored by Meta, Google LLC or OpenStreetMap. Use it in compliance with each platform's Terms of Service and all applicable laws, including data-protection regulations. The publisher is not responsible for misuse. No warranty is provided; verify place details before making decisions.

## Keywords

Trending places scraper, restaurant scraper, cafe scraper, place finder, trending spots, location data scraper, Instagram hashtag scraper, Facebook places scraper, Google Trends scraper, OpenStreetMap scraper, venue data API, restaurant data API, cafe data API, park scraper, tourist attraction scraper, event venue scraper, garba events scraper, place trend score, place ranking, place monitoring, Google Maps scraper alternative, business directory scraper, local business data, travel data, Apify places scraper, places dataset, trending restaurants finder, trending cafes finder, place lead generation.
