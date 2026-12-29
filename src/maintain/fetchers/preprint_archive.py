"""Incremental fetch state and raw outputs for bioRxiv, medRxiv and ChemRxiv."""

import json
import os
from pathlib import Path
import re
import sys
from datetime import datetime, timedelta, timezone

try:
    from source_config import load_config_with_source_migration
except ModuleNotFoundError:
    from src.source_config import load_config_with_source_migration

ROOT = Path(__file__).resolve().parents[3]


def log(message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        print(f"[{ts}] {message}", flush=True)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:
            pass


def parse_utc(value) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _default_days() -> int:
    try:
        config = load_config_with_source_migration(str(ROOT / "config.yaml"), write_back=False)
        return int((config.get("arxiv_paper_setting") or {}).get("days_window") or 1)
    except Exception as exc:
        log(f"[WARN] 读取 config.yaml 失败：{exc}")
        return 1


def _read_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


class PreprintArchive:
    def __init__(self, source: str, folder: Path = ROOT / "archive"):
        self.source = source
        self.folder = folder

    @property
    def seen_path(self) -> Path:
        return self.folder / f"{self.source}_seen.json"

    @property
    def crawl_path(self) -> Path:
        return self.folder / f"{self.source}_crawl_state.json"

    def window(
        self, end: datetime, days: int | None, ignore_seen: bool
    ) -> tuple[datetime, set[str], datetime | None, str]:
        """Prefer the latest paper timestamp over the last successful crawl."""
        days = max(_default_days() if days is None else int(days or 1), 1)
        earliest = end - timedelta(days=days)
        if ignore_seen:
            return earliest, set(), None, f"days_window={days} (ignore_seen)"

        state = _read_state(self.seen_path)
        raw_ids = state.get("ids")
        seen = (
            {str(i).strip() for i in raw_ids if str(i).strip()}
            if isinstance(raw_ids, list)
            else set()
        )
        latest = parse_utc(state.get("latest_published_at"))
        if latest:
            start, reason = latest, "latest_published_at"
        else:
            crawl = parse_utc(_read_state(self.crawl_path).get("last_crawl_at"))
            start, reason = (crawl, "last_crawl_at") if crawl else (earliest, f"days_window={days}")
        start = max(earliest, start)
        if start >= end:
            start = end - timedelta(minutes=1)
        return start, seen, latest, reason

    def write_results(self, papers: list, end: datetime, output_file: str | None) -> None:
        # A completed empty window must still give sync.py a valid JSON array.
        if output_file:
            path = Path(output_file)
        else:
            token = os.getenv("DPR_RUN_DATE", "").strip()
            if not re.fullmatch(r"\d{8}(?:-\d{8})?", token):
                token = end.strftime("%Y%m%d")
            path = self.folder / token / "raw" / f"{self.source}_papers_{token}.json"
        _write_json(path, papers)
        log(f"💾 File saved to: {path}")

    def save_progress(self, seen: set[str], latest: datetime | None, end: datetime) -> None:
        _write_json(
            self.seen_path,
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "latest_published_at": latest.astimezone(timezone.utc).isoformat()
                if latest
                else "",
                "ids": sorted(seen),
            },
        )
        _write_json(self.crawl_path, {"last_crawl_at": end.astimezone(timezone.utc).isoformat()})
