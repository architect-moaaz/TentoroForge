"""The apps' own charts, run from Data Studio (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md part 2).

A real Blueprint on disk, written through the React editor's own widget service; the Studio copy is the stand-in
claims app's. A chart reads as a Studio report and back; what an app can't run is refused in words; an agreed Term is
written in as its conditions, remembered, and brought up to date only when someone presses Update; a report is put on
a coded page with the editor's own ops.
"""
from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest
import pytest_asyncio

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture
from tests.test_data_studio_answers_from_the_apps_data import _doc

VIEW = ('"use client";\nimport type { load } from "./load";\ntype Props = NonNullable<Awaited<ReturnType<typeof load>>>;\n'
        'export default function View({ open }: Props) {\n  return (\n    <div className="p-6">\n      <h1>Claims</h1>\n    </div>\n  );\n}\n')
LOAD = ('import { count, type PageContext } from "@/sdk/server";\nexport async function load(ctx: PageContext) {\n'
        '  return {\n    open: await count("Claim", { status: "Open" }),\n  };\n}\n')
OPEN = {"definition": "A claim still being worked", "record": "ab12.claims", "where": [{"field": "status", "op": "is", "value": "Open"}]}


def _app(tmp_path, monkeypatch):
    """The claims app as a real Blueprint: a coded Desk page, a page laid out automatically, one chart."""
    from services.blueprint.service import BlueprintService
    from services.react_editor import service, widgets

    svc = BlueprintService.create(output_dir=tmp_path, app_id="ab12", name="Claimsdesk", domain="claims")
    # the stand-in app's design, with the ids a Blueprint gives its records
    svc.doc["data"] = json.loads(json.dumps(_doc()["data"]).replace('"E1"', '"ENTITY-001"').replace('"E2"', '"ENTITY-002"'))
    svc.doc["pages"] = [{"id": "PAGE-001", "name": "Desk", "route": "/", "purpose": "Overview."},
                        {"id": "PAGE-002", "name": "Carriers", "route": "/carriers", "purpose": "Every carrier."}]
    svc.doc["pageCode"] = [{"page": "PAGE-001", "load": LOAD, "view": VIEW}]
    svc.save()
    (tmp_path / "app/src/app/_root").mkdir(parents=True)
    (tmp_path / "app/package.json").write_text("{}")
    monkeypatch.setattr(service, "_check", lambda *a: [])
    project = service.locate(tmp_path)
    w = widgets.create(project, "PAGE-001", {"label": "Settled by carrier", "kind": "chart", "entity": "Claim",
                                             "measures": [{"aggregation": "count"}], "dimensions": [{"field": "carrierId"}],
                                             "filter": {"status": "Settled"}, "mark": "bar"})["widget"]
    return project, w


@pytest_asyncio.fixture
async def app(studio, tmp_path, monkeypatch):
    """The studio fixture, with its stand-in claims app now a real app on disk."""
    from routers import data_studio_app_charts as RA
    from services.data_studio import catalogue as C
    from services.data_studio import org as O

    from main import app as api
    where = tmp_path / "claimsapp"
    project, w = _app(where, monkeypatch)
    proj = SimpleNamespace(short_id="ab12", name="Claimsdesk", output_dir=str(where), id=uuid.uuid4())

    async def apps_catalogue(db, o):
        return C.build([("ab12", "Claimsdesk", str(where), O._blueprint(str(where)))]), [proj]

    async def one(db, org_id, short_id):
        if short_id != "ab12":
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="There is no such app in this organisation.")
        return proj
    monkeypatch.setattr(O, "apps_catalogue", apps_catalogue)
    monkeypatch.setattr(RA, "_project", one)
    gate = RA.router.dependencies[0].dependency
    api.dependency_overrides[gate] = lambda: None
    try:
        yield SimpleNamespace(**vars(studio), project=project, widget=w, base_charts=f"{studio.base}/app-charts",
                              where=str(where))
    finally:
        api.dependency_overrides.pop(gate, None)


def _doc_now(project):
    from services.react_editor import service
    return service.load_blueprint(project).doc


# ── converting ─────────────────────────────────────────────────────────────

