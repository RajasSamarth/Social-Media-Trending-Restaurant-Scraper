# Trending Places & Spots Scraper

Find out **which restaurants, cafes, attractions and event venues are actually trending** in any city — not just what a static directory lists. This Actor reads public social posts, search trends and verified map data, then returns a ranked list of real places with trend scores, addresses, ratings and coordinates.

Give it a category (`restaurants`, `cafes`, `parks`, `garba events`, `gyms`, …) and a location (`Nagpur`, `Mumbai`, `Goa`, `Dubai`, …) and it returns structured data you can export to JSON, CSV, Excel or use through the Apify API.

## What can this Actor do?

- **Discover places people are talking about** from Instagram hashtags, Facebook posts and Reddit discussions.
- **Ground every result in a real venue** using OpenStreetMap Nominatim, Google Maps ratings (optional) and Google Trends search signals.
- **Deduplicate and rank** mentions with NLP into a 0–100 trend score, so the same cafe named 20 times ranks above a one-off mention.
- **Return contact and location details** — address, rating, review count, Google Maps link, phone, website, opening hours and latitude/longitude where available.
- **Work for almost any category** — food, nightlife, tourism, events, fitness, salons, shopping and more.
- **Run at scale on Apify** — schedule it, call it from the API, chain it with other Actors, or connect it to Google Sheets, Zapier, Make or your own app.

## What data can you extract?

| Field | Description |
|---|---|
| `rank` | Position in the result list |
| `spot` | Verified place name |
| `category`, `location` | Search context |
| `trend_score` | 0–100 ranking score |
| `mention_count` | How often the place appeared across sources |
| `sources` | Which sources mentioned it (Instagram, Facebook, Google Trends, OpenStreetMap, …) |
| `verified` | Whether a verified place source confirmed the venue |
| `address` | Street address when available |
| `rating`, `review_count` | Google Maps rating and review count when enabled |
| `maps_url` | Google Maps link when available |
| `phone`, `website`, `opening_hours` | Contact details when available |
| `latitude`, `longitude` | Coordinates when available |
| `sample_context` | Snippet of the post or listing that mentioned the place |

## How to use it

1. Open the Actor and click **Start**.
2. Enter a **category** (for example `restaurants`) and a **location** (for example `Nagpur`).
3. Keep the default **sources** (`Instagram`, `Facebook`, `Google Trends`, `OpenStreetMap`) or add `Reddit`.
4. Set **Maximum places** (default 50) and run.
5. Download the dataset as JSON, CSV or Excel, or open the **Output** tab for a table view.

A typical run takes **2–5 minutes**, depending on the number of sources and how responsive the social platforms are. You can save the input as a **task** and schedule it daily or weekly to track changes over time.

## Input example

```json
{
  "category": "restaurants",
  "location": "Nagpur",
  "sources": ["instagram", "facebook", "google", "venues"],
  "pipeline": "social",
  "max_spots": 50
}
```

### Input fields

| Field | Required | Description |
|---|---|---|
| `category` | Yes | Type of place to find |
| `location` | Yes | City, region or country |
| `sources` | No | Instagram, Facebook, Google Trends, OpenStreetMap, Reddit, Google Maps, Overpass |
| `pipeline` | No | `social` (recommended), `optimized` or `google_maps` |
| `max_spots` | No | 1–200 places in the dataset |
| `proxyConfiguration` | No | Apify Proxy settings for the social scrapers |
| `instagram_cookies` | No | Optional Instagram session for authenticated Reels |

## Output example

```json
{
  "search_category": "restaurants",
  "search_location": "Nagpur",
  "rank": 1,
  "spot": "Tandoori Villa",
  "category": "restaurants",
  "location": "Nagpur",
  "trend_score": 86,
  "mention_count": 4,
  "sources": ["verified_poi", "instagram", "google_trends"],
  "verified": true,
  "address": "Tandoori Villa, West High Court Road, Dharampeth, Nagpur",
  "rating": null,
  "review_count": null,
  "latitude": 21.1381,
  "longitude": 79.0558,
  "sample_context": "Verified venue: Tandoori Villa (Restaurant) located in Nagpur",
  "extracted_at": "2026-10-27T10:15:42+00:00"
}
```

