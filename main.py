"""
main.py

CLI entry point for the Social Media Places & Spots Scraper.

Usage:
    python main.py search --category "restaurants" --location "India"
    python main.py search --category "cafes" --location "Goa" --sources google instagram
    python main.py scrape                                   # Scrape general global travel spots
    python main.py serve                                    # Launch FastAPI interactive dashboard
    python main.py list-runs                                # List previous search runs
"""

import sys
import argparse
import json
from pathlib import Path
from datetime import datetime

# Configure Windows UTF-8 console output
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich import box

from search_engine import run_spot_search
from storage import DataStorage

console = Console(legacy_windows=False)

CONFIG_PATH = Path(__file__).parent / "config.json"


def load_config() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as f:
        return json.load(f)


def cmd_search(args):
    """Execute dynamic search for category & location."""
    sources = args.sources
    result = run_spot_search(
        category=args.category,
        location=args.location,
        sources=sources,
        pipeline=args.pipeline,
        use_llm=args.use_llm,
    )

    spots = result.get("spots", [])
    if not spots:
        print(f"No specific spots extracted for '{args.category}' in '{args.location}'. Try a broader query.")
        return

    # Print results table
    table = Table(
        title=f"Top Trending Spots: {result['category']} in {result['location']}",
        box=box.ROUNDED,
        border_style="cyan",
    )
    table.add_column("Rank", style="dim", width=6)
    table.add_column("Trending Spot / Place", style="bold white", min_width=25)
    table.add_column("Trend Score", style="bold green", justify="center")
    table.add_column("Mentions", style="cyan", justify="right")
    table.add_column("Sources", style="magenta")

    for s in spots[:25]:
        sources_str = ", ".join(s.get("sources", []))
        table.add_row(
            f"#{s['rank']}",
            f"{s['spot']}",
            f"{s.get('trend_score', 80)}/100",
            str(s.get("mention_count", 1)),
            sources_str,
        )

    try:
        console.print()
        console.print(table)
        console.print()
        console.print(Panel.fit(
            f"[green]Found {len(spots)} trending spots![/green]\n"
            f"Saved JSON: [cyan]{result['files']['spots_json']}[/cyan]\n"
            f"Updated CSV: [cyan]{result['files']['csv']}[/cyan]\n"
            f"Launch Dashboard: [bold cyan]python main.py serve[/bold cyan]",
            border_style="green",
        ))
    except Exception:
        print(f"\n--- Found {len(spots)} spots! Run 'python main.py serve' to view in browser. ---")


def cmd_scrape(args):
    """Alias for search with default global parameters."""
    args.category = getattr(args, "category", "tourist spots")
    args.location = getattr(args, "location", "World")
    cmd_search(args)


def cmd_serve(args):
    """Launch the FastAPI dashboard."""
    import uvicorn
    print("\n" + "="*50)
    print(f" Starting Interactive Trending Spots Dashboard")
    print(f" Open in browser: http://localhost:{args.port}")
    print("="*50 + "\n")

    uvicorn.run(
        "dashboard.app:app",
        host=args.host,
        port=args.port,
        reload=True,
        log_level="info",
    )


def cmd_fb_login(args):
    """Open a visible browser, log in to Facebook, save the session."""
    from scrapers.facebook_scraper import FacebookScraper

    config = load_config()
    if not config.get("facebook", {}).get("storage_state"):
        config.setdefault("facebook", {})["storage_state"] = str(
            Path(__file__).parent / "data" / "facebook_state.json"
        )
    scraper = FacebookScraper(config)
    path = scraper.login_and_save_state(timeout_sec=args.timeout)
    if path:
        console.print(
            "[green]Facebook post search is now enabled "
            f"(facebook.storage_state = {path}).[/green]"
        )


def cmd_llm_test(args):
    """Test LLM connectivity and venue name extraction without scraping."""
    import json

    from scrapers.llm_extractor import LLMExtractor

    config = load_config()
    llm_cfg = config.get("llm", {})

    if not llm_cfg.get("enabled", False):
        console.print("[yellow]LLM extractor is disabled in config.json[/yellow]")
        console.print(
            'Set "llm.enabled": true and provide an api_key (or env LLM_API_KEY).'
        )
        console.print(
            'Example: {"llm": {"enabled": true, "provider": "openai_compatible", '
            '"model": "llama-3.1-8b-instant", "api_key": "gsk_...", '
            '"base_url": "https://api.groq.com/openai/v1"}}'
        )
        return

    extractor = LLMExtractor(config)

    # Default test texts if none provided
    default_texts = [
        "lets take you to banjos",
        "spice villa restaurant",
        "the perfect spot to chill with friends",
        "haldiram's dhaba",
        "27BCFPV6682M1ZN GST number",
        "vegge mountain panch and cheesy loaded nachos",
    ]
    texts = args.text if args.text else default_texts

    location = getattr(args, "location", None) or "Nagpur"

    console.print(f"[cyan]Testing LLM: {extractor.provider} / {extractor.model}[/cyan]")
    console.print(f"Location: {location}")
    console.print(f"Texts to process: {len(texts)}\n")

    try:
        names = extractor.extract_restaurant_names(texts, location=location)
    except Exception as e:
        console.print(f"[red]✗ LLM call failed: {e}[/red]")
        console.print(
            "[dim]Check your api_key, base_url, and that the provider/model are correct.[/dim]"
        )
        return

    console.print("\n[green]Results:[/green]")
    if names:
        for i, name in enumerate(names, 1):
            console.print(f"  {i}. {name}")
    else:
        console.print("  (no venue names extracted)")

    # Show raw client status for debugging
    client = extractor._get_client()
    if client is None:
        console.print(f"\n[yellow]Note: {extractor._client_error}[/yellow]")