def test_a_chart_reads_as_a_report_and_a_report_as_a_chart(tmp_path, monkeypatch):
    from services.data_studio import app_charts as AC
    from services.data_studio import catalogue as C
    from services.data_studio import query as Q

    project, w = _app(tmp_path, monkeypatch)
    doc = _doc_now(project)
    cat = C.build([("ab12", "Claimsdesk", str(tmp_path), doc)])
    row = next(x for x in doc["widgets"] if x["id"] == w["id"])
    rep = AC.to_report(cat, "ab12", doc, row)
    assert rep["from"] == {"record": "ab12.claims"} and rep["where"] == [{"field": "status", "op": "is", "value": "Settled"}]
    assert rep["measures"][0]["aggregation"] == "count" and rep["dimensions"] == [{"field": "carrierId", "bucket": None}]
    assert rep["show"] == "bar"
    # a link means its name in Studio and the record itself in the app: such a condition is said, not converted
    linked = {**row, "dataSource": {**row["dataSource"], "filter": {"carrierId": "c1"}}}
    with pytest.raises(AC.NotForAnApp, match="linked to one particular carrier"):
        AC.to_report(cat, "ab12", doc, linked)
    with pytest.raises(AC.NotForAnApp, match="by their carrier"):
        AC.to_spec(cat, doc, {**rep, "where": [{"field": "carrierId", "op": "is", "value": "Maersk Line"}]}, label="x")
    empty = AC.to_spec(cat, doc, {**rep, "where": [{"field": "carrierId", "op": "empty"}]}, label="x")
    assert empty["where"] == [{"field": "carrierId", "op": "empty"}], "“is empty” means the same on both sides"

    report = Q.check(cat, {"from": {"record": "ab12.claims"},
                           "measures": [{"key": "paid", "aggregation": "median", "field": "approvedPayoutAmount"}],
                           "where": [{"field": "approvedPayoutAmount", "op": "gt", "value": 100},
                                     {"field": "claimNumber", "op": "contains", "value": "CL"}],
                           "period": {"field": "dateFiled", "window": "last_90_days"}, "dimensions": [{"field": "status"}],
                           "show": "donut"}).q
    spec = AC.to_spec(cat, doc, report, label="Typical payout")
    assert spec["measures"][0]["aggregation"] == "median" and spec["mark"] == "donut"
    assert spec["where"] == [{"field": "approvedPayoutAmount", "op": "gt", "value": 100},
                             {"field": "claimNumber", "op": "contains", "value": "CL"}]
    assert spec["window"] == "last_90_days" and spec["timeField"] == "dateFiled" and spec["studio"]["query"] == report

    fixed = Q.check(cat, {"from": {"record": "ab12.claims"}, "measures": [{"aggregation": "count"}],
                          "period": {"field": "dateFiled", "range": {"from": "2026-01-01", "to": "2026-02-01"}}}).q
    s2 = AC.to_spec(cat, doc, fixed, label="January")
    assert s2["kind"] == "metric" and s2["where"] == [{"field": "dateFiled", "op": "gte", "value": "2026-01-01"},
                                                     {"field": "dateFiled", "op": "lt", "value": "2026-02-01"}]


