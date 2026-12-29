#!/usr/bin/env python
"""Fetch bioRxiv metadata with an independent archive and crawl cursor."""

import sys
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from maintain.fetchers.rxiv import RxivFetcher

fetcher = RxivFetcher("bioRxiv")
ARCHIVE = fetcher.archive
build_biorxiv_paper_id = fetcher.build_paper_id
normalize_biorxiv_record = fetcher.normalize_record
fetch_biorxiv_metadata = fetcher.fetch_metadata

if __name__ == "__main__":
    fetcher.main()