def cmd_list_runs(args):
    """List previous searches."""
    config = load_config()
    storage = DataStorage(config)
    runs = storage.list_searches()

    if not runs:
        print("No searches found yet. Try: python main.py search --category 'restaurants' --location 'India'")
        return

    table = Table(title="Previous Search Runs", box=box.ROUNDED, border_style="blue")
    table.add_column("Filename", style="cyan")
    table.add_column("Category", style="yellow")
    table.add_column("Location", style="green")
    table.add_column("Spots Found", style="white", justify="right")
    table.add_column("Scraped At", style="dim")

    for r in runs:
        table.add_row(
            r["filename"],
            r.get("category", ""),
            r.get("location", ""),
            str(r.get("total_spots", 0)),
            r.get("scraped_at", "")[:19].replace("T", " "),
        )

    try:
        console.print(table)
    except Exception:
        for r in runs:
            print(f"- {r['category']} in {r['location']}: {r.get('total_spots', 0)} spots ({r['filename']})")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Social Media Places & Spots Scraper",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    subparsers = parser.add_subparsers(dest="command")

    # search
    search_p = subparsers.add_parser("search", help="Search trending spots for a category & location")
    search_p.add_argument("--category", "-c", default="restaurants", help="Spot category (e.g. restaurants, cafes, tourist spots)")
    search_p.add_argument("--location", "-l", default="India", help="Target location (e.g. India, Mumbai, Goa, Paris, World)")
    search_p.add_argument("--sources", "-s", nargs="+", choices=["venues", "google", "google_maps", "instagram", "facebook", "reddit", "overpass"], help="Sources to scrape")
    search_p.add_argument("--pipeline", choices=["social", "optimized", "google_maps"], default="social", help="Pipeline mode: social (instagram+facebook+google_maps+google, top priority), optimized (same as social), google_maps (full incl. browser scraping + static POIs)")
    search_p.add_argument("--use-llm", action="store_true", help="Enable LLM-based name extraction for messy OCR/Whisper text")

    # scrape
    scrape_p = subparsers.add_parser("scrape", help="Scrape trending spots")
    scrape_p.add_argument("--category", "-c", default="tourist spots", help="Category")
    scrape_p.add_argument("--location", "-l", default="World", help="Location")
    scrape_p.add_argument("--sources", "-s", nargs="+", choices=["venues", "google", "google_maps", "instagram", "facebook", "reddit", "overpass"], help="Sources")
    scrape_p.add_argument("--pipeline", choices=["social", "optimized", "google_maps"], default="social", help="Pipeline mode: social (instagram+facebook+google_maps+google, top priority), optimized (same as social), google_maps (full incl. browser scraping + static POIs)")
    scrape_p.add_argument("--use-llm", action="store_true", help="Enable LLM-based name extraction for messy OCR/Whisper text")

    # serve
    serve_p = subparsers.add_parser("serve", help="Start the FastAPI dashboard")
    serve_p.add_argument("--host", default="0.0.0.0", help="Host")
    serve_p.add_argument("--port", type=int, default=8000, help="Port")
    serve_p.add_argument("--reload", action="store_true", help="Auto-reload")

    # list-runs
    subparsers.add_parser("list-runs", help="List previous search runs")

    # fb-login
    fb_p = subparsers.add_parser(
        "fb-login",
        help="Log in to Facebook once and save the session (enables post search)",
    )
    fb_p.add_argument("--timeout", type=int, default=180, help="Seconds to wait for login")

    # llm-test
    llm_p = subparsers.add_parser(
        "llm-test",
        help="Test LLM connectivity and venue name extraction (no scraping)",
    )
    llm_p.add_argument(
        "--text",
        nargs="+",
        default=None,
        help="Test text(s) to extract venue names from",
    )

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "search":
        cmd_search(args)
    elif args.command == "scrape":
        cmd_scrape(args)
    elif args.command == "serve":
        cmd_serve(args)
    elif args.command == "list-runs":
        cmd_list_runs(args)
    elif args.command == "fb-login":
        cmd_fb_login(args)
    elif args.command == "llm-test":
        cmd_llm_test(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