Each place is pushed as **one flat dataset item**, so exports and spreadsheet integrations stay clean.

## How the trend score works

The Actor combines:

- **Source reliability** — verified map data counts more than a single social post.
- **Cross-source consensus** — a place mentioned on Instagram *and* confirmed by OpenStreetMap ranks highest.
- **Search interest** — mentions in Google Trends and autocomplete.
- **Ratings and reviews** — optional Google Maps data adds a popularity signal.
- **Mention frequency** — repeated social mentions raise the score.
- **Single-source penalty** — unverified one-off social mentions are pushed down, which filters out noise.

Scores are relative to the current search. They are useful for sorting and comparison, not as an absolute metric across different runs.

## Tips for the best results

- Use a **city-level location** rather than a whole country — local hashtags and directories are much more informative.
- Start with the default sources. Add **Reddit** for extra community opinions, or **Google Maps** if you have residential proxies.
- Enable **Apify Proxy** for Instagram and Facebook runs. Residential proxies give the best success rate.
- If a niche category returns few places, try a nearby synonym (`cafes` → `coffee shops`) or the broader category (`food`).
- Set **Maximum places** to a small number while testing, then increase it for production runs.

## Pricing

This Actor is charged by **Apify compute units (CU)**, not per result. A typical 2–5 minute run on the default 2 GB memory uses a small fraction of a CU. The exact cost depends on the sources you enable and the run duration:

- Keep the default sources for the cheapest runs.
- Google Maps and Reddit add runtime.
- Reuse one task and schedule it instead of running manually many times per day.

See the **Pricing** tab on this page for the current platform rates and your plan's included compute units. New Apify accounts receive free usage credits, so you can test the Actor before paying.

## Integrations and API

Every run can be started through the **Apify API** and the results fetched as JSON. Use the Apify **scheduler** for recurring trend reports, **webhooks** to notify your app when a run finishes, or native integrations such as **Google Sheets**, **Slack**, **Zapier** and **Make**.

This makes the Actor useful for:

- Local marketing and SEO agencies building city guides.
- Restaurant and hospitality teams tracking competitors.
- Travel and tourism content sites.
- Lead generation for sales teams targeting local businesses.
- Data teams monitoring neighbourhood popularity over time.

## Limitations and troubleshooting

- **Instagram and Facebook change their markup and rate-limit aggressively.** If a run returns fewer social results than usual, retry later or enable a residential proxy.
- **Some sources are optional by design.** Google Maps is browser-based and frequently blocked on datacenter IPs; the Actor automatically falls back to OpenStreetMap so you still get verified places.
- **Instagram/Facebook login is not required** for public hashtag and directory data. Cookies are only needed for authenticated Reel downloads.
- **Results are based on public content** at the time of the run. A place with no recent public mentions may be absent even if it is popular offline.
- **Very small villages or highly specific categories** may return few results. Try the nearest larger city or a broader category.
- If you get **0 places**, check the run log: it shows how many records each source returned and whether a source was blocked or timed out.

## FAQ

### Is this a Google Maps scraper?

Not only. Google Maps is one optional source. The Actor is designed to combine social signals with verified place data. OpenStreetMap is the default verified source because it is fast and reliable.

### Can I search any country?

Yes. Location is free text. Local hashtags, directories and search trends adapt to the location name. Results are strongest for cities with active social media communities.

### Does it return contact details?

When available, yes: address, phone, website, opening hours, rating, reviews, coordinates and a Google Maps link. Coverage depends on the sources enabled and the place itself.

### Can I run it on a schedule?

Yes. Save the input as a task and attach an Apify schedule. Daily or weekly runs are a good way to track trending places over time.

### Is scraping Instagram and Facebook allowed?

This Actor only reads publicly available content and does not bypass logins. You are responsible for using the data in line with the platforms' terms and your local laws.

## Support

Found a bug or need a change? Open an issue on the [GitHub repository](https://github.com/RajasSamarth/Social-Media-Trending-Restaurant-Scraper/issues). Include the Actor run ID and input so the problem can be reproduced.

## Changelog

See [CHANGELOG.md](./CHANGELOG.md) for release notes.