def test_what_an_app_chart_cannot_run_is_said_with_what_to_do_instead(tmp_path, monkeypatch):
    from services.data_studio import app_charts as AC
    from services.data_studio import catalogue as C

    project, _ = _app(tmp_path, monkeypatch)
    doc = _doc_now(project)
    cat = C.build([("ab12", "Claimsdesk", str(tmp_path), doc)])
    base = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]}
    cases = [
        ({**base, "calcs": [{"key": "c1", "label": "Double", "expression": "[approvedPayoutAmount] * 2"}],
          "measures": [{"key": "s", "aggregation": "sum", "field": "c1"}]}, "calculation"),
        ({**base, "period": {"field": "dateFiled", "window": "this_month"}, "compare": "previous_period"}, "compares"),
        ({**base, "measures": [{"key": "n", "aggregation": "count", "as": "share"}], "dimensions": [{"field": "status"}]}, "share"),
        ({**base, "columns": ["claimNumber"], "measures": []}, "list of records"),
    ]
    for q, words in cases:
        with pytest.raises(AC.NotForAnApp, match=words):
            AC.to_spec(cat, doc, q, label="x")
    # a rate, and a number with its own conditions beside another number
    cat.terms = {"claims": {"name": "Claims", "record": "ab12.claims", "measure": {"aggregation": "count"}, "where": []},
                 "settled": {"name": "Settled", "record": "ab12.claims", "measure": {"aggregation": "count"},
                             "where": [{"field": "status", "op": "is", "value": "Settled"}]},
                 "rate": {"name": "Rate", "record": "ab12.claims", "rate": {"top": "Settled", "bottom": "Claims"}}}
    with pytest.raises(AC.NotForAnApp, match="rate"):
        AC.to_spec(cat, doc, {**base, "measures": [{"key": "r", "term": "Rate"}]}, label="x")
    with pytest.raises(AC.NotForAnApp, match="one set of conditions"):
        AC.to_spec(cat, doc, {**base, "measures": [{"key": "s", "term": "Settled"}, {"key": "n", "aggregation": "count"}]}, label="x")
    # alone, a number's own conditions become the chart's
    alone = AC.to_spec(cat, doc, {**base, "measures": [{"key": "s", "term": "Settled"}]}, label="x")
    assert alone["where"] == [{"field": "status", "op": "is", "value": "Settled"}]
    assert alone["studio"]["terms"] == [{"name": "Settled", "version": 1}]


# ── through the routes ─────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_the_list_shows_each_chart_drawn_from_the_copy_with_where_it_is_live(app):
    o, m = app.owner, app.member
    r = await o.get(app.base_charts)
    assert r.status_code == 200, r.text
    [a] = r.json()["apps"]
    assert a["short_id"] == "ab12" and a["live"]["test"] is None and a["live"]["production"] is None
    [ch] = a["charts"]
    assert ch["label"] == "Settled by carrier" and ch["page"]["name"] == "Desk" and ch["by_studio"] is False
    assert ch["report"]["from"] == {"record": "ab12.claims"}
    assert {p["name"]: p["coded"] for p in a["pages"]} == {"Desk": True, "Carriers": False}
    # every member sees the charts; drawn on the rows they may see (the member reads k1, k2: carrier c1)
    drawn = (await m.post(f"{app.base}/query", json={"query": ch["report"]})).json()
    assert drawn["rows"] == [["Maersk Line", 2]]
    everyone = (await o.post(f"{app.base}/query", json={"query": ch["report"]})).json()
    assert sorted(everyone["rows"]) == [["DB Schenker", 1], ["Maersk Line", 2]]
    assert (await m.get(app.base_charts)).json()["can_change"] is False


@pytest.mark.asyncio
async def test_a_chart_is_changed_in_the_builder_and_saved_through_the_editor(app):
    o, b = app.owner, app.base_charts
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}],
         "dimensions": [{"field": "status"}], "where": [{"field": "approvedPayoutAmount", "op": "gte", "value": 500}], "show": "bar"}
    chk = await o.post(f"{b}/ab12/{app.widget['id']}/check", json={"query": q})
    assert chk.json()["ok"] is True and sorted(chk.json()["answer"]["rows"]) == [["Settled", 3500.0]]
    saved = await o.put(f"{b}/ab12/{app.widget['id']}", json={"query": q, "label": "Paid by status"})
    assert saved.status_code == 200, saved.text
    w = next(x for x in _doc_now(app.project)["widgets"] if x["id"] == app.widget["id"])
    assert w["label"] == "Paid by status" and w["dataSource"]["where"] == [{"field": "approvedPayoutAmount", "op": "gte", "value": 500}]
    assert w["dataSource"]["measures"][0]["aggregation"] == "sum" and w["dataSource"].get("filter") in ({}, None)
    sdk = (app.project.app_root / "src/sdk/widgets.ts").read_text()
    assert '"op": "gte"' in sdk, "the app's typed handle carries the new conditions"
    listed = (await o.get(b)).json()["apps"][0]["charts"][0]
    assert listed["by_studio"] is True and listed["not_on_test"] is True
    # what the app can't run is refused before anything is written
    bad = await o.put(f"{b}/ab12/{app.widget['id']}", json={"query": {**q, "measures": [{"key": "n", "aggregation": "count", "as": "share"}]}})
    assert bad.status_code == 422 and "share" in bad.json()["detail"]
    other = await o.put(f"{b}/ab12/{app.widget['id']}", json={"query": {**q, "from": {"record": "zz99.things"}}})
    assert other.status_code == 422 and "board" in other.json()["detail"]


