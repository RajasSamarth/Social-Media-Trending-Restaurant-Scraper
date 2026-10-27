# 🌍 Trending Places & Spots Scraper

Find the places people are actually talking about. This project combines **Instagram**, **Facebook**, **Google Trends**, **OpenStreetMap** and optional **Google Maps / Reddit** data, then uses NLP to extract, deduplicate and rank real venues for any category and location.

It runs both as a **command-line tool / FastAPI dashboard** and as an **Apify Actor** on the Apify Store.

---

## 🚀 Key capabilities

- **Any category, any location** — `restaurants`, `cafes`, `street food`, `parks`, `tourist spots`, `garba events`, `gyms`, and more.
- **Verified places, not directory spam** — OpenStreetMap Nominatim, Google Maps and event directories provide real venue names and addresses.
- **Social trend signals** — Instagram hashtags, Facebook public posts and Reddit discussions show what people are recommending right now.
- **Live search context** — Google Trends rising queries and autocomplete suggestions.
- **NLP ranking** — spaCy entity extraction, deduplication and a 0–100 trend score with source-reliability weighting.
- **Rich output** — address, rating, reviews, Google Maps URL, phone, website, opening hours and coordinates where available.
- **Two interfaces** — Apify Actor, plus a local CLI and FastAPI dashboard.

---

## 📦 Local setup

```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m spacy download en_core_web_sm
```

On Windows, use PowerShell or make sure your console uses UTF-8.

### Optional LLM name extraction

The Instagram scraper can send ambiguous captions to an OpenAI-compatible LLM. It is **disabled by default**. To enable it, set `llm.enabled` to `true` in `config.json` and provide the key through an environment variable:

```powershell
$env:LLM_API_KEY = "your-key"
```

Never commit API keys. `config.json` intentionally ships without one.

---

## 💻 CLI usage

```bash
# Restaurants in Nagpur
python main.py search --category "restaurants" --location "Nagpur"

# Parks and gardens
python main.py search --category "parks" --location "Nagpur"

# Cafes in Goa with selected sources
python main.py search --category "cafes" --location "Goa" --sources venues google instagram

# Launch the dashboard
python main.py serve

# List previous runs
python main.py list-runs
```

Dashboard: <http://localhost:8000>

### Available sources

| Source | What it provides | Default |
|---|---|---|
| `instagram` | Hashtag posts and place mentions | Yes |
| `facebook` | Public posts and local directories | Yes |
| `google` | Google Trends + autocomplete + web snippets | Yes |
| `venues` | OpenStreetMap Nominatim verified POIs | Yes |
| `reddit` | Arctic Shift archive + RSS fallback | No |
| `google_maps` | Browser-scraped ratings and contact details | No |
| `overpass` | OpenStreetMap Overpass POIs | No |

Google Maps is opt-in because it is browser-based and frequently blocked from datacenter IPs. If no verified source returns data, the pipeline automatically falls back to OpenStreetMap.

---

## ☁️ Apify Actor

The Apify definition lives in `.actor/`:

| File | Purpose |
|---|---|
| `.actor/actor.json` | Actor metadata, memory limits, dataset schema |
| `.actor/input_schema.json` | Input form and proxy configuration |
| `.actor/dataset_schema.json` | Dataset table view |
| `.actor/README.md` | Public Apify Store README |
| `.actor/CHANGELOG.md` | Release notes |
| `apify_main.py` | Actor entry point |
| `.actor/Dockerfile` | Container build |

### Deploy

```powershell
apify login
apify push
```

The GitHub Actions workflow (`.github/workflows/ci-cd.yml`) validates the schemas and deploys on pushes to `main` when `APIFY_TOKEN` is configured as a repository secret.

### What the Actor does

1. Reads input from the Apify key-value store and validates it.
2. Optionally configures an Apify Proxy URL for the browser scrapers.
3. Runs the scraping pipeline in a worker thread so the Actor event loop stays responsive.
4. Pushes **one flat dataset item per place**.
5. Stores the full run summary in the key-value store under `OUTPUT`.

The dataset is defined in `.actor/dataset_schema.json` and includes rank, place name, trend score, sources, verification status, address, rating, review count, contact details and coordinates.

### Store checklist

- [x] Valid `actor.json` and `input_schema.json`
- [x] Dataset schema with a readable table view
- [x] Store README with input/output examples, pricing notes and FAQ
- [x] `.actorignore` / `.dockerignore` keep runtime data out of the image
- [x] Proxy support and graceful degradation when social sources are blocked
- [ ] Publish from Apify Console and set categories, icon and monetization

---

## 📁 Output data structure

Local runs write to `data/`:

- `data/spots_<category>_<location>_<timestamp>.json` — ranked spots
- `data/spots_<category>_<location>_<timestamp>.csv` — the same run as CSV
- `data/raw_<category>_<location>_<timestamp>.json` — raw records from every source
- `data/places_all.csv` — cumulative history

On Apify, local disk writes are skipped: results go to the dataset and `OUTPUT` key-value store entry.

### Spot record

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
  "rating": null,
  "review_count": null,
  "maps_url": "",
  "phone": "",
  "website": "",
  "opening_hours": "",
  "venue_type": "Restaurant",
  "latitude": 21.1381,
  "longitude": 79.0558,
  "sample_context": "Verified venue: Tandoori Villa (Restaurant) located in Nagpur",
  "extracted_at": "2026-10-27T10:15:42+00:00"
}
```

---

## 🔧 Configuration

`config.json` controls hashtags, search queries, rate limits, Google Maps behaviour and the optional LLM. Runtime-generated files and `.env` are ignored by git.

- Instagram hashtags are generated from `{location}` + `{category}` templates.
- `google_maps.max_results` and `google_maps.timeout_sec` control the optional browser scrape.
- `nlp.top_n_places` caps the ranked output.
- `data/ref_restaurant_names.csv` is a curated reference list used by the ranker.

---

## 🧪 Tests

```bash
python test_reddit_unit.py
```

CI also validates the Apify schemas against the official Apify v1 schemas.

---

## 📄 License and responsible use

Scrape only public data and respect the terms of service of every platform you use. You are responsible for how the collected data is stored and used.
