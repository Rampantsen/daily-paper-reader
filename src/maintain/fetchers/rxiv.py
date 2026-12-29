"""Shared details API for bioRxiv and medRxiv."""

import argparse
from datetime import datetime, timedelta, timezone
import re
import time
from typing import Any, Dict, List, Tuple

import requests

from .preprint_archive import PreprintArchive, log, parse_utc


def _norm(value: Any) -> str:
    return str(value or "").strip()


def iter_time_windows(
    start_date: datetime,
    end_date: datetime,
    chunk_days: int,
) -> List[Tuple[datetime, datetime]]:
    chunk_days = max(int(chunk_days or 1), 1)
    cursor = start_date
    windows: List[Tuple[datetime, datetime]] = []
    while cursor < end_date:
        next_cursor = min(cursor + timedelta(days=chunk_days), end_date)
        windows.append((cursor, next_cursor))
        cursor = next_cursor
    return windows


def _slugify_id(raw: str) -> str:
    text = _norm(raw).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = re.sub(r"-+", "-", text).strip("-")
    return text or "item"


def parse_authors(raw_authors: Any) -> List[str]:
    text = _norm(raw_authors)
    if not text:
        return []
    out: List[str] = []
    seen = set()
    for item in text.split(";"):
        name = _norm(item)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def _version_suffix(version) -> str:
    text = _norm(version)
    return f"v{text}" if text and not text.startswith("v") else text


