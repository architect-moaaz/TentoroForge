"""Every page is looked at under worst-case data as well as the kind sample rows.

Why (2026-12-01): pages were looked at with eight tidy sample rows, so what real records do to a
page never reached the reviewer. Rendered under crowded data, a real built page (torob2's Admin
Customers, 1280px and 390px) scrolled sideways: unbroken emails ran past the card and the status
badge was pushed off the row; it had passed with the kind rows. Now a look also renders the page
with forty worst-case records (from the catalogue of emilkowalski/skills `break-ui`, MIT) and with
none, and the browser itself proves two faults: the page scrolling sideways, and "undefined",
"NaN" or "[object Object]" printed on screen.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from services.blueprint import page_look

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "static" / "jit-samples.mjs"

ENTITIES = [
    {"name": "Customer", "account": True, "fields": [
        {"name": "id", "type": "string"}, {"name": "fullName", "type": "string", "required": True},
        {"name": "email", "type": "string", "required": True}, {"name": "notes", "type": "text", "required": False},
        {"name": "balance", "type": "decimal"}, {"name": "status", "type": "string", "enumValues": ["Active", "Suspended"]},
        {"name": "country", "type": "string", "examples": ["India", "United Kingdom of Great Britain", "Peru"]},
        {"name": "rating", "type": "integer", "min": 1, "max": 5}]},
    {"name": "Order", "fields": [
        {"name": "id", "type": "string"}, {"name": "title", "type": "string"}, {"name": "customerId", "type": "string"},
        {"name": "quantity", "type": "integer"}, {"name": "createdAt", "type": "datetime"}]},
]


def _node(script: str):
    out = subprocess.run(["node", "--input-type=module", "-e",
                          f"import * as m from {json.dumps(str(SAMPLES))};\nconst ents = {json.dumps(ENTITIES)};\n{script}"],
                         capture_output=True, text=True, check=True).stdout
    return json.loads(out)


# --- the data ------------------------------------------------------------------------------------------------

def test_crowded_data_brings_what_real_records_do_and_stays_data_the_app_could_hold():
    rows = _node("console.log(JSON.stringify(m.crowdedRows(ents, {})));")
    customers, orders = rows["Customer"], rows["Order"]
    assert len(customers) == len(orders) == 40
    names = [c["fullName"] for c in customers]
    assert names[0] == "Aleksandra Wiśniewska-Kowalczyk" and "J" in names and "王秀英" in names
    assert len(set(names)) == 40, "a name is a different person in every row"
    assert customers[0]["email"] == "bartholomew.fitzgerald@northwind-industries-holdings.example.com"
    assert {c["balance"] for c in customers[:4]} == {12345678.9, 0, 1284, 999999.99}
    # what a page could never be shown stays valid: ids, links, statuses, ranges, a category's own words
    assert [c["id"] for c in customers[:2]] == ["sample-customer-1", "sample-customer-2"]
    assert all(o["customerId"].startswith("sample-customer-") for o in orders)
    assert {c["status"] for c in customers} == {"Active", "Suspended"}
    assert {c["rating"] for c in customers} <= {1, 5}
    assert {c["country"] for c in customers} == {"United Kingdom of Great Britain"}
    # only what may be missing is missing
    assert any(c["notes"] is None for c in customers)
    assert all(c["fullName"] and c["email"] for c in customers)


def test_no_records_keeps_the_person_signed_in():
    rows = _node("const t = {Customer: [m.sampleRow(ents[0], 0, ents)], Order: [m.sampleRow(ents[1], 0, ents)]};"
                 "console.log(JSON.stringify(m.emptyRows(ents, t)));")
    assert len(rows["Customer"]) == 1 and rows["Order"] == []


def test_only_a_look_build_carries_the_worst_case_and_the_document_picks_it():
    editor = _node("console.log(JSON.stringify(m.sampleServer(ents, ['admin'])));")
    look = _node("console.log(JSON.stringify(m.sampleServer(ents, ['admin'], { stress: true })));")
    assert "DATASETS" not in editor, "the editor's own builds are unchanged"
    assert "DATASETS" in look and "__forgeSamples" in look
    html = page_look.frame_html("css", "vendor()", "page()", samples="crowded")
    assert html.index('window.__forgeSamples="crowded"') < html.index("<script>page()</script>"), \
        "the dataset is chosen before the page's own script runs"
    assert "__forgeSamples" not in page_look.frame_html("css", "vendor()", "page()")


def test_a_look_build_asks_the_bundler_for_the_worst_case(monkeypatch, tmp_path):
    from services.react_editor import jit
    from services.react_editor.service import Project

    sent = {}
    monkeypatch.setattr(jit, "vendor", lambda project: {"specifiers": [], "candidates": "", "js": ""})
    monkeypatch.setattr(jit, "_require_toolchain", lambda project: None)
    monkeypatch.setattr(jit, "_run", lambda project, payload, timeout: sent.update(payload) or {"js": "", "css": ""})
    (tmp_path / "app").mkdir()
    doc = {"data": {"entities": [{"id": "E1", "name": "Customer", "fields": [{"name": "notes", "type": "text", "required": False}]}]}}
    jit.bundle_source(Project(root=tmp_path, app_root=tmp_path / "app"), doc, {"id": "P1", "route": "/c"}, "v", "l", stress=True)
    assert sent["stress"] is True
    notes = sent["entities"][0]["fields"][0]
    assert notes.get("required") is False, "the bundler is told which fields may be missing"


# --- which shots, and when -----------------------------------------------------------------------------------

@pytest.mark.parametrize("pattern,route,empty", [
    ("entity_list", "/customers", True), ("dashboard", "/", True),
    ("record_workspace", "/customers/[id]", False), ("form", "/customers/new", False),
    ("wizard", "/checkout", False), ("auth", "/login", False),
])
def test_a_page_with_an_empty_state_is_also_shown_with_no_records(pattern, route, empty):
    shots = page_look.stress_shots({"pattern": pattern, "route": route})
    assert {"crowded-desktop", "crowded-mobile"} <= set(shots)
    assert ("empty-desktop" in shots) is empty


@pytest.mark.parametrize("change,drawing,stressed", [
    ("", None, True),
    ("make the header blue", None, False),
    ("", {"exact": True, "images": ["d.png"]}, False),
])
def test_a_new_page_is_stressed_a_change_and_a_reproduced_drawing_are_not(monkeypatch, tmp_path, change, drawing, stressed):
    seen = {}

    def fake_render(*a, **k):
        seen.update(k)
        return {"shots": {"desktop": "d.png"}, "errors": []}
    monkeypatch.setattr(page_look, "render", fake_render)
    monkeypatch.setattr(page_look, "judge", lambda *a, **k: ({"verdict": "pass", "score": 9}, (None, 0)))
    monkeypatch.setattr(page_look, "drawing_viewports", lambda d: dict(page_look.VIEWPORTS))
    page_look.look_at({}, {"id": "P1"}, tmp_path / "app", "l", "v", object(), change=change, drawing=drawing)
    assert seen["stress"] is stressed


def test_the_reviewer_is_told_what_the_worst_case_shots_are(tmp_path):
    class Critic:
        accepts_images = True

        def __call__(self, *, system, user, schema, images=()):
            self.user, self.images = user, list(images)
            return json.dumps({"score": 8, "verdict": "pass", "strengths": [], "issues": []})

    critic = Critic()
    look = {"shots": {"desktop": "d.png", "mobile": "m.png", "crowded-desktop": "cd.png", "crowded-mobile": "cm.png"},
            "errors": [], "viewports": {"desktop": (1280, 900), "mobile": (390, 844),
                                        "crowded-desktop": (1280, 900), "crowded-mobile": (390, 844)}}
    page_look.judge({"pages": []}, {"id": "P1", "name": "Customers"}, look, critic)
    assert critic.images == ["d.png", "m.png", "cd.png", "cm.png"]
    assert "DATA THAT IS NOT KIND" in critic.user and "crowded-mobile" in critic.user
    assert "never truncated" in critic.user


# --- what the browser proves ---------------------------------------------------------------------------------

def test_a_finding_names_the_screen_and_says_what_to_do():
    found = page_look.page_facts({"wide": 540, "width": 390, "printed": ["undefined"]}, "crowded-mobile (390px, with crowded data)")
    assert found[0].startswith("crowded-mobile (390px, with crowded data): the page is 540px wide on a 390px screen")
    assert "min-w-0" in found[0]
    assert "“undefined”" in found[1] and "dash" in found[1]
    assert page_look.page_facts({"wide": 0, "width": 390, "printed": []}, "mobile") == []


def _chromium():
    try:
        from playwright.sync_api import sync_playwright
        pw = sync_playwright().start()
        try:
            return pw, pw.chromium.launch(headless=True)
        except Exception:  # noqa: BLE001 — no browser on this machine
            pw.stop()
    except Exception:  # noqa: BLE001
        pass
    return None, None


def test_the_browser_proves_a_page_wider_than_its_screen_and_a_value_printed_as_text():
    pw, browser = _chromium()
    if browser is None:
        pytest.skip("no Chromium here")
    try:
        tab = browser.new_page(viewport={"width": 390, "height": 844})
        tab.set_content('<body style="margin:0"><div style="display:flex"><span>name</span>'
                        '<span style="white-space:nowrap">bartholomew.fitzgerald@northwind-industries-holdings.example.com'
                        '</span></div><p>Balance: NaN</p><p>Role: undefined</p></body>')
        broken = tab.evaluate(page_look._PAGE_FACTS)
        tab.set_content('<body style="margin:0"><div style="display:flex"><span style="min-width:0;overflow-wrap:anywhere">'
                        'bartholomew.fitzgerald@northwind-industries-holdings.example.com</span></div>'
                        '<div style="overflow-x:auto"><table style="width:900px"><tr><td>wide table</td></tr></table></div>'
                        '<p>An undefinedness of scope is fine.</p></body>')
        held = tab.evaluate(page_look._PAGE_FACTS)
    finally:
        browser.close()
        pw.stop()
    assert broken["wide"] > 390 and sorted(broken["printed"]) == ["NaN", "undefined"]
    assert held == {"width": 390, "wide": 0, "printed": []}, "a table scrolling inside its own box is not the page scrolling"
