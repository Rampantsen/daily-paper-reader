"""Generate the public link-only feed from the reader's arXiv metadata."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import re
import unicodedata


ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "app" / "daily"
TOPIC_VERSION = 2
# 也收录只在实验部分说明用了人形平台的论文。
HUMANOID = re.compile(r"\b(?:humanoids?|biped(?:al|s)?|unitree [gh]1)\b")
HUMANOID_PLATFORM = re.compile(
    r"\b(?:unitree [gh]1|humanoid (?:robots?|arms?|hands?|platforms?|embodiments?|manipulat\w*|"
    r"furniture assembly)|(?:real|physical|simulated|bimanual|wheeled) humanoids?)\b"
)
MANIPULATION = re.compile(
    r"\b(?:\w*manipulat\w*|bi ?manual|dual arm\w*|dexterous|grasp\w*|tactile|teleop\w*|"
    r"hand object|humanoid object|object (?:interaction|handover|transfer|transport)|"
    r"pick(?:ing)? (?:up|and place|objects?)|bin picking|handovers?|heavy lifting|"
    r"(?:lifting|stacking|carrying|throwing|catching|pushing|pulling) (?:a |an )?(?:box(?:es)?|objects?|loads?|balls?)|"
    r"folding (?:laundry|clothes|cloth)|pouring|peg in hole|screwdriving|in hand|reorient\w* objects?|"
    r"opening (?:a |the )?(?:doors?|drawers?)|(?:door|drawer) opening|tool use|vlas?|vision language action|whole body interaction|contact rich interaction)\b"
)
CATEGORIES = {
    "运动控制": r"\b(control\w*|locomot\w*|biped\w*|walking|balance|gait|wbc|motion (generation|tracking|trackers?|planning|synthesis|retargeting|imitation))\b",
    "导航": r"\b(navigat\w*|path planning|vln|spatial memory|obstacle avoidance)\b",
}


def words(value):
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", value).casefold()))


def classify(row, people):
    title = " ".join(row["title"].split())
    names = {" ".join(name.casefold().split()) for name in row["authors"]}
    authors = [name for name in people if name.casefold() in names]
    text = " " + words(title + " " + (row.get("abstract") or "")) + " "
    related, topics = [], []
    # Cross-listed author papers from other categories can also be humanoid research.
    humanoid = HUMANOID.search(text[:520])
    survey = re.search(r"\b(acceptance|intention to use|perceived safety)\b", words(title))
    if not survey and (humanoid or HUMANOID_PLATFORM.search(text)) and MANIPULATION.search(text):
        topics.append("人形操作")
    if "cs.RO" in row["categories"]:
        related = [name for name, terms in people.items() if name not in authors and
                   any(f" {term} " in text for term in terms)]
        if humanoid and not survey:
            topics += [topic for topic, pattern in CATEGORIES.items()
                      if re.search(pattern, text)]
            if (re.search(r"\b(loco ?manipulation|humanoid object|whole body|full body)\b", text)
                    and re.search(r"\b(manipulat\w*|grasp\w*|objects?|contacts?|bimanual|pick and place|interact\w*)\b", text)):
                topics.append("全身操作")
            if not topics and re.search(r"\b(manipulat\w*|whole body|vla|sim to real|humanoid skills?)\b", text):
                topics.append("其他人形研究")
    return dict(title=title, date=date.fromisoformat(row["published"][:10]).isoformat(),
                authors=authors, related=related, topics=topics)


def build_feed(rows, people, previous, today):
    latest = {}
    for row in rows:
        match = re.fullmatch(r"(\d{4}\.\d{4,5})(?:v(\d+))?", row["id"])
        if not match or not row["title"].strip():
            continue
        pid, version = match[1], int(match[2] or 1)
        if pid not in latest or version > latest[pid][0]:
            latest[pid] = version, row

    papers = {}
    for old in previous.get("papers", []):
        signed = [name for name in old["authors"] if name in people]
        similar = [name for name in old["related"] if name in people
                   and previous["people"].get(name) == people[name]]
        if signed or similar or old["topics"]:
            papers[old["id"]] = dict(old, authors=signed, related=similar)
    for pid, (_, row) in latest.items():
        paper = classify(row, people)
        if paper["authors"] or paper["topics"] or paper["related"]:
            papers[pid] = dict(id=pid, **paper)
    ordered = sorted(papers.values(), key=lambda p: (p["date"], bool(p["authors"]),
                     bool(p["topics"]), bool(p["related"]),
                     bool(re.search("humanoid|biped", p["title"], re.I)), p["id"]), reverse=True)
    # 精选不挤占作者署名名额。单独限制宽泛的主题，避免淹没人形机器人论文。
    counts = defaultdict(int)
    selected = []
    for paper in ordered:
        if not paper["authors"] and "人形操作" not in paper["topics"]:
            if paper["topics"]:
                key = paper["date"], "humanoid"
                if counts[key] >= 8:
                    continue
            else:
                key = min(((paper["date"], name) for name in paper["related"]), key=counts.__getitem__)
                if counts[key] >= 1:
                    continue
            counts[key] += 1
        selected.append(paper)
    return {"checked": today.isoformat(), "topic_version": TOPIC_VERSION, "people": people, "papers": selected}


def fetch_window(db, people, start, end, include_robotics):
    """Use short UTC slices: a PostgREST timeout must not count as zero hits."""
    from src.supabase_source import _build_headers, _is_statement_timeout, _request_with_retries

    filters = ["authors.cs." + json.dumps([name], ensure_ascii=False) for name in people]
    if include_robotics:
        filters.append('categories.cs.["cs.RO"]')
    url = db["url"].rstrip("/") + "/rest/v1/" + db["papers_table"]
    headers = _build_headers(db["anon_key"], db["schema"])
    rows = []
    while True:
        params = [
            ("select", "id,title,abstract,authors,categories,published"),
            ("published", "gte." + start.isoformat()), ("published", "lt." + end.isoformat()),
            ("or", "(" + ",".join(filters) + ")"),
            ("order", "published.desc,id.asc"), ("limit", 500), ("offset", len(rows)),
        ]
        response = _request_with_retries("GET", url, headers=headers, timeout=35, params=params)
        if response.status_code >= 400 and _is_statement_timeout(response) and (end-start).days > 1:
            mid = start + timedelta(days=(end-start).days // 2)
            return (fetch_window(db, people, start, mid, include_robotics)
                    + fetch_window(db, people, mid, end, include_robotics))
        response.raise_for_status()
        page = response.json()
        if not isinstance(page, list):
            raise ValueError("arXiv 元数据格式异常")
        rows.extend(page)
        if len(page) < 500:
            return rows


def recent_daily_rows(start, today):
    """Supplement the shared database with the reader's direct arXiv results."""
    day = today
    while day >= start:
        token = day.strftime("%Y%m%d")
        path = ROOT / "archive" / token / "recommend" / f"arxiv_papers_{token}.standard.json"
        if path.is_file():
            report = json.loads(path.read_text(encoding="utf-8"))
            for section in ("deep_dive", "quick_skim"):
                for row in report.get(section, []):
                    if row.get("source") == "arxiv":
                        yield row
        day -= timedelta(days=1)