class RxivFetcher:
    def __init__(self, label: str):
        self.label = label
        self.source = label.lower()
        self.archive = PreprintArchive(self.source)
        self.api_base = f"https://api.biorxiv.org/details/{self.source}"

    def build_paper_id(self, doi: str, version: str | int | None) -> str:
        return f"{self.source}-{_slugify_id(doi)}-{_version_suffix(version) or 'v1'}"

    def normalize_record(self, raw: Dict[str, Any]) -> Dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        doi = _norm(raw.get("doi"))
        version = _norm(raw.get("version") or "1")
        if not doi:
            return None
        category = _norm(raw.get("category"))
        published = _norm(raw.get("date"))
        if published and re.fullmatch(r"\d{4}-\d{2}-\d{2}", published):
            published = f"{published}T00:00:00+00:00"
        abs_url = f"https://www.{self.source}.org/content/{doi}{_version_suffix(version)}"
        pdf_url = f"{abs_url}.full.pdf"
        return {
            "id": self.build_paper_id(doi, version),
            "source": self.source,
            "source_paper_id": doi,
            "doi": doi,
            "version": version,
            "title": _norm(raw.get("title")),
            "abstract": _norm(raw.get("abstract")),
            "authors": parse_authors(raw.get("authors")),
            "primary_category": category or None,
            "categories": [category] if category else [],
            "published": published or None,
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "link": pdf_url,
            "pdf_url": pdf_url,
            "abs_url": abs_url,
        }

    def fetch_window_records(
        self, start_dt: datetime, end_dt: datetime, *, timeout: int = 60
    ) -> List[Dict[str, Any]]:
        start_text = start_dt.date().isoformat()
        end_text = (end_dt - timedelta(seconds=1)).date().isoformat()
        cursor = 0
        page_size = 100
        total = None
        out: List[Dict[str, Any]] = []
        seen_ids = set()

        while True:
            url = f"{self.api_base}/{start_text}/{end_text}/{cursor}"
            resp = requests.get(url, timeout=timeout)
            resp.raise_for_status()
            data = resp.json() or {}
            messages = data.get("messages") or []
            if isinstance(messages, list) and messages:
                first_msg = messages[0] if isinstance(messages[0], dict) else {}
                try:
                    total = int(first_msg.get("total") or total or 0)
                except Exception:
                    total = total or 0
                try:
                    page_size = max(int(first_msg.get("count") or page_size or 100), 1)
                except Exception:
                    page_size = page_size or 100
            collection = data.get("collection") or []
            if not isinstance(collection, list) or not collection:
                break

            fetched_this_page = 0
            for raw in collection:
                normalized = self.normalize_record(raw)
                if not normalized:
                    continue
                pid = _norm(normalized.get("id"))
                if not pid or pid in seen_ids:
                    continue
                seen_ids.add(pid)
                out.append(normalized)
                fetched_this_page += 1

            cursor += page_size
            if total is not None and cursor >= total:
                break
            if fetched_this_page <= 0:
                break
            time.sleep(0.5)
        return out

    def fetch_metadata(
        self,
        *,
        days: int | None = None,
        output_file: str | None = None,
        ignore_seen: bool = False,
        chunk_days: int = 7,
    ) -> None:
        end_date = datetime.now(timezone.utc)
        start_date, seen_ids, latest_published_at, source_desc = self.archive.window(
            end_date, days, ignore_seen
        )
        label = self.label
        windows = iter_time_windows(start_date, end_date, chunk_days=chunk_days)
        unique_papers: Dict[str, Dict[str, Any]] = {}
        failed_windows = 0
        max_published_new: datetime | None = None

        print(f"::group::Step 1 - fetch {label}", flush=True)
        log(
            f"🌍 [{label} Ingest] Window: "
            f"{start_date.strftime('%Y%m%d%H%M')} TO {end_date.strftime('%Y%m%d%H%M')} "
            f"({source_desc})"
        )
        if len(windows) > 1:
            log(f"🗓️  [{label} Ingest] 将按 {chunk_days} 天/片拆分窗口：{len(windows)} 段")

        for idx, (window_start, window_end) in enumerate(windows, start=1):
            log(
                f"[{label}] 抓取窗口 {idx}/{len(windows)}："
                f"{window_start.date().isoformat()} ~ {(window_end - timedelta(seconds=1)).date().isoformat()}"
            )
            try:
                rows = self.fetch_window_records(window_start, window_end)
            except Exception as exc:
                failed_windows += 1
                log(f"[WARN] {label} 窗口抓取失败，将跳过：{exc}")
                continue

            for paper in rows:
                pid = _norm(paper.get("id"))
                if not pid or pid in seen_ids:
                    continue
                unique_papers[pid] = paper
                published_dt = parse_utc(paper.get("published"))
                if published_dt and (max_published_new is None or published_dt > max_published_new):
                    max_published_new = published_dt
                seen_ids.add(pid)

        total_count = len(unique_papers)
        log(f"✅ All Done. Total unique {label} papers fetched: {total_count}")

        self.archive.write_results(list(unique_papers.values()), end_date, output_file)
        if total_count <= 0:
            log(f"⚠️ No {label} papers found. Check your date range or network.")

        # Preserve both checkpoints after any failed window so it can be retried.
        if failed_windows:
            log(f"[WARN] 本次有 {failed_windows}/{len(windows)} 个窗口抓取失败，已跳过水位线推进。")
        else:
            self.archive.save_progress(seen_ids, max_published_new or latest_published_at, end_date)
        print("::endgroup::", flush=True)

        # 全部窗口都失败说明上游不可用，必须让流水线可见地失败，而不是静默返回 0 篇。
        if windows and failed_windows == len(windows):
            raise SystemExit(
                f"{label} 全部 {len(windows)} 个抓取窗口均失败，判定为上游不可用，本次维护中止。"
            )

    def main(self) -> None:
        parser = argparse.ArgumentParser(description=f"抓取 {self.label} 论文元数据。")
        parser.add_argument("--days", type=int, default=None, help="抓取窗口天数。")
        parser.add_argument("--output", type=str, default=None, help="输出 JSON 文件路径。")
        parser.add_argument(
            "--ignore-seen", action="store_true", help="忽略已见状态，严格按 days_window 回溯。"
        )
        parser.add_argument(
            "--chunk-days", type=int, default=7, help="将时间窗口拆分为若干段（默认 7 天）。"
        )
        args = parser.parse_args()

        self.fetch_metadata(
            days=args.days,
            output_file=args.output,
            ignore_seen=bool(args.ignore_seen),
            chunk_days=int(args.chunk_days or 7),
        )
