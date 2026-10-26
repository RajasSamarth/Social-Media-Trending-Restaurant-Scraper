"""
storage.py

Handles saving and loading scraped spots and search runs to/from CSV and JSON.
Ensures every search session generates its own individual CSV file
while maintaining an optional cumulative archive.
"""

import json
import csv
import re
from datetime import datetime
from pathlib import Path
from typing import List, Dict, Any, Optional

from rich.console import Console

console = Console()


class DataStorage:
    """Manages CSV and JSON data persistence for dynamic searches."""

    def __init__(self, config: Dict):
        self.config = config.get("output", {})
        self.data_dir = Path(self.config.get("data_dir", "data"))
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def _safe_slug(self, text: str) -> str:
        return re.sub(r'[^a-zA-Z0-9_\-]', '_', text.strip().lower())

    def save_session_csv(
        self,
        spots: List[Dict[str, Any]],
        category: str = "",
        location: str = "",
        csv_path: Optional[Path] = None,
    ) -> Path:
        """Save spots of a SINGLE search session to its dedicated CSV file."""
        if csv_path is None:
            cat_slug = self._safe_slug(category or "general")
            loc_slug = self._safe_slug(location or "global")
            date_str = datetime.utcnow().strftime("%Y-%m-%d_%H-%M-%S")
            csv_path = self.data_dir / f"spots_{cat_slug}_{loc_slug}_{date_str}.csv"

        fieldnames = [
            "rank", "spot", "category", "location",
            "trend_score", "mention_count", "sources", "sample_context", "extracted_at"
        ]

        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for record in spots:
                src_list = record.get("sources", [])
                src_str = ", ".join(src_list) if isinstance(src_list, list) else str(src_list)
                writer.writerow({
                    "rank": record.get("rank", ""),
                    "spot": record.get("spot", record.get("place", "")),
                    "category": category or record.get("category", ""),
                    "location": location or record.get("location", ""),
                    "trend_score": record.get("trend_score", ""),
                    "mention_count": record.get("mention_count", 0),
                    "sources": src_str,
                    "sample_context": record.get("sample_context", ""),
                    "extracted_at": record.get("extracted_at", ""),
                })
        return csv_path

    def save_search_run(
        self,
        spots: List[Dict[str, Any]],
        raw_records: List[Dict[str, Any]],
        category: str,
        location: str,
        sources: List[str],
    ) -> Dict[str, Any]:
        """Save a complete search run with session-specific CSV and JSON."""
        date_str = datetime.utcnow().strftime("%Y-%m-%d_%H-%M-%S")
        cat_slug = self._safe_slug(category or "general")
        loc_slug = self._safe_slug(location or "global")

        # 1. Save raw records
        raw_filename = f"raw_{cat_slug}_{loc_slug}_{date_str}.json"
        raw_path = self.data_dir / raw_filename
        with open(raw_path, "w", encoding="utf-8") as f:
            json.dump({
                "category": category,
                "location": location,
                "sources": sources,
                "scraped_at": date_str,
                "count": len(raw_records),
                "records": raw_records,
            }, f, indent=2, ensure_ascii=False)

        # 2. Save ranked spots JSON
        spots_filename = f"spots_{cat_slug}_{loc_slug}_{date_str}.json"
        spots_path = self.data_dir / spots_filename
        search_meta = {
            "category": category,
            "location": location if location else "Global",
            "sources": sources,
            "scraped_at": datetime.utcnow().isoformat(),
            "total_spots": len(spots),
            "spots": spots,
        }
        with open(spots_path, "w", encoding="utf-8") as f:
            json.dump(search_meta, f, indent=2, ensure_ascii=False)

        # 3. Update latest JSON pointer
        latest_path = self.data_dir / "latest_spots.json"
        with open(latest_path, "w", encoding="utf-8") as f:
            json.dump(search_meta, f, indent=2, ensure_ascii=False)

        # 4. Save DEDICATED SESSION CSV (contains ONLY this session's spots)
        session_csv_filename = f"spots_{cat_slug}_{loc_slug}_{date_str}.csv"
        session_csv_path = self.data_dir / session_csv_filename
        self.save_session_csv(spots, category, location, csv_path=session_csv_path)

        # 5. Also save latest session CSV pointer
        latest_csv_path = self.data_dir / "latest_spots.csv"
        self.save_session_csv(spots, category, location, csv_path=latest_csv_path)

        # 6. Append to cumulative places_all.csv archive
        self.append_spots_to_csv(spots, category, location)

        console.print(f"[blue]💾 Saved session spots JSON → {spots_path}[/blue]")
        console.print(f"[green]📄 Saved individual session CSV → {session_csv_path}[/green]")

        return {
            "spots_path": spots_path,
            "session_csv_path": session_csv_path,
            "session_csv_filename": session_csv_filename,
            "raw_path": raw_path,
        }

    def append_spots_to_csv(self, spots: List[Dict[str, Any]], category: str = "", location: str = "") -> Path:
        """Append spots to cumulative places_all.csv archive."""
        csv_path = self.data_dir / self.config.get("csv_filename", "places_all.csv")
        run_date = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        fieldnames = [
            "run_date", "category", "location", "rank", "spot",
            "mention_count", "trend_score", "sources", "sample_context", "extracted_at"
        ]

        file_exists = csv_path.exists()
        with open(csv_path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            if not file_exists:
                writer.writeheader()
            for record in spots:
                src_list = record.get("sources", [])
                src_str = ", ".join(src_list) if isinstance(src_list, list) else str(src_list)
                writer.writerow({
                    "run_date": run_date,
                    "category": category or record.get("category", ""),
                    "location": location or record.get("location", ""),
                    "rank": record.get("rank", ""),
                    "spot": record.get("spot", record.get("place", "")),
                    "mention_count": record.get("mention_count", 0),
                    "trend_score": record.get("trend_score", ""),
                    "sources": src_str,
                    "sample_context": record.get("sample_context", ""),
                    "extracted_at": record.get("extracted_at", ""),
                })
        return csv_path

    def load_latest_search(self) -> Dict[str, Any]:
        """Load the most recent search run."""
        latest_path = self.data_dir / "latest_spots.json"
        if latest_path.exists():
            with open(latest_path, "r", encoding="utf-8") as f:
                return json.load(f)

        # Fallback to any spots_*.json
        spots_files = sorted(self.data_dir.glob("spots_*.json"), reverse=True)
        if spots_files:
            with open(spots_files[0], "r", encoding="utf-8") as f:
                return json.load(f)

        return {"category": "", "location": "", "sources": [], "spots": []}

    def load_all_csv(self) -> List[Dict[str, Any]]:
        csv_path = self.data_dir / self.config.get("csv_filename", "places_all.csv")
        if not csv_path.exists():
            return []
        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            return list(reader)

    def list_searches(self) -> List[Dict[str, Any]]:
        """List all previous search runs."""
        spots_files = sorted(self.data_dir.glob("spots_*.json"), reverse=True)
        runs = []
        for f in spots_files:
            stat = f.stat()
            csv_name = f.name.replace(".json", ".csv")
            csv_exists = (self.data_dir / csv_name).exists()
            try:
                with open(f, "r", encoding="utf-8") as jf:
                    data = json.load(jf)
                    runs.append({
                        "filename": f.name,
                        "csv_filename": csv_name if csv_exists else "places_all.csv",
                        "category": data.get("category", "General"),
                        "location": data.get("location", "Global"),
                        "total_spots": data.get("total_spots", len(data.get("spots", []))),
                        "scraped_at": data.get("scraped_at", ""),
                        "size_kb": round(stat.st_size / 1024, 1),
                    })
            except Exception:
                pass
        return runs

    def load_latest_json(self) -> List[Dict[str, Any]]:
        search = self.load_latest_search()
        return search.get("spots", [])

    def list_runs(self) -> List[Dict]:
        return self.list_searches()
