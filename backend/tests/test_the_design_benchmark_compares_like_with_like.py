"""The design benchmark compares like with like (2026-12-04).

The 2026-12-03 Claimsdesk A/B built its baseline, then ran out of credit; every
earlier measurement lived in a session scratchpad. `scripts/design_bench` makes
it a repo tool: fixed briefs, each build's own spend read from the usage
ledger, every page judged again by one critic, and the two sides compared.
These tests hold what the comparison must not get wrong — no model is called.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.design_bench import build, common, compare, judge


def test_the_briefs_are_fixed_and_named_once():
    every = common.briefs()
    ids = [b["id"] for b in every]
    assert len(ids) == len(set(ids)) >= 3
    assert all(b["brief"] and b["app_name"] and b["why"] for b in every)
    assert [b["id"] for b in common.briefs(["stay"])] == ["stay"]
    with pytest.raises(SystemExit, match="no such brief"):
        common.briefs(["nope"])


def test_a_label_can_name_a_directory_and_a_ledger_project():
    assert common.check_label("base-3e330674") == "base-3e330674"
    for bad in ("", "Base", "a/b", "a b", "-x"):
        with pytest.raises(SystemExit):
            common.check_label(bad)
    run = common.run_dir(Path("/r"), "new-x", "stay")
    assert run == Path("/r/new-x/bench-new-x-stay")       # unique per label and brief


def test_a_builds_spend_is_its_own_projects_rows_in_its_own_time():
    rows = [
        {"project": "bench-a-stay", "ts": 100, "agent": "page_layouts:compose", "est_cost_usd": 2.0},
        {"project": "bench-a-stay", "ts": 150, "agent": "observer:pages", "est_cost_usd": 1.0, "sdk_cost_usd": 1.5},
        {"project": "bench-a-stay", "ts": 50, "agent": "data_model", "est_cost_usd": 9.0},     # before it started
        {"project": "bench-b-stay", "ts": 120, "agent": "data_model", "est_cost_usd": 9.0},    # another run
    ]
    got = common.spend_of(rows, "bench-a-stay", since=90, until=200)
    assert got == {"usd": 3.5, "calls": 2, "by_stage": {"page_layouts": 2.0, "observer": 1.5}}


def test_a_brief_answered_with_a_question_did_not_build():
    assert build.outcome({"report": {"completed": []}, "state": "PREVIEW"}) == "built"
    assert build.outcome({"status": "asked"}) == "asked"
    assert build.outcome(None) == "did not build"


def test_a_run_that_exists_is_never_built_over(tmp_path):
    out = common.run_dir(tmp_path, "base-x", "stay")
    out.mkdir(parents=True)
    with pytest.raises(SystemExit, match="already exists"):
        build.build_one(common.briefs(["stay"])[0], "base-x", tmp_path, 1.0)


def test_a_page_that_could_not_be_looked_at_is_counted_not_dropped(tmp_path, monkeypatch):
    from services.blueprint import page_look, references
    from services.blueprint import service as bp_service

    doc = {"pages": [{"id": "PAGE-001", "name": "Queue"}, {"id": "PAGE-002", "name": "Claim"},
                     {"id": "PAGE-003", "name": "Unwritten"}],
           "pageCode": [{"page": "PAGE-001", "view": "v1", "load": ""}, {"page": "PAGE-002", "view": "v2"}],
           "componentKit": {"parts": [{"name": "A"}, {"name": "B"}]}}

    class Loaded:
        pass
    loaded = Loaded()
    loaded.doc = doc
    monkeypatch.setattr(bp_service.BlueprintService, "load", classmethod(lambda cls, **kw: loaded))
    monkeypatch.setattr(references, "paths", lambda _d: [])

    def render(doc, page, app_root, load, view, out_dir, parts=None, stress=False):
        if page["id"] == "PAGE-002":
            raise RuntimeError("Could not resolve node:crypto")
        return {"shots": {"desktop": out_dir / "desktop.png"}, "errors": [],
                "measured": ["desktop: text at 2.1:1 contrast"]}
    monkeypatch.setattr(page_look, "render", render)
    monkeypatch.setattr(page_look, "judge", lambda *a, **k: ({"score": 8, "verdict": "pass", "issues": [
        {"severity": "high", "where": "table", "problem": "accent on every row", "fix": "once"}]}, None))

    result = judge.judge_run(tmp_path, critic=object())
    s = result["summary"]
    assert (s["pages"], s["written"], s["scored"], s["unlooked"]) == (3, 2, 1, 1)
    assert s["median"] == 8 and s["high_issues"] == 1 and s["kit_parts"] == 2
    # a measured fault outranks the score, as in the build (`page_look.look_at`)
    queue = next(r for r in result["pages"] if r["page"] == "PAGE-001")
    assert queue["verdict"] == "revise" and s["passing"] == 0 and s["measured_faults"] == 1
    assert queue["issues"] == [{"severity": "high", "where": "table", "problem": "accent on every row", "fix": "once"}]
    assert "node:crypto" in next(r for r in result["pages"] if r["page"] == "PAGE-002")["error"]


def _fake_run(root: Path, label: str, brief: str, *, median=None, minutes=40.0, usd=20.0, judged=True,
              status="built") -> Path:
    run = common.run_dir(root, label, brief)
    (run / "judged" / "PAGE-001").mkdir(parents=True)
    shot = run / "judged" / "PAGE-001" / "desktop.png"
    from PIL import Image
    Image.new("RGB", (1280, 900), (240, 240, 235)).save(shot)
    (run / "bench.json").write_text(json.dumps({"brief": brief, "status": status, "minutes": minutes,
                                                "spend": {"usd": usd}, "checkout": {"commit": label[-4:]}}))
    if judged:
        (run / "judged.json").write_text(json.dumps({
            "summary": {"median": median, "passing": 1, "unlooked": 0, "high_issues": 2, "written": 1},
            "pages": [{"page": "PAGE-001", "name": "Queue <1>", "score": median, "verdict": "revise",
                       "issues": [{"severity": "high", "problem": "one count drawn twice"}],
                       "measured": [], "shots": {"desktop": str(shot)}}]}))
    return run


def test_the_comparison_says_which_way_is_better():
    got = {r["key"]: r for r in compare.rows({"median": 5.0, "unlooked": 2, "usd": 22.78, "kit_parts": 9},
                                             {"median": 7.0, "unlooked": 0, "usd": 30.0, "kit_parts": 12})}
    assert got["median"]["delta"] == 2.0 and got["median"]["verdict"] == "better"
    assert got["unlooked"]["verdict"] == "better"
    assert got["usd"]["verdict"] == "worse"
    assert got["kit_parts"]["verdict"] is None            # a count to read, not to win
    assert got["mean"]["delta"] is None                   # missing on both sides


def test_the_comparison_page_shows_both_sides_and_what_never_built(tmp_path):
    _fake_run(tmp_path, "base-aaaa", "claimsdesk", median=5.0)
    _fake_run(tmp_path, "new-bbbb", "claimsdesk", median=7.0, usd=25.0)
    _fake_run(tmp_path, "base-aaaa", "stay", judged=False, status="crashed")
    assert compare.main(["base-aaaa", "new-bbbb", "--root", str(tmp_path)]) == 0
    page = (tmp_path / "compare-base-aaaa-vs-new-bbbb.html").read_text()
    assert page.count("<img") == 2
    # the pictures travel inside the page — a file preview shows nothing it would have to fetch
    assert page.count('src="data:image/jpeg;base64,') == 2
    assert 'href="base-aaaa/bench-base-aaaa-claimsdesk/judged/PAGE-001/desktop.png"' in page   # full size, relative
    assert "Queue &lt;1&gt;" in page                       # names are escaped
    assert "one count drawn twice" in page
    assert "the build crashed" in page and "Not built under this label" in page
    assert "+2" in page and "aaaa" in page and "bbbb" in page
    text = compare.text_table("claimsdesk", compare.numbers(compare.side(tmp_path, "base-aaaa")["claimsdesk"]),
                              compare.numbers(compare.side(tmp_path, "new-bbbb")["claimsdesk"]))
    assert "Median score" in text and "↑ better" in text and "↓ worse" in text
