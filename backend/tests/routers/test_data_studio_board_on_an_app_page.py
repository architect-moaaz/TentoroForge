"""A Data Studio board on an app page (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md §4.4, phase 5).

The claims app as a real Blueprint on disk (phase 2's fixture). A board is put on its coded Desk page with the editor's
own ops; the app says who is signed in, signed with its own Data Studio key exactly as `lib/studio-embed.ts` does
(checked by running that file); each person sees the rows the app's door gives them — never every row, even an
organisation owner — and a board set to the same numbers shows its owner's. A forged, old or other placement's
signature opens nothing; a placement turned off stops at once.
"""
from __future__ import annotations

import subprocess
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import ASGITransport, AsyncClient

from main import app as api
from tests.routers.test_data_studio_runs_the_apps_charts import app  # noqa: F401 — the fixture
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

FOUNDATION = Path(__file__).resolve().parents[2] / "templates" / "app-foundation" / "src"
BOARD = {"tiles": [{"id": "t1", "kind": "report", "title": "Claims by status", "w": 4, "h": 2, "query": {
    "from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "dimensions": [{"field": "status"}]}}]}


def _frame() -> AsyncClient:
    """The browser inside the app's page: no Forge sign-in."""
    return AsyncClient(transport=ASGITransport(app=api), base_url="http://test")


@pytest.fixture
def by_person(monkeypatch):
    """Each app says what each person may read: the app-only person claim k3; the owner k1; nobody else has an account."""
    from services.data_studio import door, slices
    seen = []

    async def fake_door(db, project, side, *, op, email, entity, **k):
        seen.append(email)
        ids = {"app-person@example.com": ["k3"]}.get(email.lower())
        if ids is None and "studio-member" not in email:
            ids = ["k1"]
        if entity != "claims":
            return {"ids": ["c1", "c2", "c3"], "complete": True}
        return {"ids": ids, "complete": True} if ids is not None else {"error": "no_account", "status": 403}
    monkeypatch.setattr(door, "call", fake_door)
    slices.forget()
    return seen


async def _place(app, page="PAGE-001", body=BOARD):  # noqa: F811
    o, b = app.owner, app.base
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Claims desk", "body": body})).json()["id"]
    r = await o.post(f"{b}/items/{bid}/embeds", json={"app": "ab12", "page_id": page})
    assert r.status_code == 201, r.text
    return bid, r.json()


async def _open(c, embed, token):
    return await c.get(f"/api/studio-embeds/{embed}/open", params={"t": token})


async def _grant(c, embed, token):
    r = await _open(c, embed, token)
    assert r.status_code == 303, r.text
    return parse_qs(urlparse(r.headers["location"]).fragment)["g"][0]


@pytest.mark.asyncio
async def test_a_board_goes_on_a_coded_page_with_its_frame_files(app, by_person):  # noqa: F811
    from services.react_editor import service
    bid, out = await _place(app)
    assert out["placed"]["in_code"] is True and out["snippet"] == f'<StudioBoard embed="{out["id"]}" title="Claims desk" />'
    code = service.load_blueprint(app.project).doc["pageCode"][0]["view"]
    assert f'embed="{out["id"]}"' in code and "@/components/StudioBoard" in code
    for rel in ("src/lib/studio-embed.ts", "src/app/api/forge/studio/embed/[id]/route.ts", "src/components/StudioBoard.tsx"):
        assert (Path(app.where) / "app" / rel).is_file(), f"{rel} is in the app's Preview at once"
    assert sorted(out["files"]) == sorted(["src/lib/studio-embed.ts", "src/app/api/forge/studio/embed/[id]/route.ts",
                                           "src/components/StudioBoard.tsx"])
    listed = (await app.owner.get(f"{app.base}/items/{bid}/embeds")).json()
    assert [e["id"] for e in listed] == [out["id"]] and listed[0]["on"] and listed[0]["app"] == "ab12"
    # only boards; only those who may edit the board and create in Studio
    rid = (await app.owner.post(f"{app.base}/items", json={"kind": "report", "name": "r", "body": {"query": BOARD["tiles"][0]["query"]}})).json()["id"]
    assert (await app.owner.post(f"{app.base}/items/{rid}/embeds", json={"app": "ab12"})).status_code == 422
    assert (await app.member.post(f"{app.base}/items/{bid}/embeds", json={"app": "ab12"})).status_code in (403, 404)
    assert (await app.owner.post(f"{app.base}/items/{bid}/embeds", json={"app": "zz99"})).status_code == 404
    # a page laid out automatically is said, and the line is given
    _, auto = await _place(app, page="PAGE-002")
    assert auto["placed"]["in_code"] is False and "laid out automatically" in auto["placed"]["says"]
    from services.data_studio import items as I
    assert {"embed_made", "embed_off"} <= I.AUDITED


def test_the_frame_files_reach_the_app():
    from services.smith import sync_app
    for rel in ("src/lib/studio-embed.ts", "src/app/api/forge/studio/embed/[id]/route.ts", "src/components/StudioBoard.tsx"):
        assert rel in sync_app.MCP_FILES and (FOUNDATION.parent / rel).is_file(), rel
    route = (FOUNDATION / "app/api/forge/studio/embed/[id]/route.ts").read_text()
    assert "await auth()" in route and "FORGE_STUDIO_KEY" in route and "Sign in to see this board." in route
    from services.blueprint import platform_routes as P
    assert any(r.route == "/api/forge/studio" and r.subtree for r in P.PUBLIC), "the frame's route is reachable signed out, to say 'sign in'"


def test_the_apps_signature_is_read_as_the_app_writes_it():
    """lib/studio-embed.ts run as it is, and its signature read by Studio."""
    from services.data_studio import embeds as E
    embed = str(uuid.uuid4())
    out = subprocess.run(["node", "--input-type=module", "-e",
                          f"import {{ signEmbed }} from {str(FOUNDATION / 'lib/studio-embed.ts')!r};"
                          f"console.log(signEmbed('k3y', {embed!r}, ' Someone@Example.com ', 1700000000000));"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    token = out.stdout.strip()
    assert token == E.app_signature("k3y", embed, "someone@example.com", 1700000000 + 300)
    assert E.read_app_signature("k3y", embed, token, now=1700000000) == "someone@example.com"
    for bad, why in ((lambda: E.read_app_signature("other", embed, token, now=1700000000), "not made by its app"),
                     (lambda: E.read_app_signature("k3y", str(uuid.uuid4()), token, now=1700000000), "not made by its app"),
                     (lambda: E.read_app_signature("k3y", embed, token, now=1700000301), "old"),
                     (lambda: E.read_app_signature("k3y", embed, token, now=1700000000 - 1000), "too long"),
                     (lambda: E.read_app_signature("k3y", embed, "v1.x.y", now=1700000000), "not right")):
        with pytest.raises(E.Refused, match=why):
            bad()


@pytest.mark.asyncio
async def test_each_person_signed_in_to_the_app_sees_their_own_rows(app, by_person):  # noqa: F811
    import config
    from services import app_settings
    from services.data_studio import embeds as E

    bid, out = await _place(app)
    embed = out["id"]
    key = app_settings.studio_key(app.where)
    exp = int(time.time()) + 300
    async with _frame() as f:
        r = await _open(f, embed, E.app_signature(key, embed, "App-Person@example.com", exp))
        assert r.status_code == 303 and r.headers["location"].startswith(f"{config.FORGE_PUBLIC_URL}/e/{embed}#g=")
        assert "App-Person" not in r.headers["location"].split("#")[0], "who it is travels only after the #"
        assert "X-Frame-Options" not in r.headers and "frame-ancestors *" in r.headers.get("content-security-policy", ""), \
            "the app's page may frame it"
        g = parse_qs(urlparse(r.headers["location"]).fragment)["g"][0]
        got = (await f.post(f"/api/studio-embeds/{embed}/run", json={"grant": g})).json()
        assert got["who"] == "app-person@example.com" and got["tiles"][0]["rows"] == [["Open", 1]], "claim k3 only"
        assert got["rows_mode"] == "own"
        # the organisation's owner, signed in to the app, sees what the app gives them — not every row
        me = (await app.owner.get("/api/auth/me")).json()["email"]
        g_owner = await _grant(f, embed, E.app_signature(key, embed, me, exp))
        mine = (await f.post(f"/api/studio-embeds/{embed}/run", json={"grant": g_owner})).json()
        assert mine["tiles"][0]["rows"] == [["Settled", 1]], "claim k1 only: the app's signature raises nobody"
        # someone with no account in the app sees none of its rows, and is told
        g_none = await _grant(f, embed, E.app_signature(key, embed, "studio-member@example.com", exp))
        none = (await f.post(f"/api/studio-embeds/{embed}/run", json={"grant": g_none})).json()
        assert none["tiles"][0]["rows"] == [] and any("no account" in n for n in none["notes"])
        # forged, another placement's, or a grant made up: nothing
        forged = await _open(f, embed, E.app_signature("not-the-key", embed, "a@b.co", exp))
        assert forged.status_code == 403 and "not made by its app" in forged.text and "X-Frame-Options" not in forged.headers
        other = (await _place(app))[1]["id"]
        assert (await _open(f, other, E.app_signature(key, embed, "a@b.co", exp))).status_code == 403
        assert (await f.post(f"/api/studio-embeds/{other}/run", json={"grant": g})).status_code == 403
        assert (await f.post(f"/api/studio-embeds/{embed}/run", json={"grant": "g1.x.1.y"})).status_code == 403
        # turned off: stops at once, even for a frame already open
        assert (await app.owner.delete(f"{app.base}/embeds/{embed}")).status_code == 204
        off = await f.post(f"/api/studio-embeds/{embed}/run", json={"grant": g})
        assert off.status_code == 403 and "taken off" in off.json()["detail"]
    listed = (await app.owner.get(f"{app.base}/items/{bid}/embeds")).json()
    gone = next(e for e in listed if e["id"] == embed)
    assert gone["on"] is False and gone["opens"] == 3


@pytest.mark.asyncio
async def test_a_board_of_the_same_numbers_shows_everyone_its_owners_rows(app, by_person):  # noqa: F811
    from services import app_settings
    from services.data_studio import embeds as E
    _, out = await _place(app, body={**BOARD, "rows": "same"})
    key = app_settings.studio_key(app.where)
    async with _frame() as f:
        g = await _grant(f, out["id"], E.app_signature(key, out["id"], "app-person@example.com", int(time.time()) + 300))
        got = (await f.post(f"/api/studio-embeds/{out['id']}/run", json={"grant": g})).json()
    assert got["rows_mode"] == "same" and sorted(got["tiles"][0]["rows"]) == [["Open", 1], ["Settled", 3]]
