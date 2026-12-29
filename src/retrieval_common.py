"""Date windows, configuration and retrieval limits shared by BM25 and vector recall."""

from datetime import datetime, timedelta, timezone
import os
import re
from typing import Any

if __package__:
    from .source_config import load_config_with_source_migration
else:
    from source_config import load_config_with_source_migration


DEFAULT_SHARD_DAYS = 7
DATE_RE_DAY = re.compile(r"^\d{8}$")
DATE_RE_RANGE = re.compile(r"^\d{8}-\d{8}$")


def log(message: str) -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] {message}", flush=True)


def group_start(title: str) -> None:
    print(f"::group::{title}", flush=True)


def group_end() -> None:
    print("::endgroup::", flush=True)


def load_retrieval_config(path: str) -> dict:
    """Load the configured retrieval plan without writing migrations to disk."""
    if not os.path.exists(path):
        log(f"[WARN] config.yaml 不存在：{path}")
        return {}

    try:
        data = load_config_with_source_migration(path, write_back=False)
        if isinstance(data, dict):
            return data
        log("[WARN] config.yaml 顶层结构不是字典，将忽略该配置文件。")
        return {}
    except Exception as e:
        log(f"[WARN] 读取 config.yaml 失败：{e}")
        return {}


def multi_source_rpc_enabled() -> bool:
    return str(os.getenv("DPR_ENABLE_MULTI_SOURCE_RPC") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def estimate_dynamic_top_k(total_papers: int | None) -> int:
    try:
        total = int(total_papers or 0)
    except Exception:
        total = 0
    return 50 * max(1, (total + 999) // 1000)


def normalize_utc_datetime(value: datetime | None) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def resolve_supabase_recall_window(
    config: dict[str, Any], end_dt: datetime | None = None
) -> tuple[datetime, datetime]:
    paper_setting = (config or {}).get("arxiv_paper_setting") or {}
    try:
        days = int(paper_setting.get("days_window") or 9)
    except Exception:
        days = 9
    safe_days = max(days, 1)

    anchor = normalize_utc_datetime(end_dt) or datetime.now(timezone.utc)
    token = str(os.getenv("DPR_RUN_DATE") or "").strip()

    if DATE_RE_RANGE.fullmatch(token):
        start_text, end_text = token.split("-", 1)
        try:
            start_dt = datetime.strptime(start_text, "%Y%m%d").replace(tzinfo=timezone.utc)
            end_day = datetime.strptime(end_text, "%Y%m%d").replace(tzinfo=timezone.utc)
            if end_day >= start_dt:
                return start_dt, end_day + timedelta(days=1)
        except Exception:
            pass

    if DATE_RE_DAY.fullmatch(token):
        day_start = datetime.strptime(token, "%Y%m%d").replace(tzinfo=timezone.utc)
        if safe_days > 1:
            return anchor - timedelta(days=safe_days), anchor
        return day_start, day_start + timedelta(days=1)

    return anchor - timedelta(days=safe_days), anchor


def split_supabase_time_window(
    start_dt: datetime | None,
    end_dt: datetime | None,
    *,
    shard_days: int = DEFAULT_SHARD_DAYS,
) -> list[tuple[datetime, datetime]]:
    """
    将较长时间窗口切成多个固定天数分片，避免单次 RPC 触发 statement timeout。
    """
    safe_start = normalize_utc_datetime(start_dt)
    safe_end = normalize_utc_datetime(end_dt)
    if safe_start is None or safe_end is None or safe_end <= safe_start:
        return []

    safe_shard_days = max(int(shard_days or 1), 1)
    step = timedelta(days=safe_shard_days)

    shards: list[tuple[datetime, datetime]] = []
    cursor = safe_start
    while cursor < safe_end:
        next_dt = min(cursor + step, safe_end)
        shards.append((cursor, next_dt))
        cursor = next_dt
    return shards


def format_supabase_window_for_log(
    start_dt: datetime | None,
    end_dt: datetime | None,
    time_fields: tuple[str, ...],
) -> tuple[str, str, str]:
    safe_fields = {str(f).strip() for f in (time_fields or ()) if str(f).strip()}
    if start_dt is None or end_dt is None:
        published = "N/A"
        updated = "N/A"
    else:
        window = f"{start_dt.isoformat()} ~ {end_dt.isoformat()}"
        published = window if "published" in safe_fields else "N/A"
        updated = window if "updated_at" in safe_fields else "N/A"
    return published, updated, ",".join(sorted(safe_fields))
