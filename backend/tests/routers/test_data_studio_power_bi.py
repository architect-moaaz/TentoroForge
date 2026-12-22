"""Power BI, managed from Data Studio (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md §6.2, phase 6).

AGAINST STAND-INS ONLY: Microsoft's token endpoint and the Power BI REST API are played by an httpx MockTransport that
answers as Microsoft's documentation says they do. Nothing here has met a real tenant; these tests pin what Studio
sends and how it reads the answers, not that Microsoft answers so.

The connection is tested (the app signed in, the workspace opened, nothing changed); the Tools page lists reports
and models; models chosen refresh after a new copy and not again for the same copy; a refresh that fails is told to
whoever chose it and shows in Health; a report goes on a board as a tile whose address is Power BI's secure embed.
"""
from __future__ import annotations

import json
import time
import uuid

import httpx
import pytest

from tests.routers.test_data_studio_alerts_and_health import mail  # noqa: F401 — the fixture
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

TENANT, CLIENT, WS = "11111111-2222-3333-4444-555555555555", "app-client", "ws-0001"
KEYS = {"tenant_id": TENANT, "client_id": CLIENT, "client_secret": "s3cret", "workspace_id": WS}


class PowerBI:
    """Microsoft's sign-in and the Power BI API, as documented."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.refresh_status = {"m1": "Unknown"}
        self.secret = "s3cret"
        self.in_workspace = True

    def __call__(self, req: httpx.Request) -> httpx.Response:
        body = None
        if req.content:
            try:
                body = json.loads(req.content)
            except ValueError:
                body = dict(x.split("=", 1) for x in req.content.decode().split("&"))
        self.calls.append((req.method, str(req.url), body))
        u = req.url
        if u.host == "login.microsoftonline.com":
            assert u.path == f"/{TENANT}/oauth2/v2.0/token"
            if body.get("client_secret") != self.secret:
                return httpx.Response(401, json={"error": "invalid_client", "error_description": "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: x"})
            assert body["scope"] == "https%3A%2F%2Fanalysis.windows.net%2Fpowerbi%2Fapi%2F.default"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3599, "token_type": "Bearer"})
        assert u.host == "api.powerbi.com" and req.headers["authorization"] == "Bearer tok"
        p = u.path.removeprefix("/v1.0/myorg")
        if p == "/groups":
            return httpx.Response(200, json={"value": [{"id": WS, "name": "Claims BI"}] if self.in_workspace else []})
        if p == f"/groups/{WS}/reports":
            return httpx.Response(200, json={"value": [{"id": "r1", "name": "Claims overview", "datasetId": "m1",
                                                        "webUrl": "https://app.powerbi.com/groups/ws-0001/reports/r1"}]})
        if p == f"/groups/{WS}/datasets":
            return httpx.Response(200, json={"value": [{"id": "m1", "name": "Claims model", "configuredBy": "bi@acme.example",
                                                        "isRefreshable": True},
                                                       {"id": "m2", "name": "Live model", "isRefreshable": False}]})
        if p.startswith(f"/groups/{WS}/datasets/") and p.endswith("/refreshes"):
            mid = p.split("/")[4]
            if req.method == "POST":
                assert body == {"notifyOption": "NoNotification"}
                if mid == "gone":
                    return httpx.Response(404, json={"error": {"code": "ItemNotFound"}})
                return httpx.Response(202)
            st = self.refresh_status.get(mid)
            if st is None:
                return httpx.Response(200, json={"value": []})
            row = {"requestId": "q1", "status": st, "startTime": "2026-12-22T10:00:00Z"}
            if st == "Failed":
                row["serviceExceptionJson"] = json.dumps({"errorCode": "ModelRefreshFailed_CredentialsNotSpecified",
                                                          "errorDescription": "The data source credentials are missing."})
            return httpx.Response(200, json={"value": [row]})
        return httpx.Response(404, json={"error": {"code": "NotFound"}})


@pytest.fixture
def pbi(monkeypatch):
    from services.data_studio import powerbi as P
    fake = PowerBI()
    monkeypatch.setattr(P, "_transport", httpx.MockTransport(fake))
    P.forget_tokens()
    yield fake
    P.forget_tokens()


async def _connection(org: str, keys=KEYS) -> str:
    from database import async_session
    from services.connections import store as CS
    async with async_session() as db:
        row = await CS.create(db, uuid.UUID(org), "powerbi", label="Acme Power BI", shared=True)
        await CS.set_keys(db, row, "live", keys)
        await db.commit()
        return str(row.id)


@pytest.mark.asyncio
async def test_the_connection_test_signs_in_opens_the_workspace_and_changes_nothing(pbi):
    from services.connections import checks
    from services.connections import connectors as C
    c = C.get("powerbi")
    assert c is not None and [f.name for f in c.fields] == ["tenant_id", "client_id", "client_secret", "workspace_id"]
    assert c.field("client_secret").secret and not c.actions, "its calls are Studio's, never a workflow's"
    ok = await checks.run(c, KEYS)
    assert ok["ok"] is True and ok["said"] == "Connected to “Claims BI”: 1 reports, 2 semantic models. Nothing was changed."
    assert not [m for m, *_ in pbi.calls if m == "POST" and "api.powerbi.com" in _], "a Test refreshes nothing"
    assert all(m == "GET" for m, url, _ in pbi.calls if "api.powerbi.com" in url)
    from services.data_studio import powerbi as P
    P.forget_tokens()
    pbi.secret = "other"
    bad = await checks.run(c, KEYS)
    assert bad["ok"] is False and "Invalid client secret" in bad["said"] and "Trace ID" not in bad["said"]
    pbi.secret, pbi.in_workspace = "s3cret", False
    P.forget_tokens()
    out = await checks.run(c, KEYS)
    assert out["ok"] is False and "Add it to the workspace as a Member" in out["said"]


@pytest.mark.asyncio
async def test_models_chosen_refresh_after_a_new_copy_once_and_a_failure_is_told(studio, pbi, mail, monkeypatch):
    from database import async_session
    from models.data_studio import StudioRun
    from services.data_studio import store
    from services.data_studio import tools as T
    from sqlalchemy import select

    o, m, b = studio.owner, studio.member, studio.base
    cid = await _connection(studio.org)
    page = (await o.get(f"{b}/tools")).json()
    one = page["powerbi"][0]
    assert one["workspace"]["name"] == "Claims BI" and one["reports"][0]["name"] == "Claims overview"
    assert one["models"][0]["last_refresh"]["status"] == "Running" and one["models"][1]["last_refresh"] is None
    assert one["reports"][0]["embed_url"].startswith("https://app.powerbi.com/reportEmbed?reportId=r1&groupId=ws-0001&autoAuth=true&ctid=")
    assert "not yet been tried" in page["untried"]
    assert (await m.get(f"{b}/tools")).status_code == 403
    assert (await o.put(f"{b}/tools/{cid}", json={"models": [{"id": "m1", "name": "Claims model"}]})).status_code == 200

    m0 = store.manifest(uuid.UUID(studio.org))
    await T.after_copy()                              # the copy that was there when it was chosen: nothing
    assert not [c for c in pbi.calls if c[0] == "POST" and "refreshes" in c[1]]
    newer = {**m0, "finished_at": time.time() + 5}
    monkeypatch.setattr(store, "manifest", lambda org_id: newer)
    await T.after_copy()                              # a new copy: asked once
    posts = [c for c in pbi.calls if c[0] == "POST" and "refreshes" in c[1]]
    assert len(posts) == 1 and posts[0][1].endswith(f"/groups/{WS}/datasets/m1/refreshes")
    await T.after_copy()                              # the same copy, and still refreshing: not asked again
    assert len([c for c in pbi.calls if c[0] == "POST" and "refreshes" in c[1]]) == 1
    pbi.refresh_status["m1"] = "Failed"
    await T.after_copy()
    async with async_session() as db:
        runs = (await db.execute(select(StudioRun).where(StudioRun.kind == "powerbi"))).scalars().all()
    assert [r.status for r in runs] == ["failed"] and "data source credentials are missing" in runs[0].message
    me = (await o.get("/api/auth/me")).json()["email"]
    assert [t for t, *_ in mail] == [me] and "did not refresh" in mail[0][1], "whoever chose it is told by email"
    notes = (await o.get("/api/notifications")).json()
    items = notes if isinstance(notes, list) else notes.get("notifications") or notes.get("items") or []
    assert any("did not refresh" in str(n.get("title")) for n in items)
    health = (await o.get(f"{b}/health")).json()
    assert health["tools"][0]["status"] == "failed" and health["tools"][0]["name"] == "Claims model"


@pytest.mark.asyncio
async def test_refresh_now_and_a_model_power_bi_does_not_have(studio, pbi):
    o, b = studio.owner, studio.base
    cid = await _connection(studio.org)
    ok = await o.post(f"{b}/tools/{cid}/models/m1/refresh", params={"name": "Claims model"})
    assert ok.status_code == 202 and ok.json()["status"] == "running"
    gone = await o.post(f"{b}/tools/{cid}/models/gone/refresh")
    assert gone.status_code == 502 and "no such thing" in gone.json()["detail"]
    assert (await o.post(f"{b}/tools/{uuid.uuid4()}/models/m1/refresh")).status_code == 404


@pytest.mark.asyncio
async def test_a_power_bi_report_on_a_board_is_powerbis_secure_embed(studio, pbi):
    o, b = studio.owner, studio.base
    cid = await _connection(studio.org)
    q = {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]}
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": {"tiles": [
        {"id": "t1", "kind": "report", "title": "Claims", "query": q, "w": 2, "h": 1}]}})).json()["id"]
    put = await o.post(f"{b}/tools/{cid}/to-board", json={"board_id": bid, "report_id": "r1", "title": "Claims overview"})
    assert put.status_code == 201, put.text
    ran = (await o.post(f"{b}/items/{bid}/run", json={})).json()
    tile = next(t for t in ran["tiles"] if t["kind"] == "powerbi")
    assert tile["embed_url"] == f"https://app.powerbi.com/reportEmbed?reportId=r1&groupId={WS}&autoAuth=true&ctid={TENANT}"
    assert "sign in to Power BI" in tile["how"] and "client_secret" not in json.dumps(ran) and "s3cret" not in json.dumps(ran)
    assert next(t for t in ran["tiles"] if t["kind"] == "report")["rows"] == [[4]], "the board's own tiles still run"
    # its connection removed: said on the tile
    from database import async_session
    from services.connections import store as CS
    async with async_session() as db:
        row = await CS.get(db, uuid.UUID(studio.org), uuid.UUID(cid))
        await db.delete(row)
        await db.commit()
    again = (await o.post(f"{b}/items/{bid}/run", json={})).json()
    assert next(t for t in again["tiles"] if t["kind"] == "powerbi")["error"] == "That Power BI connection was removed."
    pdf_html = __import__("services.data_studio.export", fromlist=["_tile_html"])._tile_html(
        {"kind": "powerbi", "title": "Claims overview", "w": 4})
    assert "open the board" in pdf_html
