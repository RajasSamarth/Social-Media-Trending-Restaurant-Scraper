# Apify Actor: Social Media Places Scraper

Deploy this scraper as an Apify Actor to run it on Apify's cloud platform.

## Prerequisites

- [Apify account](https://console.apify.com/)
- [Apify CLI](https://docs.apify.com/cli/install) (optional, for local testing)

## Files Added

| File | Purpose |
|------|---------|
| `.actor/actor.json` | Actor metadata, input UI, proxy settings |
| `.actor/input_schema.json` | Input form schema for Apify Console |
| `apify_main.py` | Entry point using Apify SDK |
| `requirements.txt` | Added `apify-sdk` dependency |

## Local Testing

```powershell
# Install dependencies
pip install -r requirements.txt
python -m playwright install chromium

# Install Apify CLI (if not installed)
npm install -g apify-cli

# Run locally
apify run
```

## Deploy to Apify

1. Log in to Apify CLI:
   ```powershell
   apify login
   ```

2. Push the Actor:
   ```powershell
   apify push
   ```

3. Run from Apify Console:
   - Go to https://console.apify.com/
   - Find your Actor under "Actors"
   - Click "Run" and set input parameters

## Input Parameters

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| category | string | "restaurants" | Spot category to search |
| location | string | "Nagpur" | Target location |
| sources | array | ["instagram","facebook","google"] | Data sources |
| pipeline | string | "social" | Pipeline mode |
| max_spots | integer | 50 | Max results |

## Output

Results are stored in the Apify Dataset and downloadable as JSON, CSV, XML, or Excel.

## Notes

- Instagram and Facebook scraping use headless Chromium (Playwright)
- Apify Proxy is enabled by default to avoid IP blocks
- Memory limit: 2048 MB
- The existing `search_engine.py` pipeline is called unchanged