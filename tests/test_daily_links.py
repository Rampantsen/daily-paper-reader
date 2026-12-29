from datetime import date

from src.daily_links import build_feed


TODAY = date(2026, 12, 27)
PEOPLE = {"Tairan He": ["loco manipulation"], "Song Han": ["efficient vla"]}


def paper(pid, title, authors, abstract="", category="cs.RO"):
    return dict(id=pid, published="2026-12-22T23:00:00Z", title=title, authors=authors,
                categories=[category], abstract=abstract)


def test_last_author_and_topic_matches_are_distinct():
    feed = build_feed([
        paper("2612.10000v2", "A new controller", ["A. Smith"] * 11 + ["Song Han"],
              "Efficient VLA for humanoid loco-manipulation"),
        paper("2612.10001", "Humanoid loco-manipulation", ["Tairan Hee", "Han Song"]),
        paper("2612.10002", "Faster kernels", ["Song Han"], category="cs.LG"),
        paper("2612.10003", "Unrelated text generation", ["Song Han Jr."], category="cs.LG"),
    ], PEOPLE, {}, TODAY)
    out = {p["id"]: (p["authors"], p["related"]) for p in feed["papers"]}
    assert out == {
        "2612.10000": (["Song Han"], ["Tairan He"]),
        "2612.10001": ([], ["Tairan He"]),
        "2612.10002": (["Song Han"], []),
    }


def test_daily_topics_canonical_ids_and_no_repeats_or_erasure():
    rows = [
        paper("2612.12345v1", "Humanoid navigation", []),
        paper("2612.12345v2", "Humanoid navigation with memory", []),
        paper("2612.11111", "Whole-body humanoid manipulation", []),
        paper("2612.20202", "Whole-body control of humanoids", []),
        paper("2612.22222", "Social acceptance of humanoid service robots", []),
        paper("2612.33333", "Drone navigation", []),
        paper("not-an-id", "Humanoid locomotion", ["Song Han"]),
    ]
    first = build_feed(rows, PEOPLE, {}, TODAY)
    papers = {p["id"]: p["topics"] for p in first["papers"]}
    assert papers == {"2612.12345": ["导航"], "2612.11111": ["人形操作", "全身操作"], "2612.20202": ["运动控制"]}
    assert build_feed([], PEOPLE, first, TODAY)["papers"] == first["papers"]
    assert build_feed(rows[::-1], PEOPLE, first, TODAY) == first


def test_direct_works_are_uncapped_and_rank_before_topic_suggestions():
    rows = [paper(f"2612.{i:05}", "Humanoid motion control", []) for i in range(17)]
    rows += [paper("2612.20300", "Bipedal motion control", ["Song Han", "Tairan He"])]
    rows += [paper("2612.20301", "Efficient VLA policies", ["Another Scientist"])]
    result = build_feed(rows, PEOPLE, {}, TODAY)["papers"]
    assert result[0]["authors"] == ["Tairan He", "Song Han"]
    assert len([p for p in result if p["topics"] and not p["authors"]]) == 8
    assert any(p["related"] == ["Song Han"] for p in result)


def test_avoid_incidental_mentions():
    rows = [
        paper("2612.44444", "Acceptance of humanoid service robots", [],
              "A survey of attitudes to navigation in hospitals."),
        paper("2612.44445", "Grasping with a robot hand", [],
              "Our tests include robot fingertips. " * 40 + "Control may transfer to humanoids."),
        paper("2612.44446", "Humanoid obstacle avoidance", []),
    ]
    assert [p["id"] for p in build_feed(rows, PEOPLE, {}, TODAY)["papers"]] == ["2612.44446"]


def test_daily_refresh_splits_busy_windows_and_never_writes_after_a_failure(tmp_path, monkeypatch):
    import json
    import requests
    import pytest
    from src.daily_links import refresh

    monkeypatch.setattr("src.daily_links.ROOT", tmp_path)
    target = tmp_path / "papers.json"
    old = build_feed([paper("2612.00100", "Humanoid motion planning", [])], PEOPLE, {}, TODAY)
    target.write_text(json.dumps(old))
    unavailable = False

    def fetch(self, method, url, **kwargs):
        params = dict(kwargs["params"])
        assert 'authors.cs.["Tairan He"]' in params["or"]
        assert 'categories.cs.["cs.RO"]' in params["or"]
        start, end = [date.fromisoformat(v.split(".")[1]) for k, v in kwargs["params"] if k == "published"]
        response = requests.Response()
        response.status_code = 500 if unavailable or (end-start).days > 2 else 200
        data = {"code": "57014"} if response.status_code == 500 else [
            paper("2612.22222", "A new robot", ["Tairan He"])
        ]
        response._content = json.dumps(data).encode()
        return response

    monkeypatch.setattr(requests.Session, "request", fetch)
    db = {"url":"https://example.test", "anon_key":"test", "schema":"public", "papers_table":"papers"}
    refresh(db, PEOPLE, target, TODAY)
    before = target.read_bytes()
    assert {p["id"] for p in json.loads(before)["papers"]} == {"2612.22222", "2612.00100"}
    unavailable = True
    with pytest.raises(requests.HTTPError):
        refresh(db, PEOPLE, target, TODAY)
    assert target.read_bytes() == before


