from datetime import datetime, timedelta, timezone

from src.retrieval_common import estimate_dynamic_top_k, resolve_supabase_recall_window


def test_explicit_range_uses_both_utc_dates_and_single_day_keeps_rolling_window(monkeypatch):
    config = {"arxiv_paper_setting": {"days_window": 9}}
    now = datetime(2026, 12, 29, 5, tzinfo=timezone(timedelta(hours=8)))
    monkeypatch.setenv("DPR_RUN_DATE", "20261229")
    start, end = resolve_supabase_recall_window(config, now)
    assert end == datetime(2026, 12, 28, 21, tzinfo=timezone.utc)
    assert end.tzinfo is timezone.utc
    assert start == end - timedelta(days=9)

    monkeypatch.setenv("DPR_RUN_DATE", "20261201-20261210")
    assert resolve_supabase_recall_window(config, now) == (
        datetime(2026, 12, 1, tzinfo=timezone.utc),
        datetime(2026, 12, 11, tzinfo=timezone.utc),
    )


def test_top_k_increases_after_each_full_thousand():
    assert [estimate_dynamic_top_k(n) for n in (None, 0, 1000, 1001, 2000, 2001)] == [
        50, 50, 50, 100, 100, 150
    ]