@pytest.mark.asyncio
async def test_a_term_is_written_in_and_brought_up_to_date_only_on_update(app):
    o, b = app.owner, app.base_charts
    t = (await o.post(f"{app.base}/items", json={"kind": "term", "name": "Open claim", "body": OPEN})).json()
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "where": [{"term": "Open claim"}]}
    assert (await o.put(f"{b}/ab12/{app.widget['id']}", json={"query": q})).status_code == 200
    w = next(x for x in _doc_now(app.project)["widgets"] if x["id"] == app.widget["id"])
    assert w["dataSource"]["where"] == [{"field": "status", "op": "is", "value": "Open"}]
    assert w["studio"]["terms"] == [{"name": "Open claim", "version": 1}]
    # the term changes and is agreed: the app keeps the old meaning, and the chart says so
    await o.put(f"{app.base}/items/{t['id']}", json={"body": {**OPEN, "where": [{"field": "status", "op": "in", "value": ["Open", "Settled"]}]}})
    await o.post(f"{app.base}/terms/{t['id']}/accept")
    ch = (await o.get(b)).json()["apps"][0]["charts"][0]
    assert ch["older_terms"] == [{"name": "Open claim", "was": 1, "now": 2}] and ch["terms"] == ["Open claim"]
    assert next(x for x in _doc_now(app.project)["widgets"] if x["id"] == app.widget["id"])["dataSource"]["where"] == \
        [{"field": "status", "op": "is", "value": "Open"}]
    up = await o.put(f"{b}/ab12/{app.widget['id']}", json={})
    assert up.status_code == 200, up.text
    w = next(x for x in _doc_now(app.project)["widgets"] if x["id"] == app.widget["id"])
    assert w["dataSource"]["where"] == [{"field": "status", "op": "in", "value": ["Open", "Settled"]}]
    assert w["studio"]["terms"] == [{"name": "Open claim", "version": 2}]
    assert (await o.get(b)).json()["apps"][0]["charts"][0]["older_terms"] == []


@pytest.mark.asyncio
async def test_a_report_is_put_on_a_coded_page_and_on_a_laid_out_one(app):
    from services.react_editor import service
    o, m, b = app.owner, app.member, app.base_charts
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "show": "number"}
    put = await o.post(f"{b}/ab12", json={"page_id": "PAGE-001", "query": q, "label": "All claims"})
    assert put.status_code == 200, put.text
    key = put.json()["widget"]["key"]
    assert put.json()["placed"]["in_code"] is True
    page = service.open_page(app.project, "PAGE-001", annotate=False)
    assert f"await runWidget(widgets.{key})" in page["source"]["load"]
    assert f"<WidgetView widget={{widgets.{key}}} data={{{key}}} />" in page["source"]["view"]
    laid = await o.post(f"{b}/ab12", json={"page_id": "PAGE-002", "query": q, "label": "All claims again"})
    assert laid.status_code == 200 and laid.json()["placed"]["in_code"] is False
    # placing needs Studio creator rights: a member of an org whose creators are admins can't
    assert (await m.post(f"{b}/ab12", json={"page_id": "PAGE-001", "query": q, "label": "x"})).status_code == 403
    assert (await o.post(f"{b}/zz99", json={"page_id": "PAGE-001", "query": q, "label": "x"})).status_code == 404
    from services.data_studio import items as I
    assert {"app_chart_changed", "app_chart_placed"} <= I.AUDITED


def test_the_app_runs_studios_conditions_median_and_periods_itself():
    """The shipped data-engine.ts, on a fake db that evaluates what it asks for."""
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    out = subprocess.run(["bash", str(root / "templates/runtime/__tests__/run-studio-conditions-tests.sh")],
                         capture_output=True, text=True)
    assert out.returncode == 0, out.stdout[-1500:] + out.stderr[-1500:]
    assert "All studio conditions in the app tests passed." in out.stdout
