#!/usr/bin/env python

from __future__ import annotations

import argparse
import bz2
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Any, Dict, List

import requests
from bs4 import BeautifulSoup

SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from maintain.fetchers.preprint_archive import PreprintArchive, log, parse_utc

ARCHIVE = PreprintArchive("chemrxiv")
CHEMRXIV_DASHBOARD_DATA_URL = (
    "https://raw.githubusercontent.com/chemrxiv-dashboard/"
    "chemrxiv-dashboard.github.io/master/data/allchemrxiv_data.json.bz2"
)


def _norm(value: Any) -> str:
    return str(value or "").strip()


def _strip_html(value: Any) -> str:
    text = _norm(value)
    if not text:
        return ""
    if "<" not in text and ">" not in text:
        return text
    return BeautifulSoup(text, "html.parser").get_text(" ", strip=True)


def parse_authors(raw_authors: Any) -> List[str]:
    if not isinstance(raw_authors, list):
        return []
    out: List[str] = []
    seen = set()
    for item in raw_authors:
        if not isinstance(item, dict):
            continue
        name = " ".join(
            part for part in (_norm(item.get("firstName")), _norm(item.get("lastName"))) if part
        ).strip()
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def parse_categories(raw_categories: Any, raw_subject: Any) -> List[str]:
    out: List[str] = []
    seen = set()
    if isinstance(raw_categories, list):
        for item in raw_categories:
            if isinstance(item, dict):
                name = _norm(item.get("name"))
            else:
                name = _norm(item)
            if not name or name in seen:
                continue
            seen.add(name)
            out.append(name)
    subject = _norm(raw_subject)
    if subject and subject not in seen:
        out.append(subject)
    return out


def _strip_version_from_doi(doi: str) -> str:
    return re.sub(r"\.v\d+$", "", _norm(doi), flags=re.IGNORECASE)


def normalize_chemrxiv_record(raw: Dict[str, Any]) -> Dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    item_id = _norm(raw.get("id"))
    doi = _norm(raw.get("doi"))
    if not item_id or not doi:
        return None
    title = _norm(raw.get("title"))
    if not title:
        return None
    categories = parse_categories(raw.get("categories"), raw.get("subject"))
    published_dt = parse_utc(raw.get("publishedDate")) or parse_utc(raw.get("approvedDate"))
    published = published_dt.isoformat() if published_dt else None
    version = _norm(raw.get("version"))
    article_url = f"https://chemrxiv.org/engage/chemrxiv/article-details/{item_id}"
    asset = raw.get("asset") if isinstance(raw.get("asset"), dict) else {}
    original_asset = asset.get("original") if isinstance(asset.get("original"), dict) else {}
    pdf_url = _norm(original_asset.get("url"))
    return {
        "id": f"chemrxiv-{item_id}",
        "source": "chemrxiv",
        "source_paper_id": item_id,
        "doi": doi,
        "version": version or None,
        "title": title,
        "abstract": _strip_html(raw.get("abstract")),
        "authors": parse_authors(raw.get("authors")),
        "primary_category": categories[0] if categories else (_norm(raw.get("subject")) or None),
        "categories": categories,
        "published": published,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "link": article_url,
        "pdf_url": pdf_url or None,
        "abs_url": article_url,
        "chemrxiv_status": _norm(raw.get("status")),
        "is_latest_version": bool(raw.get("isLatestVersion", False)),
        "base_doi": _strip_version_from_doi(doi),
    }


def fetch_chemrxiv_dataset(*, timeout: int = 120, retries: int = 3) -> Dict[str, Dict[str, Any]]:
    last_error: Exception | None = None
    for attempt in range(1, max(int(retries or 1), 1) + 1):
        try:
            resp = requests.get(CHEMRXIV_DASHBOARD_DATA_URL, timeout=max(int(timeout or 1), 1))
            resp.raise_for_status()
            payload = json.loads(bz2.decompress(resp.content))
            if not isinstance(payload, dict):
                raise RuntimeError("ChemRxiv dashboard payload 不是 dict")
            return payload
        except Exception as exc:
            last_error = exc
            if attempt >= max(int(retries or 1), 1):
                break
            log(f"[ChemRxiv] dataset retry {attempt}/{retries} error={exc}")
            time.sleep(float(attempt))
    if last_error is not None:
        raise last_error
    raise RuntimeError("ChemRxiv dataset 下载失败")


def fetch_chemrxiv_metadata(
    *,
    days: int | None = None,
    output_file: str | None = None,
    ignore_seen: bool = False,
) -> None:
    end_date = datetime.now(timezone.utc)
    start_date, seen_ids, latest_published_at, source_desc = ARCHIVE.window(end_date, days, ignore_seen)
    print("::group::Step 1 - fetch ChemRxiv", flush=True)
    log(
        "🌍 [ChemRxiv Ingest] Window: "
        f"{start_date.strftime('%Y%m%d%H%M')} TO {end_date.strftime('%Y%m%d%H%M')} "
        f"({source_desc})"
    )
    dataset = fetch_chemrxiv_dataset()

    unique_papers: Dict[str, Dict[str, Any]] = {}
    max_published_new: datetime | None = None
    for raw in dataset.values():
        normalized = normalize_chemrxiv_record(raw)
        if not normalized:
            continue
        published_dt = parse_utc(normalized.get("published"))
        if not published_dt:
            continue
        if published_dt < start_date or published_dt >= end_date:
            continue
        pid = _norm(normalized.get("id"))
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        unique_papers[pid] = normalized
        if max_published_new is None or published_dt > max_published_new:
            max_published_new = published_dt

    total_count = len(unique_papers)
    log(f"✅ All Done. Total unique ChemRxiv papers fetched: {total_count}")

    ARCHIVE.write_results(list(unique_papers.values()), end_date, output_file)
    if total_count <= 0:
        log("⚠️ No ChemRxiv papers found. Check your date range or upstream dataset.")
    ARCHIVE.save_progress(seen_ids, max_published_new or latest_published_at, end_date)
    print("::endgroup::", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="抓取 ChemRxiv 论文元数据（基于公开 dashboard 数据镜像）。")
    parser.add_argument("--days", type=int, default=None, help="抓取窗口天数。")
    parser.add_argument("--output", type=str, default=None, help="输出 JSON 文件路径。")
    parser.add_argument("--ignore-seen", action="store_true", help="忽略已见状态，严格按 days_window 回溯。")
    args = parser.parse_args()

    fetch_chemrxiv_metadata(
        days=args.days,
        output_file=args.output,
        ignore_seen=bool(args.ignore_seen),
    )
