"""App settings → Languages, through the API (2026-12-28): an organisation's
admin sets the app's languages, edits its words, downloads and uploads the
spreadsheet and starts the AI translation — each a Blueprint version, each in
the audit trail; nobody else reaches it.
"""
from __future__ import annotations

import csv
import io
import json
import uuid

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from main import app
from services import app_languages as L
from services.blueprint.service import BlueprintService

pytestmark = pytest.mark.asyncio


async def _project(org_id: str, owner_id: str, root, short: str) -> str:
    from database import async_session
    from models.project import Project
    svc = BlueprintService.create(output_dir=root / short, app_id=short, name=f"App {short}", domain="retail")
    svc.save()
    page = root / short / "app/src/app/(dashboard)/orders/page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text('export default function P() { return <div><h1>Orders</h1><p>No orders yet</p></div>; }', "utf-8")
    pid = uuid.uuid4()
    async with async_session() as db:
        db.add(Project(id=pid, short_id=short, org_id=uuid.UUID(org_id), owner_id=uuid.UUID(owner_id),
                       name=f"App {short}", output_dir=str(root / short)))
        await db.commit()
    return str(pid)


@pytest_asyncio.fixture
async def one(auth_client, org_id, tmp_path):
    L._SCANNED.clear()
    L._JOBS.clear()
    me = (await auth_client.get("/api/auth/me")).json()["id"]
    return {"id": await _project(org_id, me, tmp_path, "langone1"), "root": tmp_path / "langone1"}


async def _trail(project_id: str) -> list[str]:
    from database import async_session
    from models.audit import AuditLog
    async with async_session() as db:
        rows = (await db.execute(select(AuditLog).where(AuditLog.resource_id == project_id))).scalars().all()
    return [r.action for r in rows]


async def test_an_admin_sets_languages_and_edits_the_words(auth_client, one):
    base = f"/api/projects/{one['id']}/languages"
    r = await auth_client.get(base)
    assert r.status_code == 200, r.text
    assert r.json()["primary"] == {"tag": "en", "dir": "ltr"} and r.json()["languages"] == []

    r = await auth_client.put(base, json={"primary": "en", "others": ["ar"]})
    assert r.status_code == 200, r.text
    assert r.json()["languages"] == [{"tag": "ar", "dir": "rtl"}] and r.json()["words"]["missing"]["ar"] == 2
    assert (await auth_client.put(base, json={"primary": "Klingon", "others": []})).status_code == 400

    r = await auth_client.get(f"{base}/ar/words")
    assert r.status_code == 200 and {w["source"] for w in r.json()["rows"]} == {"Orders", "No orders yet"}
    r = await auth_client.patch(f"{base}/ar/words", json={"changes": {"Orders": "الطلبات"}})
    assert r.status_code == 200 and r.json()["saved"] == 1, r.text
    assert BlueprintService.load(output_dir=str(one["root"])).doc["product"]["words"]["ar"] == {"Orders": "الطلبات"}
    assert json.loads((one["root"] / "app/public/words/ar.json").read_text()) == {"Orders": "الطلبات"}
    assert (await auth_client.get(f"{base}/de/words")).status_code == 404

    trail = await _trail(one["id"])
    assert "app_languages.set" in trail and "app_languages.words" in trail


async def test_the_spreadsheet_round_trip(auth_client, one):
    base = f"/api/projects/{one['id']}/languages"
    await auth_client.put(base, json={"primary": "en", "others": ["fr"]})
    r = await auth_client.get(f"{base}/sheet")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert 'filename="App-langone1-words.csv"' in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8").lstrip("\ufeff"))))
    assert rows[0] == ["en", "fr", "Where it shows"]
    r = await auth_client.post(f"{base}/sheet", json={"text": "en,fr\nOrders,Commandes\n"})
    assert r.status_code == 200 and r.json()["saved"] == 1, r.text
    assert "app_languages.sheet" in await _trail(one["id"])


async def test_the_ai_translation_starts_within_the_spending_limits(auth_client, one, monkeypatch):
    base = f"/api/projects/{one['id']}/languages"
    await auth_client.put(base, json={"primary": "en", "others": ["ar"]})
    started = {}

    def start(output_dir, tag="", *, by="", **_):
        started.update(tag=tag, by=by)
        return {"state": "running", "languages": ["ar"], "words": 2}
    monkeypatch.setattr(L, "start_translation", start)
    r = await auth_client.post(f"{base}/translate", json={"language": "ar"})
    assert r.status_code == 202, r.text
    assert r.json()["job"]["words"] == 2 and started["tag"] == "ar" and started["by"]
    assert "app_languages.translate" in await _trail(one["id"])

    from services import credits

    async def refused(*a, **k):
        return ["the organisation's monthly limit is reached"]
    monkeypatch.setattr(credits, "refusal", refused)
    r = await auth_client.post(f"{base}/translate", json={"language": "ar"})
    assert r.status_code == 402 and "monthly limit" in r.json()["detail"]


async def test_only_an_admin_of_the_apps_organisation(one):
    stranger = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    r = await stranger.post("/api/auth/signup", json={"email": "lang-x@example.com", "name": "x", "password": "Testpass123"})
    stranger.headers["Authorization"] = f"Bearer {r.json()['access_token']}"
    try:
        assert (await stranger.get(f"/api/projects/{one['id']}/languages")).status_code in (403, 404)
        assert (await stranger.put(f"/api/projects/{one['id']}/languages",
                                   json={"primary": "en", "others": ["ar"]})).status_code in (403, 404)
    finally:
        await stranger.aclose()
    anonymous = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    try:
        assert (await anonymous.get(f"/api/projects/{one['id']}/languages")).status_code == 401
    finally:
        await anonymous.aclose()


async def test_a_words_reader_that_cannot_run_is_said_not_a_server_error(auth_client, one, tmp_path_factory, monkeypatch):
    """forge-v3, 2026-12-28: the image had no `typescript` for words.mjs. The reader as it is there: a copy with
    nothing installed above it. The settings still open and say why; the words, the sheet and the AI answer 503
    with the same sentence, not a 500."""
    import shutil
    alone = tmp_path_factory.mktemp("no-packages") / "words.mjs"
    shutil.copy(L._SCRIPT, alone)
    base = f"/api/projects/{one['id']}/languages"
    assert (await auth_client.put(base, json={"primary": "en", "others": ["ar"]})).status_code == 200
    L._SCANNED.clear()
    monkeypatch.setattr(L, "_SCRIPT", alone)

    r = await auth_client.get(base)
    assert r.status_code == 200, r.text
    said = r.json()["problem"]
    assert said.startswith("The app's words could not be read: the words reader did not run (") and "typescript" in said
    for method, path in (("GET", "/ar/words"), ("GET", "/sheet"), ("POST", "/translate")):
        got = await auth_client.request(method, base + path, json={"languages": ["ar"]} if method == "POST" else None)
        assert got.status_code == 503, (path, got.status_code, got.text)
        assert got.json()["detail"] == said, path
