# Changelog

## 1.1.0

- Added OpenStreetMap Nominatim as a reliable verified-place source and enabled it by default.
- Added automatic fallback to OpenStreetMap when no verified source returns results.
- Google Maps: added Apify proxy support, consent-cookie handling, UI-change-tolerant selectors and clearer block diagnostics.
- Dataset records now include address, rating, review count, Google Maps URL, phone, website, opening hours and coordinates.
- Fixed per-source timeouts so a slow scraper can no longer block the whole run.
- Fixed a crash when running without local disk writes on Apify.
- Fixed Rich markup being printed as literal text in scraper logs.
- The scraping pipeline now runs in a worker thread, so the Apify event loop stays responsive.
- Moved the Apify proxy configuration into the input schema and removed the hard-coded LLM API key.
- Added Apify Store README, dataset schema, changelog and `.actorignore`.

## 1.0.0

- Initial release: Instagram, Facebook, Google Trends, Google Maps and OpenStreetMap sources with NLP ranking.
