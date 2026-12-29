#!/usr/bin/env python
"""Fetch medRxiv metadata with an independent archive and crawl cursor."""

import sys
from pathlib import Path

SRC_DIR = str(Path(__file__).resolve().parents[2])
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from maintain.fetchers.rxiv import RxivFetcher

fetcher = RxivFetcher("medRxiv")
ARCHIVE = fetcher.archive
build_medrxiv_paper_id = fetcher.build_paper_id
normalize_medrxiv_record = fetcher.normalize_record
fetch_medrxiv_metadata = fetcher.fetch_metadata

if __name__ == "__main__":
    fetcher.main()
