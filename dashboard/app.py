"""
dashboard/app.py

FastAPI interactive dashboard for dynamic trending places & spots scraping.
Allows the user to input any Category (e.g. Restaurants, Cafes, Tourist Spots)
and any Location (e.g. India, World, Mumbai, Goa, Paris) and fetch trending spots.
"""

from datetime import datetime
from pathlib import Path
from typing import List, Optional
import json
import sys

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from storage import DataStorage
from search_engine import run_spot_search

config_path = Path(__file__).parent.parent / "config.json"
with open(config_path, encoding="utf-8") as f:
    config = json.load(f)

storage = DataStorage(config)

app = FastAPI(
    title="🌍 Trending Spots & Places Scraper",
    description="Dynamic Social Media & Search Trends Scraper for any Category & Location",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SearchRequest(BaseModel):
    category: str = "restaurants"
    location: str = "India"
    sources: List[str] = ["instagram", "facebook", "google_maps", "google", "reddit"]
    pipeline: str = "social"
    use_llm: bool = False


# ──────────────────────────────────────────────
# API ENDPOINTS
# ──────────────────────────────────────────────

@app.post("/api/search", summary="Run a dynamic scrape for category and location")
def api_search(req: SearchRequest):
    """Trigger a live scrape on demand for the user's category and location."""
    try:
        sources = req.sources if req.sources else ["instagram", "facebook", "google"]
        result = run_spot_search(
            category=req.category,
            location=req.location,
            sources=sources,
            pipeline=req.pipeline,
            use_llm=req.use_llm,
        )
        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/search", summary="GET shortcut for search")
def api_search_get(
    category: str = Query("restaurants", description="Category or spot type"),
    location: str = Query("India", description="Location name, country, or city"),
    sources: Optional[str] = Query("instagram,facebook,google_maps,google,reddit", description="Comma separated sources"),
    pipeline: str = Query("social", description="Pipeline mode: social, optimized, or google_maps"),
    use_llm: bool = Query(False, description="Enable LLM-based name extraction for messy OCR/Whisper text"),
):
    """GET endpoint to search on demand."""
    src_list = [s.strip() for s in sources.split(",") if s.strip()]
    return run_spot_search(category=category, location=location, sources=src_list, pipeline=pipeline, use_llm=use_llm)


@app.get("/api/places/latest", summary="Get the latest search results")
def get_latest_places():
    """Return the most recently scraped search results."""
    data = storage.load_latest_search()
    return {
        "status": "ok",
        "category": data.get("category", ""),
        "location": data.get("location", ""),
        "total": len(data.get("spots", [])),
        "scraped_at": data.get("scraped_at", ""),
        "spots": data.get("spots", []),
    }


@app.get("/api/searches", summary="List all previous search runs")
def list_searches():
    """Return history of previous search runs."""
    return {"searches": storage.list_searches()}


@app.get("/api/searches/{filename}", summary="Load a specific previous search run")
def get_search_file(filename: str):
    """Return data from a specific previous spots JSON file."""
    file_path = storage.data_dir / filename
    if not file_path.exists() or not filename.startswith("spots_") or not filename.endswith(".json"):
        raise HTTPException(status_code=404, detail="Search run file not found")
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


@app.get("/api/places/all", summary="Get cumulative spots from CSV")
def get_all_places(limit: int = Query(100, ge=1, le=1000)):
    """Return all rows from the cumulative CSV file."""
    rows = storage.load_all_csv()
    return {"status": "ok", "total": len(rows), "records": rows[:limit]}


@app.get("/api/download/csv", summary="Download CSV for a single search session")
def download_session_csv(filename: Optional[str] = Query(None, description="Session CSV filename")):
    """Download a single session's CSV file without mixing prior search runs."""
    if not filename or filename == "latest":
        file_path = storage.data_dir / "latest_spots.csv"
    else:
        clean_name = Path(filename).name
        if clean_name.endswith(".json"):
            clean_name = clean_name.replace(".json", ".csv")
        file_path = storage.data_dir / clean_name

    if not file_path.exists():
        latest = storage.load_latest_search()
        spots = latest.get("spots", [])
        if not spots:
            raise HTTPException(status_code=404, detail="No session data found to export")
        file_path = storage.save_session_csv(spots, latest.get("category", ""), latest.get("location", ""))

    return FileResponse(
        path=str(file_path),
        filename=file_path.name,
        media_type="text/csv",
    )


@app.get("/api/stats", summary="Dashboard summary statistics")
def get_stats():
    latest = storage.load_latest_search()
    searches = storage.list_searches()
    all_rows = storage.load_all_csv()
    return {
        "total_searches": len(searches),
        "total_csv_records": len(all_rows),
        "latest_category": latest.get("category", "None"),
        "latest_location": latest.get("location", "None"),
        "latest_spots_count": len(latest.get("spots", [])),
        "last_scraped": latest.get("scraped_at", ""),
    }


# ──────────────────────────────────────────────
# INTERACTIVE HTML DASHBOARD
# ──────────────────────────────────────────────

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>🌍 Trending Spots & Places Finder</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: 'Segoe UI', system-ui, -apple-system, sans-serif; background: #0b1120; color: #e2e8f0; min-height: 100vh; }
        
        header { 
            background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
            border-bottom: 1px solid #334155;
            padding: 20px 32px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            box-shadow: 0 4px 20px rgba(0,0,0,0.4);
        }
        header h1 { font-size: 1.6rem; font-weight: 700; color: #f8fafc; display: flex; align-items: center; gap: 10px; }
        header p { color: #94a3b8; font-size: 0.85rem; margin-top: 4px; }
        .header-meta { display: flex; align-items: center; gap: 12px; }
        .badge { background: #0ea5e9; color: white; padding: 4px 12px; border-radius: 20px; font-size: 0.75rem; font-weight: 600; }

        .container { max-width: 1240px; margin: 0 auto; padding: 28px 20px; }

        /* Search Card */
        .search-card {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 16px;
            padding: 26px;
            margin-bottom: 28px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.3);
        }
        .search-title { font-size: 1.15rem; font-weight: 700; color: #38bdf8; margin-bottom: 18px; display: flex; align-items: center; gap: 8px; }
        
        .search-grid {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
            margin-bottom: 18px;
        }
        @media(max-width: 768px) {
            .search-grid { grid-template-columns: 1fr; }
        }

        .input-group label { display: block; font-size: 0.82rem; font-weight: 600; color: #94a3b8; margin-bottom: 8px; text-transform: uppercase; letter-spacing: 0.05em; }
        .input-group input {
            width: 100%;
            background: #0f172a;
            border: 1px solid #475569;
            color: #f8fafc;
            padding: 12px 16px;
            border-radius: 10px;
            font-size: 0.95rem;
            outline: none;
            transition: all 0.2s;
        }
        .input-group input:focus { border-color: #38bdf8; box-shadow: 0 0 0 3px rgba(56,189,248,0.2); }

        /* Quick Pills */
        .pills { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
        .pill {
            background: #0f172a;
            border: 1px solid #334155;
            color: #94a3b8;
            padding: 4px 10px;
            border-radius: 14px;
            font-size: 0.78rem;
            cursor: pointer;
            transition: all 0.15s;
            user-select: none;
        }
        .pill:hover { background: #38bdf8; color: #0f172a; font-weight: 600; border-color: #38bdf8; }
        
        .sources-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 16px;
            padding-top: 14px;
            border-top: 1px solid #334155;
        }
        .source-checks { display: flex; gap: 16px; align-items: center; }
        .source-checks label { display: flex; align-items: center; gap: 6px; font-size: 0.88rem; color: #cbd5e1; cursor: pointer; }
        .source-checks input { accent-color: #0ea5e9; cursor: pointer; }

        .btn-search {
            background: linear-gradient(135deg, #0284c7, #0ea5e9);
            color: white;
            border: none;
            padding: 12px 28px;
            border-radius: 10px;
            font-size: 1rem;
            font-weight: 700;
            cursor: pointer;
            display: flex;
            align-items: center;
            gap: 8px;
            transition: all 0.2s;
            box-shadow: 0 4px 14px rgba(14,165,233,0.35);
        }
        .btn-search:hover { transform: translateY(-1px); box-shadow: 0 6px 20px rgba(14,165,233,0.5); }
        .btn-search:disabled { opacity: 0.5; cursor: not-allowed; transform: none; }

        /* Progress Card */
        .progress-card {
            display: none;
            background: #1e293b;
            border: 1px solid #0284c7;
            border-radius: 12px;
            padding: 20px;
            margin-bottom: 28px;
            text-align: center;
        }
        .progress-bar-container {
            width: 100%;
            height: 6px;
            background: #0f172a;
            border-radius: 3px;
            overflow: hidden;
            margin: 12px 0;
        }
        .progress-bar {
            height: 100%;
            width: 0%;
            background: linear-gradient(90deg, #38bdf8, #818cf8);
            animation: indeterminate 2s infinite ease-in-out;
        }
        @keyframes indeterminate {
            0% { transform: translateX(-100%); width: 40%; }
            50% { width: 60%; }
            100% { transform: translateX(250%); width: 30%; }
        }

        /* Results Card */
        .results-card {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 16px;
            padding: 26px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.2);
        }
        .results-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 16px;
            margin-bottom: 20px;
        }
        .results-header h2 { font-size: 1.25rem; font-weight: 700; color: #f8fafc; }
        .results-actions { display: flex; gap: 10px; align-items: center; }

        .filter-input {
            background: #0f172a;
            border: 1px solid #475569;
            color: #f8fafc;
            padding: 8px 14px;
            border-radius: 8px;
            font-size: 0.88rem;
            outline: none;
            width: 200px;
        }
        .filter-input:focus { border-color: #38bdf8; }

        .btn-export {
            background: #334155;
            color: #e2e8f0;
            border: 1px solid #475569;
            padding: 8px 14px;
            border-radius: 8px;
            font-size: 0.85rem;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.2s;
        }
        .btn-export:hover { background: #475569; color: white; }

        /* Tabs */
        .tabs { display: flex; gap: 4px; margin-bottom: 20px; border-bottom: 1px solid #334155; }
        .tab {
            padding: 10px 20px;
            cursor: pointer;
            font-size: 0.9rem;
            color: #94a3b8;
            border-radius: 8px 8px 0 0;
            font-weight: 600;
            transition: all 0.2s;
        }
        .tab.active { color: #38bdf8; border-bottom: 2px solid #38bdf8; background: #0f172a; }
        .tab:hover:not(.active) { color: #f8fafc; }

        /* Table */
        table { width: 100%; border-collapse: collapse; }
        th { text-align: left; padding: 12px 14px; font-size: 0.75rem; text-transform: uppercase; letter-spacing: 0.05em; color: #64748b; border-bottom: 1px solid #334155; }
        td { padding: 14px; border-bottom: 1px solid #243247; font-size: 0.92rem; vertical-align: middle; }
        tr:hover td { background: #162032; }

        .rank-num { font-weight: 700; color: #64748b; font-size: 0.9rem; }
        .spot-name { font-weight: 700; color: #f8fafc; font-size: 1rem; }
        .spot-context { font-size: 0.78rem; color: #94a3b8; margin-top: 3px; max-width: 380px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

        .score-badge {
            background: #064e3b;
            color: #34d399;
            font-weight: 700;
            padding: 4px 10px;
            border-radius: 6px;
            font-size: 0.82rem;
            display: inline-block;
        }
        .score-high { background: #064e3b; color: #34d399; }
        .score-med { background: #1e3a8a; color: #60a5fa; }

        .mentions-cell { display: flex; align-items: center; gap: 8px; }
        .bar-fill { height: 6px; background: linear-gradient(90deg, #0ea5e9, #38bdf8); border-radius: 3px; min-width: 4px; }
        .mentions-count { color: #38bdf8; font-weight: 700; font-size: 0.85rem; min-width: 25px; }

        .source-tag { font-size: 0.7rem; padding: 2px 8px; border-radius: 4px; font-weight: 600; text-transform: capitalize; margin-right: 4px; display: inline-block; }
        .source-google { background: #064e3b; color: #34d399; }
        .source-instagram { background: #4c1d95; color: #c084fc; }
        .source-facebook { background: #1e3a8a; color: #93c5fd; }
        .source-reddit { background: #450505; color: #fca5a5; }
        .source-venues, .source-verified_poi, .source-poi { background: #0f766e; color: #2dd4bf; }
        .source-event_venues { background: #78350f; color: #fbbf24; }
        .source-wikipedia_sights { background: #581c87; color: #d8b4fe; }

        /* History items */
        .history-card {
            background: #0f172a;
            border: 1px solid #334155;
            border-radius: 10px;
            padding: 16px 20px;
            margin-bottom: 10px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .history-card:hover { border-color: #38bdf8; }
        .history-title { font-weight: 700; color: #f8fafc; font-size: 0.98rem; }
        .history-meta { font-size: 0.8rem; color: #64748b; margin-top: 4px; }

        .empty-state { text-align: center; padding: 60px 20px; color: #64748b; }
        .empty-state .icon { font-size: 3rem; margin-bottom: 12px; }
    </style>
</head>
<body>
    <header>
        <div>
            <h1>🌍 Trending Spots & Places Finder</h1>
            <p>Discover real-time trending spots from Instagram, Facebook & Google Trends by Category & Location</p>
        </div>
        <div class="header-meta">
            <span class="badge" id="statusBadge">Ready</span>
        </div>
    </header>

    <div class="container">
        <!-- Search Card -->
        <div class="search-card">
            <div class="search-title">🔍 Find Trending Spots & Places</div>
            
            <div class="search-grid">
                <!-- Category Input -->
                <div class="input-group">
                    <label>Spot Category / Type</label>
                    <input type="text" id="categoryInput" value="restaurants" placeholder="e.g. restaurants, cafes, tourist spots, waterfalls...">
                    <div class="pills">
                        <span class="pill" onclick="setCategory('restaurants')">🍽️ Restaurants</span>
                        <span class="pill" onclick="setCategory('cafes')">☕ Cafes</span>
                        <span class="pill" onclick="setCategory('parks & gardens')">🌳 Parks & Gardens</span>
                        <span class="pill" onclick="setCategory('garba events')">🎉 Garba & Events</span>
                        <span class="pill" onclick="setCategory('tourist spots')">🏖️ Tourist Spots</span>
                        <span class="pill" onclick="setCategory('hotels & resorts')">🏨 Hotels</span>
                        <span class="pill" onclick="setCategory('street food')">🌮 Street Food</span>
                    </div>
                </div>

                <!-- Location Input -->
                <div class="input-group">
                    <label>Target Location / Region</label>
                    <input type="text" id="locationInput" value="India" placeholder="e.g. Nagpur, Mumbai, Goa, Delhi, India, World...">
                    <div class="pills">
                        <span class="pill" onclick="setLocation('Nagpur')">📍 Nagpur</span>
                        <span class="pill" onclick="setLocation('Mumbai')">🏙️ Mumbai</span>
                        <span class="pill" onclick="setLocation('Goa')">🌴 Goa</span>
                        <span class="pill" onclick="setLocation('Delhi')">🏛️ Delhi</span>
                        <span class="pill" onclick="setLocation('India')">🇮🇳 India</span>
                        <span class="pill" onclick="setLocation('World')">🌐 World / Global</span>
                    </div>
                </div>
            </div>

            <div class="sources-row">
                <div class="source-checks">
                    <label title="Instagram hashtag posts & reels captions (trending)"><input type="checkbox" id="srcInstagram" checked> 📸 Instagram <span style="color:#34d399;font-size:0.75rem;font-weight:700;">(Top priority ~30s)</span></label>
                    <label title="Facebook public posts, check-ins & recommendations"><input type="checkbox" id="srcFacebook" checked> 📘 Facebook <span style="color:#34d399;font-size:0.75rem;font-weight:700;">(Top priority ~20s)</span></label>
                    <label title="Reddit community threads & restaurant recommendations (city subs + food subs)"><input type="checkbox" id="srcReddit" checked> 🤖 Reddit <span style="color:#ff4500;font-size:0.75rem;font-weight:700;">(Community reviews ~15s)</span></label>
                    <label title="Google Maps places (live, verified)" ><input type="checkbox" id="srcGoogleMaps" checked> 🗺️ Google Maps <span style="color:#34d399;font-size:0.75rem;font-weight:700;">(Live ~60s)</span></label>
                    <label title="Live Google Autocomplete & Trends"><input type="checkbox" id="srcGoogle" checked> 📈 Google Trends <span style="color:#34d399;font-size:0.75rem;font-weight:700;">(Context ~5s)</span></label>
                    <label title="OpenStreetMap Nominatim & Wikipedia verified places (static)"><input type="checkbox" id="srcVenues" checked> 🏛️ Verified POIs & Venues <span style="color:#94a3b8;font-size:0.75rem;">(Static ~2s)</span></label>
                    <label title="Use LLM to extract venue names from messy OCR/Whisper text (requires Groq/Ollama API key)"><input type="checkbox" id="useLlm"> 🤖 LLM Name Extraction <span style="color:#8b5cf6;font-size:0.75rem;font-weight:700;">(AI-enhanced ~+10s)</span></label>
                </div>
                <button class="btn-search" id="btnSearch" onclick="triggerSearch()">
                    <span>🚀 Find Trending Spots</span>
                </button>
            </div>
        </div>

        <!-- Live Progress Feedback -->
        <div class="progress-card" id="progressCard">
            <div style="font-weight:700; color:#38bdf8; font-size:1.05rem;" id="progressText">
                🔍 Scraping trending spots... Please wait...
            </div>
            <div class="progress-bar-container">
                <div class="progress-bar"></div>
            </div>
            <div style="font-size:0.82rem; color:#94a3b8;" id="progressSub">
                Querying Google Trends, live autocomplete, and social media explore feeds...
            </div>
        </div>

        <!-- Results Card -->
        <div class="results-card">
            <div class="tabs">
                <div class="tab active" onclick="switchTab('current', this)">📍 Search Results</div>
                <div class="tab" onclick="switchTab('history', this)">📁 Previous Searches</div>
                <div class="tab" onclick="switchTab('all', this)">📊 Cumulative CSV</div>
            </div>

            <!-- Tab 1: Current Results -->
            <div id="tabCurrent">
                <div class="results-header">
                    <h2 id="resultsHeading">Trending Spots</h2>
                    <div class="results-actions">
                        <input type="text" class="filter-input" id="filterInput" placeholder="🔍 Filter results..." oninput="filterCurrentTable()">
                        <button class="btn-export" onclick="exportCurrentJSON()">⬇ JSON</button>
                        <button class="btn-export" onclick="exportSessionCSV()">⬇ Download CSV (This Session)</button>
                    </div>
                </div>

                <div id="spotsTableContainer">
                    <div class="empty-state">
                        <div class="icon">🗺️</div>
                        <p>No search results loaded yet.<br>Choose a category and location above and click <strong>🚀 Find Trending Spots</strong>!</p>
                    </div>
                </div>
            </div>

            <!-- Tab 2: History -->
            <div id="tabHistory" style="display:none">
                <div id="historyList">Loading history...</div>
            </div>

            <!-- Tab 3: Cumulative CSV -->
            <div id="tabAll" style="display:none">
                <div id="allCsvTable">Loading cumulative records...</div>
            </div>
        </div>
    </div>

    <script>
        let currentSpots = [];
        let allSearches = [];

        function setCategory(cat) {
            document.getElementById('categoryInput').value = cat;
        }

        function setLocation(loc) {
            document.getElementById('locationInput').value = loc;
        }

        async function triggerSearch() {
            const category = document.getElementById('categoryInput').value.trim();
            const location = document.getElementById('locationInput').value.trim();

            if (!category) {
                alert("Please enter a category (e.g. restaurants, cafes, tourist spots)");
                return;
            }

            const sources = [];
            if (document.getElementById('srcInstagram') && document.getElementById('srcInstagram').checked) sources.push('instagram');
            if (document.getElementById('srcFacebook') && document.getElementById('srcFacebook').checked) sources.push('facebook');
            if (document.getElementById('srcReddit') && document.getElementById('srcReddit').checked) sources.push('reddit');
            if (document.getElementById('srcGoogleMaps') && document.getElementById('srcGoogleMaps').checked) sources.push('google_maps');
            if (document.getElementById('srcGoogle').checked) sources.push('google');
            if (document.getElementById('srcVenues') && document.getElementById('srcVenues').checked) sources.push('venues');

            const useLlm = document.getElementById('useLlm') && document.getElementById('useLlm').checked;

            if (!sources.length) {
                alert("Please select at least one source (Verified POIs, Google, Instagram, or Facebook)");
                return;
            }

            // Show progress
            const btn = document.getElementById('btnSearch');
            btn.disabled = true;
            btn.innerHTML = '<span>⏳ Searching...</span>';
            const progress = document.getElementById('progressCard');
            progress.style.display = 'block';

            const isDeep = sources.includes('instagram') || sources.includes('facebook');
            document.getElementById('progressText').textContent = `🔍 Scraping trending spots for '${category}' in '${location || 'Global'}'...`;
            document.getElementById('progressSub').textContent = isDeep 
                ? `Deep scraping social media (Instagram/Facebook) + Google Trends & POIs${useLlm ? ' + LLM name extraction' : ''}... This may take ~30-60 seconds.`
                : `Querying Verified POI venue database & live Google Trends... Finishing in ~2-3 seconds.`;
            document.getElementById('statusBadge').textContent = 'Scraping...';
            document.getElementById('statusBadge').style.background = '#eab308';

            try {
                const response = await fetch('/api/search', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ category, location, sources, use_llm: useLlm }),
                });

                if (!response.ok) {
                    const err = await response.json().catch(() => ({}));
                    throw new Error(err.detail || `Server returned HTTP ${response.status}`);
                }

                const data = await response.json();
                currentSpots = data.spots || [];

                document.getElementById('resultsHeading').textContent = `🏆 Trending Spots for "${data.category}" in "${data.location}" (${currentSpots.length} spots)`;
                renderSpotsTable(currentSpots);
                document.getElementById('statusBadge').textContent = '✔ Complete';
                document.getElementById('statusBadge').style.background = '#10b981';

                // Switch to current tab
                switchTab('current', document.querySelectorAll('.tab')[0]);

            } catch (err) {
                alert("Error during scraping: " + err.message);
                document.getElementById('statusBadge').textContent = 'Error';
                document.getElementById('statusBadge').style.background = '#ef4444';
            } finally {
                btn.disabled = false;
                btn.innerHTML = '<span>🚀 Find Trending Spots</span>';
                progress.style.display = 'none';
            }
        }

        function renderSpotsTable(spots) {
            const container = document.getElementById('spotsTableContainer');
            if (!spots || !spots.length) {
                container.innerHTML = `
                    <div class="empty-state">
                        <div class="icon">🔍</div>
                        <p>No specific spots found matching this query.<br>Try a broader category or location (e.g. "restaurants" in "India").</p>
                    </div>`;
                return;
            }

            const maxMentions = Math.max(...spots.map(s => s.mention_count || 1));

            const rows = spots.map(s => {
                const sourcesBadges = (s.sources || []).map(src => {
                    let cls = 'source-venues';
                    if (src.includes('google')) cls = 'source-google';
                    else if (src.includes('instagram')) cls = 'source-instagram';
                    else if (src.includes('facebook')) cls = 'source-facebook';
                    else if (src.includes('reddit')) cls = 'source-reddit';
                    else if (src.includes('event')) cls = 'source-event_venues';
                    else if (src.includes('wiki')) cls = 'source-wikipedia_sights';
                    else if (src.includes('poi')) cls = 'source-verified_poi';
                    return `<span class="source-tag ${cls}">${src.replace('_', ' ')}</span>`;
                }).join('');

                const score = s.trend_score || 80;
                const scoreClass = score >= 85 ? 'score-high' : 'score-med';
                const barWidth = Math.max(8, Math.round(((s.mention_count || 1) / maxMentions) * 120));

                return `
                    <tr>
                        <td class="rank-num">#${s.rank}</td>
                        <td>
                            <div class="spot-name">📍 ${s.spot}</div>
                            ${s.sample_context ? `<div class="spot-context">${s.sample_context}</div>` : ''}
                        </td>
                        <td>
                            <span class="score-badge ${scoreClass}">${score} / 100</span>
                        </td>
                        <td>
                            <div class="mentions-cell">
                                <div class="bar-fill" style="width:${barWidth}px"></div>
                                <span class="mentions-count">${s.mention_count || 1}</span>
                            </div>
                        </td>
                        <td>${sourcesBadges || '<span class="source-tag">Social</span>'}</td>
                    </tr>
                `;
            }).join('');

            container.innerHTML = `
                <table>
                    <thead>
                        <tr>
                            <th style="width:50px">Rank</th>
                            <th>Spot / Place Name</th>
                            <th style="width:120px">Trend Score</th>
                            <th style="width:180px">Search Volume</th>
                            <th>Sources</th>
                        </tr>
                    </thead>
                    <tbody>${rows}</tbody>
                </table>
            `;
        }

        function filterCurrentTable() {
            const q = document.getElementById('filterInput').value.toLowerCase().trim();
            if (!q) {
                renderSpotsTable(currentSpots);
                return;
            }
            const filtered = currentSpots.filter(s => 
                s.spot.toLowerCase().includes(q) || 
                (s.sample_context && s.sample_context.toLowerCase().includes(q))
            );
            renderSpotsTable(filtered);
        }

        async function loadLatest() {
            try {
                const res = await fetch('/api/places/latest');
                const data = await res.json();
                if (data && data.spots && data.spots.length) {
                    currentSpots = data.spots;
                    document.getElementById('resultsHeading').textContent = `🏆 Latest: "${data.category || 'Trending'}" in "${data.location || 'Global'}" (${currentSpots.length} spots)`;
                    document.getElementById('categoryInput').value = data.category || 'restaurants';
                    document.getElementById('locationInput').value = data.location || 'India';
                    renderSpotsTable(currentSpots);
                }
            } catch (e) {}
        }

        function downloadSessionFile(fn) {
            if (!fn) return;
            const clean = fn.endsWith('.json') ? fn.replace('.json', '.csv') : fn;
            window.location.href = '/api/download/csv?filename=' + encodeURIComponent(clean);
        }

        async function loadHistory() {
            const container = document.getElementById('historyList');
            container.innerHTML = '<div style="color:#94a3b8">Loading history...</div>';
            try {
                const res = await fetch('/api/searches');
                const data = await res.json();
                const searches = data.searches || [];
                if (!searches.length) {
                    container.innerHTML = '<div class="empty-state"><div class="icon">📂</div><p>No previous search runs found.</p></div>';
                    return;
                }
                const html = searches.map(s => {
                    const csvFile = s.csv_filename || (s.filename ? s.filename.replace('.json', '.csv') : '');
                    return `
                    <div class="history-card">
                        <div>
                            <div class="history-title">🔍 ${s.category} in ${s.location}</div>
                            <div class="history-meta">${s.total_spots} spots found · ${s.scraped_at ? s.scraped_at.slice(0, 19).replace('T', ' ') : ''}</div>
                        </div>
                        <div style="display:flex; gap:8px;">
                            <button class="btn-export" onclick="loadSpecificSearch('${s.filename}')">View</button>
                            <button class="btn-export" onclick="downloadSessionFile('${csvFile}')">⬇ CSV</button>
                        </div>
                    </div>
                `;
                }).join('');
                container.innerHTML = html;
            } catch (e) {
                container.innerHTML = 'Failed to load history.';
            }
        }

        async function loadSpecificSearch(filename) {
            try {
                const res = await fetch(`/api/searches/${filename}`);
                const data = await res.json();
                currentSpots = data.spots || [];
                document.getElementById('resultsHeading').textContent = `🏆 Loaded: "${data.category}" in "${data.location}" (${currentSpots.length} spots)`;
                document.getElementById('categoryInput').value = data.category || '';
                document.getElementById('locationInput').value = data.location || '';
                renderSpotsTable(currentSpots);
                switchTab('current', document.querySelectorAll('.tab')[0]);
            } catch (e) {
                alert('Failed to load search file');
            }
        }

        async function loadCumulativeCSV() {
            const container = document.getElementById('allCsvTable');
            container.innerHTML = '<div style="color:#94a3b8">Loading cumulative records...</div>';
            try {
                const res = await fetch('/api/places/all?limit=50');
                const data = await res.json();
                const records = data.records || [];
                if (!records.length) {
                    container.innerHTML = '<div class="empty-state"><p>No records in cumulative CSV yet.</p></div>';
                    return;
                }
                const rows = records.map(r => `
                    <tr>
                        <td>${r.run_date || ''}</td>
                        <td style="color:#38bdf8;font-weight:600">${r.category || ''}</td>
                        <td>${r.location || ''}</td>
                        <td style="font-weight:700;color:#f8fafc">📍 ${r.spot || ''}</td>
                        <td>${r.mention_count || 1}</td>
                        <td>${r.sources || ''}</td>
                    </tr>
                `).join('');
                container.innerHTML = `
                    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:14px; background:#0f172a; padding:14px 18px; border-radius:10px; border:1px solid #334155;">
                        <div>
                            <div style="font-weight:700; color:#f8fafc;">📊 Cumulative Historical Archive</div>
                            <div style="font-size:0.8rem; color:#94a3b8;">Contains all past searches combined together</div>
                        </div>
                        <button class="btn-export" onclick="exportCumulativeCSV()">⬇ Download Combined History (places_all.csv)</button>
                    </div>
                    <table>
                        <thead>
                            <tr>
                                <th>Date</th>
                                <th>Category</th>
                                <th>Location</th>
                                <th>Spot Name</th>
                                <th>Volume</th>
                                <th>Sources</th>
                            </tr>
                        </thead>
                        <tbody>${rows}</tbody>
                    </table>
                `;
            } catch (e) {
                container.innerHTML = 'Failed to load CSV.';
            }
        }

        function switchTab(tab, el) {
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            el.classList.add('active');
            document.getElementById('tabCurrent').style.display = tab === 'current' ? 'block' : 'none';
            document.getElementById('tabHistory').style.display = tab === 'history' ? 'block' : 'none';
            document.getElementById('tabAll').style.display = tab === 'all' ? 'block' : 'none';

            if (tab === 'history') loadHistory();
            if (tab === 'all') loadCumulativeCSV();
        }

        function exportCurrentJSON() {
            if (!currentSpots || !currentSpots.length) {
                alert("No search results to export. Run a search first.");
                return;
            }
            const blob = new Blob([JSON.stringify(currentSpots, null, 2)], { type: 'application/json' });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = `trending_spots.json`;
            a.click();
        }

        function exportSessionCSV() {
            if (!currentSpots || !currentSpots.length) {
                alert("No session data to export. Please run a search first.");
                return;
            }
            window.location.href = '/api/download/csv';
        }

        function exportCumulativeCSV() {
            window.location.href = '/data/places_all.csv';
        }

        // Initialize on load
        window.addEventListener('DOMContentLoaded', loadLatest);
    </script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard():
    return HTMLResponse(content=DASHBOARD_HTML)


@app.get("/data/{filename}")
def serve_data_file(filename: str):
    file_path = storage.data_dir / filename
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(str(file_path))