def test_change_of_watchlist_retains_older_links_for_current_authors():
    earlier = build_feed([
        paper("2512.01061", "Older article", ["Tairan He"], category="cs.AI"),
        paper("2512.01062", "Other work", ["Song Han"], category="cs.AI"),
    ], PEOPLE, {}, TODAY)
    new = build_feed([], {"Tairan He": ["loco manipulation"], "Jianfei Yang": []}, earlier, TODAY)
    assert [p["id"] for p in new["papers"]] == ["2512.01061"]


def test_refresh_includes_fresh_direct_arxiv_results_while_the_database_lags(tmp_path, monkeypatch):
    import json
    from src import daily_links

    monkeypatch.setattr(daily_links, "ROOT", tmp_path)
    target = tmp_path / "papers.json"
    known = paper("2612.10000v2", "Humanoid navigation", [])
    target.write_text(json.dumps(build_feed([known], PEOPLE, {}, TODAY)))
    monkeypatch.setattr(daily_links, "fetch_window", lambda *args: [known])
    directory = tmp_path / "archive/20261226/recommend"
    directory.mkdir(parents=True)
    report = {
        "deep_dive": [
            dict(paper("2612.41686v1", "Whole body humanoid manipulation", []),
                 published="2026-12-25 03:01:21+00:00", source="arxiv"),
            dict(known, id="2612.10000v1", title="Older humanoid navigation", source="arxiv"),
        ],
        "quick_skim": [
            dict(paper("2612.41875v1", "Efficient VLA", []), source="arxiv"),
            dict(paper("2612.33333", "Unrelated work", []), source="arxiv"),
            dict(paper("2612.44444", "Humanoid navigation", []), source="cvpr"),
        ],
    }
    (directory / "arxiv_papers_20261226.standard.json").write_text(json.dumps(report))
    daily_links.refresh({}, PEOPLE, target, TODAY)
    first = target.read_bytes()
    papers = json.loads(first)["papers"]
    assert {p["id"]: p["title"] for p in papers} == {
        "2612.10000": "Humanoid navigation",
        "2612.41686": "Whole body humanoid manipulation",
        "2612.41875": "Efficient VLA",
    }
    assert papers[0]["date"] == "2026-12-25"
    daily_links.refresh({}, PEOPLE, target, TODAY)
    assert target.read_bytes() == first


def test_daily_workflow_checks_out_reports_and_follows_the_reader():
    from pathlib import Path
    import yaml

    workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
    reader = yaml.load((workflows / "daily-paper-reader.yml").read_text(), Loader=yaml.BaseLoader)
    links = yaml.load((workflows / "daily-links.yml").read_text(), Loader=yaml.BaseLoader)
    triggers = links["on"]
    assert "workflow_dispatch" in triggers and triggers["schedule"]
    assert triggers["workflow_run"] == {
        "workflows": [reader["name"]], "types": ["completed"], "branches": ["main"]
    }
    steps = links["jobs"]["publish"]["steps"]
    checkout = next(s for s in steps if s.get("uses", "").startswith("actions/checkout@"))
    assert "archive" in checkout["with"]["sparse-checkout"].splitlines()


def test_humanoid_manipulation_is_uncapped_and_includes_non_door_tasks():
    titles = [
        "Humanoid bin picking and sorting",
        "Bimanual cloth folding for humanoids",
        "VR teleoperation of a humanoid robot",
        "Dexterous humanoid hand control",
        "A humanoid stacking boxes",
        "A general-purpose humanoid VLA",
        "Human-to-humanoid object handover",
        "Humanoid loco-manipulation",
        "Learning object interaction from human video for humanoids",
        "Tactile grasping on humanoid hands",
        "Humanoid heavy lifting",
        "Humanoid carrying a box",
        "Humanoid opening a drawer",
        "Humanoid tool use",
        "Whole-body humanoid manipulation",
    ]
    rows = [paper(f"2612.{i:05}", title, []) for i, title in enumerate(titles)]
    rows.extend([
        paper("2612.22221", "Humanoid locomotion on stairs", []),
        paper("2612.22222", "Tabletop bimanual manipulation with fixed arms", []),
        paper("2612.22223", "Object navigation for a humanoid robot", []),
    ])
    feed = build_feed(rows, PEOPLE, {}, TODAY)
    assert {p["title"] for p in feed["papers"] if "人形操作" in p["topics"]} == set(titles)


def test_real_humanoid_experiments_and_author_cross_lists():
    rows = [
        paper("2612.10400", "Imitation learning from video", [],
              "Two-hand manipulation. " * 35 + "We evaluate on a real humanoid robot."),
        paper("2612.10401", "Humanoid manipulation", ["Song Han"], category="cs.LG"),
    ]
    papers = build_feed(rows, PEOPLE, {}, TODAY)["papers"]
    assert len(papers) == 2
    assert all("人形操作" in p["topics"] for p in papers)
