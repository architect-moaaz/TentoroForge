"""The journeys ran only on a phone (`devices["Pixel 5"]`). A flow proven at one size
says nothing about the other — a side menu becomes a bottom bar, controls hide,
lists reflow — so each journey now runs at desktop first, then mobile, and a
result says which.
"""
from __future__ import annotations

import json

from services.journey_verifier import harness
from services.journey_verifier.emitter import PLAYWRIGHT_CONFIG_TS as CONFIG


def test_desktop_is_listed_before_mobile_so_it_runs_first():
    assert CONFIG.index('name: "desktop"') < CONFIG.index('name: "mobile"')
    assert "workers: 1" in CONFIG   # one worker: projects run in listed order


def test_desktop_is_wide_and_mobile_is_the_phone_it_always_was():
    assert 'devices["Desktop Chrome"]' in CONFIG and "width: 1440, height: 900" in CONFIG
    assert 'devices["Pixel 5"]' in CONFIG


def test_the_page_sweep_stays_on_desktop_so_one_size_does_not_overwrite_the_other():
    desktop = CONFIG.split('name: "desktop"', 1)[1].split('name: "mobile"', 1)[0]
    mobile = CONFIG.split('name: "mobile"', 1)[1]

    assert "sweep.spec.ts" in desktop
    assert "sweep.spec.ts" not in mobile.split("export default", 1)[0]


def test_a_run_can_be_narrowed_without_changing_the_order():
    assert 'process.env.JOURNEY_VIEWPORTS || "desktop,mobile"' in CONFIG
    assert "ALL_VIEWPORTS.filter" in CONFIG   # filter, not sort: listed order stays


def _report(tmp_path):
    def test(title, project, status):
        return {"title": title, "tests": [{"projectName": project, "results": [
            {"status": status, "duration": 1000, "errors": [], "steps": [], "attachments": []}]}]}
    report = {"suites": [{"specs": [
        test("join-an-event · Join an event", "desktop", "passed"),
        test("join-an-event · Join an event", "mobile", "failed"),
    ]}]}
    (tmp_path / "results.json").write_text(json.dumps(report), encoding="utf-8")
    return tmp_path


def test_a_result_says_which_size_it_ran_at(tmp_path):
    result = harness._parse_results(_report(tmp_path), 10, "", "", 1)

    assert [(j.slug, j.viewport, j.status) for j in result.journeys] == [
        ("join-an-event", "desktop", "passed"),
        ("join-an-event", "mobile", "failed"),
    ]
    assert result.total == 2 and result.passed == 1 and result.failed == 1
