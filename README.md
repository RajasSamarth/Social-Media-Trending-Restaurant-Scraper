# 🌍 Social Media & Real-World Trending Places Scraper

A multi-engine trending places and spots scraper that dynamically discovers verified physical establishments, attractions, gardens, and event venues across **OpenStreetMap Nominatim POI Engine**, **Wikipedia Attractions**, **Google Trends & Live Autocomplete**, **Instagram Explore**, and **Facebook Search**.

---

## 🚀 Key Capabilities

- **Dynamic Location & Category Discovery**: Supports any category (e.g. `restaurants`, `cafes`, `parks`, `garba events`, `tourist spots`) and any location (e.g. `Nagpur`, `Mumbai`, `Goa`, `Delhi`, `India`, `World`).
- **Verified Physical Establishments**: Guarantees actual place names (e.g. *Sandwich Cafe*, *Ambazari Garden*, *VCA Stadium*) instead of generic directory names (*Zomato*, *Tripadvisor*, *District*).
- **Multi-Source Pipeline**:
  - 🏛️ **POI & Venue Engine**: OpenStreetMap Nominatim, Event Venues & Directories (`allevents.in`), and Wikipedia prominent attractions.
  - 📈 **Google Trends & Live Autocomplete**: Real-time search trend queries and regional interest.
  - 📸 **Instagram Explore**: Live hashtag posts and place tags via Playwright headless Chromium.
  - 📘 **Facebook Community Search**: Public recommendations and check-in posts.
- **spaCy NLP Entity & Trend Ranking**: Extracts facility, organization, and location entities, filters noise/prepositions, and computes 0–100 trend scores.
- **FastAPI Dashboard**: Real-time browser UI for live searches, history inspection, and CSV/JSON downloads.

---

## 📦 Setup

### 1. Install dependencies
```bash
pip install -r requirements.txt
python -m playwright install chromium
python -m spacy download en_core_web_sm
```

### ☁️ Deploy to Apify (Optional)

Run this scraper as an Apify Actor on the Apify cloud platform:

```powershell
# Login to Apify
apify login

# Push and deploy
apify push
```

Apify-specific files are in `.actor/`:
- `actor.json` — Actor metadata & input UI
- `input_schema.json` — Input form schema
- `apify_main.py` — Apify SDK entry point

Results are stored in the Apify Dataset and downloadable as JSON, CSV, XML, or Excel.

See `.actor/README.md` for full deployment instructions.

---

## 💻 CLI Usage

### 1. Dynamic Spot Search by Category & Location
```bash
# Search restaurants in Nagpur
python main.py search --category "restaurants" --location "Nagpur"

# Search parks and gardens in Nagpur
python main.py search --category "parks" --location "Nagpur"

# Search garba grounds & event venues in Nagpur
python main.py search --category "garba events" --location "Nagpur"

# Search cafes in Goa across specific sources
python main.py search --category "cafes" --location "Goa" --sources venues google
```

### 2. Launch Interactive Web Dashboard
```bash
python main.py serve
```
Open **http://localhost:8000** in your browser.

### 3. List Previous Search Runs
```bash
python main.py list-runs
```

---

## 📁 Output Data Structure
- `data/spots_<category>_<location>_<timestamp>.json` — Clean, ranked spots with trend scores and source attribution.
- `data/raw_<category>_<location>_<timestamp>.json` — Complete raw records captured from all scrapers.
- `data/places_all.csv` — Cumulative historical spots database.