def refresh(db, people, target, today):
    previous = json.loads(target.read_text(encoding="utf-8")) if target.exists() else {}
    # 首次载入或名单变化时回溯 90 天署名、28 天机器人论文，日常重叠检索 10 天。
    rebuild = previous.get("people") != people
    end = today + timedelta(days=1)
    last = date.fromisoformat(previous["checked"]) if previous else today
    lookback = 90 if rebuild else max(10, (today - last).days + 7)
    if previous.get("topic_version") != TOPIC_VERSION:
        lookback = max(28, lookback)
    earliest = end - timedelta(days=lookback)
    cutoff = end - timedelta(days=28) if rebuild else earliest
    rows = []
    while end > earliest:
        start = max(cutoff if end > cutoff else earliest, end - timedelta(days=3))
        rows.extend(fetch_window(db, people, start, end, end > cutoff))
        end = start
    if not rows:
        raise RuntimeError("数据源未返回任何记录，保留上次发布结果")
    # 共享库可能晚于日报。按原规则筛选和去重，不能仅靠旧日报宣告数据库检查成功。
    rows.extend(recent_daily_rows(earliest, today))
    result = build_feed(rows, people, previous, today)
    if not result["papers"]:
        raise RuntimeError("没有可发布的论文，保留上次结果")
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(target)
    print(f"读取 {len(rows)} 条公开记录，累计 {len(result['papers'])} 篇论文")


if __name__ == "__main__":
    import yaml
    from src.source_config import get_source_backend

    config = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    db = get_source_backend(config, "arxiv")
    if not db["enabled"] or not db["url"] or not db["anon_key"]:
        raise RuntimeError("请检查现有 arXiv 只读数据源配置")
    people = json.loads((SITE / "authors.json").read_text(encoding="utf-8"))
    refresh(db, people, SITE / "papers.json", datetime.now(timezone(timedelta(hours=8))).date())
