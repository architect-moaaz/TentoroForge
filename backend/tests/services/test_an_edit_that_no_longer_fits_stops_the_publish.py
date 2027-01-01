"""An app's own edits that no longer fit stop the publish and are named.

An app carries edits of its own (`file_edit`: recorded patches) on files the
platform rewrites. A refresh wrote the platform's new copy, then retired every
edit whose text was gone and carried on, so a publish shipped the app without
them and nobody was told. Now what the whole refresh WOULD write is worked out
first (`sync_app.planned_texts`), the app's active edits are tried on it in the
order they were made (`file_edit.misfits`), and:

* an app kept by hand whose edits would not fit is not written into at all —
  the refresh raises `EditsNoLongerFit` naming each file and edit, the folder
  stays byte for byte as it was, and the publish stops before packaging;
* any other app's misfits retire as before, and the person publishing is told
  which and why.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from services.smith import file_edit
from services.smith.file_edit import EditsNoLongerFit

BACKEND = Path(__file__).resolve().parents[2]
TEMPLATES = BACKEND / "templates"
STORAGE = "src/lib/storage.ts"
STORAGE_NOW = (TEMPLATES / "runtime" / "storage.ts").read_text("utf-8")
#: A line the platform's copy once had where it now has another.
LINE_NOW = 'import { eq, sql } from "drizzle-orm";'
LINE_BEFORE = 'import { eq } from "drizzle-orm";'
STORAGE_BEFORE = STORAGE_NOW.replace(LINE_NOW, LINE_BEFORE, 1)
#: A line both copies have.
STEADY = 'import path from "path";'
FRAME = "src/components/PageSkeleton.tsx"
DATA_ROUTE = "src/app/api/data/[...path]/route.ts"
ROUTE_BEFORE = (Path(__file__).parent / "fixtures" / "data-api-route.before.ts").read_text("utf-8")
ROUTE_NOW = (TEMPLATES / "data-api-route.ts").read_text("utf-8")


def test_the_fixture_lines_are_what_the_tests_say():
    assert STORAGE_NOW.count(LINE_NOW) == 1 and LINE_BEFORE not in STORAGE_NOW
    assert STORAGE_NOW.count(STEADY) == 1
    assert ROUTE_BEFORE != ROUTE_NOW


# --------------------------------------------------------------------------- #
# An app folder
# --------------------------------------------------------------------------- #

def _app(tmp_path: Path, *, kept: bool, blueprint: bool = True) -> Path:
    """`<out>/app` with a package.json; `<out>/.forge` with a definition and, when `kept`, the kept-by-hand mark."""
    out = tmp_path / "out"
    app = out / "app"
    (app / "src").mkdir(parents=True)
    (app / "package.json").write_text('{"name":"shop"}')
    (out / ".forge").mkdir()
    if blueprint:
        (out / ".forge" / "blueprint").mkdir()
        (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps(
            {"application": {"name": "Shop"}, "security": {"authentication": "none"}}))
    if kept:
        (out / ".forge" / "kept-by-hand").write_text("kept by its own team")
    return out


def _write(out: Path, rel: str, body: str) -> None:
    f = out / "app" / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body, "utf-8")


def _edits(out: Path, *rows: tuple) -> None:
    """Active edits, in the order given: (id, path, find, replace[, kind])."""
    (out / ".forge" / "patches.json").write_text(json.dumps([
        {"id": r[0], "path": r[1], "find": r[2], "replace": r[3], "kind": r[4] if len(r) > 4 else "platform",
         "status": "active"} for r in rows], indent=1))


def _files(out: Path) -> dict[str, bytes]:
    return {f.relative_to(out).as_posix(): f.read_bytes() for f in sorted(out.rglob("*")) if f.is_file()}


def _status(out: Path) -> dict[str, str]:
    return {p["id"]: p["status"] for p in file_edit.load_patches(out)}


def _publish_refresh(out: Path):
    from services.deploy.vercel_provider import _refresh_platform_files
    return _refresh_platform_files(out / "app")


def _misfit_app(tmp_path: Path, *, kept: bool) -> Path:
    """An app whose storage module carries an edit on a line the platform has since changed, beside one that fits."""
    out = _app(tmp_path, kept=kept)
    mine = f"{LINE_BEFORE} // the app's own edit"
    _write(out, STORAGE, STORAGE_BEFORE.replace(LINE_BEFORE, mine).replace(STEADY, f"{STEADY} // kept"))
    _edits(out, ("edit-old-line", STORAGE, LINE_BEFORE, mine),
           ("edit-steady", STORAGE, STEADY, f"{STEADY} // kept"))
    return out


# --------------------------------------------------------------------------- #
# (a) kept + misfit: refused, nothing written, the edit still in force
# --------------------------------------------------------------------------- #

def test_a_kept_app_whose_edit_no_longer_fits_is_refused_and_not_written(tmp_path):
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    with pytest.raises(EditsNoLongerFit) as raised:
        _publish_refresh(out)
    assert [(m.file, m.patch) for m in raised.value.misfits] == [(STORAGE, "edit-old-line")]
    assert STORAGE in str(raised.value) and "edit-old-line" in str(raised.value)
    assert "edit-steady" not in str(raised.value)
    assert _files(out) == before, "the app folder is byte for byte as it was"
    assert _status(out) == {"edit-old-line": "active", "edit-steady": "active"}


def test_the_engine_refresh_alone_refuses_the_same(tmp_path):
    from services.smith.sync_app import refresh_engine
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    with pytest.raises(EditsNoLongerFit):
        refresh_engine(out / "app", {"security": {"authentication": "none"}})
    assert _files(out) == before


# --------------------------------------------------------------------------- #
# (b) not kept: retired as before, and said
# --------------------------------------------------------------------------- #

def test_an_app_not_kept_by_hand_retires_the_misfit_and_the_publish_says_so(tmp_path):
    from services.deploy.vercel_provider import edits_retired_event
    out = _misfit_app(tmp_path, kept=False)
    retired = _publish_refresh(out)
    assert [(m.file, m.patch) for m in retired] == [(STORAGE, "edit-old-line")]
    assert "no longer" in retired[0].reason or "changed" in retired[0].reason
    assert _status(out) == {"edit-old-line": "retired", "edit-steady": "active"}
    now = (out / "app" / STORAGE).read_text()
    assert LINE_NOW in now and f"{STEADY} // kept" in now, "the platform's new copy, with the edit that fits"
    event = edits_retired_event(retired)
    assert event is not None and "edit-old-line" in event.message and STORAGE in event.message
    assert event.data["edits_retired"][0]["patch"] == "edit-old-line"
    assert edits_retired_event([]) is None


# --------------------------------------------------------------------------- #
# (c) the platform has the fix now: a true retirement, no refusal
# --------------------------------------------------------------------------- #

def test_a_platform_edit_the_platform_now_carries_retires_without_refusing(tmp_path):
    out = _app(tmp_path, kept=True)
    _write(out, STORAGE, STORAGE_NOW)                     # the app's edit made it what the platform now ships
    _edits(out, ("edit-folded-in", STORAGE, LINE_BEFORE, LINE_NOW))
    assert file_edit.misfits(out, {STORAGE: STORAGE_NOW}) == []
    retired = _publish_refresh(out)
    assert [(m.patch, m.reason) for m in retired] == [("edit-folded-in", file_edit.PLATFORM_HAS_IT)]
    assert _status(out) == {"edit-folded-in": "retired"}
    from services.deploy.vercel_provider import edits_retired_event
    assert "now carries the same fix" in edits_retired_event(retired).message


# --------------------------------------------------------------------------- #
# (d) an edit that still fits is put back
# --------------------------------------------------------------------------- #

def test_an_edit_that_still_fits_is_put_back(tmp_path):
    out = _app(tmp_path, kept=True)
    mine = f"{STEADY} // kept"
    _write(out, STORAGE, STORAGE_BEFORE.replace(STEADY, mine))   # an older copy, with the app's edit
    _edits(out, ("edit-steady", STORAGE, STEADY, mine))
    assert _publish_refresh(out) == []
    now = (out / "app" / STORAGE).read_text()
    assert LINE_NOW in now and now.count(mine) == 1
    assert _status(out) == {"edit-steady": "active"}


# --------------------------------------------------------------------------- #
# (e) a later edit looks for text an earlier one wrote
# --------------------------------------------------------------------------- #

def test_edits_are_tried_in_order_so_one_building_on_another_is_no_misfit(tmp_path):
    out = _app(tmp_path, kept=True)
    first = f"{STEADY}\n// first edit"
    second = "// first edit, then the second"
    _write(out, STORAGE, STORAGE_BEFORE.replace(STEADY, f"{STEADY}\n{second}"))
    _edits(out, ("edit-1", STORAGE, STEADY, first), ("edit-2", STORAGE, "// first edit", second))
    assert file_edit.misfits(out, {STORAGE: STORAGE_NOW}) == []
    assert _publish_refresh(out) == []
    now = (out / "app" / STORAGE).read_text()
    assert now.count(second) == 1 and LINE_NOW in now
    assert _status(out) == {"edit-1": "active", "edit-2": "active"}
    _publish_refresh(out)                                   # and again: nothing doubled, nothing retired
    assert (out / "app" / STORAGE).read_text() == now and _status(out) == {"edit-1": "active", "edit-2": "active"}


# --------------------------------------------------------------------------- #
# (f) asked before the first write of the whole refresh, frame included
# --------------------------------------------------------------------------- #

def test_the_question_comes_before_the_first_write_of_the_publish(tmp_path):
    out = _misfit_app(tmp_path, kept=True)
    assert not (out / "app" / "vercel.json").exists() and not (out / "app" / "src/db/seed.ts").exists()
    with pytest.raises(EditsNoLongerFit):
        _publish_refresh(out)
    assert not (out / "app" / "vercel.json").exists(), "the first file the publish writes is not written"
    assert not (out / "app" / "src/db/seed.ts").exists()


def test_an_edit_on_the_frame_is_asked_about_too(tmp_path):
    out = _app(tmp_path, kept=True)
    older = "export function PageSkeleton() { return null; } // an older frame\n"
    _write(out, FRAME, older.replace("return null;", "return null; /* the app's */"))
    _edits(out, ("edit-frame", FRAME, "return null;", "return null; /* the app's */"))
    before = _files(out)
    with pytest.raises(EditsNoLongerFit) as raised:
        _publish_refresh(out)
    assert [(m.file, m.patch) for m in raised.value.misfits] == [(FRAME, "edit-frame")]
    assert _files(out) == before


# --------------------------------------------------------------------------- #
# (g) the publish itself: stopped before packaging, the row says why
# --------------------------------------------------------------------------- #

@pytest_asyncio.fixture
async def db_session(test_db):
    from database import async_session
    async with async_session() as s:
        yield s


@pytest_asyncio.fixture
async def project(db_session):
    org_id, user_id, project_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await db_session.execute(text("INSERT INTO organizations (id, name, slug) VALUES (:id, 'x', :slug)"),
                             {"id": str(org_id), "slug": f"x{org_id.hex[:8]}"})
    await db_session.execute(text("INSERT INTO platform_users (id, email, name, password_hash) "
                                  "VALUES (:id, :email, 'Test', 'x')"),
                             {"id": str(user_id), "email": f"{user_id.hex[:8]}@b.c"})
    await db_session.execute(text("INSERT INTO projects (id, org_id, owner_id, name, short_id, status) "
                                  "VALUES (:id, :org, :owner, 'Shop', :sid, 'ready')"),
                             {"id": str(project_id), "org": str(org_id), "owner": str(user_id),
                              "sid": project_id.hex[:8]})
    await db_session.commit()
    return {"id": project_id, "org_id": org_id, "short_id": project_id.hex[:8]}


def _vercel() -> AsyncMock:
    m = AsyncMock()
    m.get_or_create_project.return_value = ({"id": "prj_abc"}, True)
    m.set_env.return_value = {"created": []}
    m.list_env.return_value = []
    m.create_deployment.return_value = {"id": "dpl_xyz", "url": "shop.vercel.app"}
    m.get_deployment.return_value = {"readyState": "READY", "url": "shop.vercel.app"}
    return m


def _neon() -> AsyncMock:
    m = AsyncMock()
    m.create_project.return_value = {"project_id": "np_1", "database_url": "postgres://u:p@h/db", "branch_id": "br_1"}
    return m


async def _row(db, project_id):
    from models.deployment import Deployment
    db.expire_all()
    return (await db.execute(select(Deployment).where(Deployment.project_id == project_id)
                             .order_by(Deployment.created_at.desc()))).scalars().first()


def _snapshot(project, out: Path):
    from services.deploy.provider import DeploySnapshot
    return DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"],
                          output_dir=str(out / "app"), integrations={})


@pytest.mark.asyncio
async def test_a_vercel_publish_stops_before_packaging_and_names_the_edits(db_session, project, tmp_path):
    from services.deploy.vercel_provider import VercelDeployProvider
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    vercel, neon = _vercel(), _neon()
    events = [e async for e in VercelDeployProvider(db=db_session, vercel=vercel, neon=neon)
              .publish(_snapshot(project, out))]
    last = events[-1]
    assert last.stage == "error" and "edit-old-line" in last.message and "keeps running as it was" in last.message
    assert last.data["stage"] == "edits" and last.data["misfits"][0]["file"] == STORAGE
    assert vercel.upload_file.call_count == 0 and vercel.create_deployment.call_count == 0
    assert neon.create_project.call_count == 0
    row = await _row(db_session, project["id"])
    assert row.status == "failed" and "edit-old-line" in row.error and STORAGE in row.error
    assert _files(out) == before


@pytest.mark.asyncio
async def test_a_vercel_publish_of_an_app_not_kept_says_which_edits_it_retired(db_session, project, tmp_path,
                                                                                monkeypatch):
    from services.deploy.vercel_provider import VercelDeployProvider

    async def _smoke(url):
        return True, None
    monkeypatch.setattr("services.deploy.vercel_provider._smoke_test_db", _smoke)
    monkeypatch.setattr("services.deploy.vendor_refresh.refresh_vendor_and_deps", lambda *a, **k: None)
    out = _misfit_app(tmp_path, kept=False)
    events = [e async for e in VercelDeployProvider(db=db_session, vercel=_vercel(), neon=_neon())
              .publish(_snapshot(project, out))]
    said = [e for e in events if (e.data or {}).get("edits_retired")]
    assert len(said) == 1 and "edit-old-line" in said[0].message
    assert events[-1].stage == "done"


@pytest.mark.asyncio
async def test_an_azure_publish_stops_the_same_way(db_session, project, tmp_path):
    from services.deploy import azure_provider as ap
    from tests.deploy.test_an_app_is_published_to_the_organisations_azure import FakeAzure, _config
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    fake = FakeAzure()
    snap = _snapshot(project, out)
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=_config(), org_id=project["org_id"],
                                                      client=fake).publish(snap)]
    assert events[-1].stage == "error" and "edit-old-line" in events[-1].message
    assert fake.calls == [] and fake.archive == b"", "nothing asked of Azure, nothing packaged"
    row = await _row(db_session, project["id"])
    assert row.status == "failed" and "edit-old-line" in row.error
    assert _files(out) == before


# --------------------------------------------------------------------------- #
# (h) payments and the Data Studio door: the refusal in words
# --------------------------------------------------------------------------- #

def test_the_payments_projection_lets_the_refusal_through_and_writes_nothing(tmp_path):
    from services.payments.app_payments import project_into
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    with pytest.raises(EditsNoLongerFit):
        project_into({"security": {"authentication": "none"}}, out / "app")
    assert _files(out) == before, "no payment files written in its place"


def test_a_payments_choice_is_kept_and_the_refusal_said(tmp_path, monkeypatch):
    from services.blueprint.service import BlueprintService
    from services.payments import app_payments
    out = _misfit_app(tmp_path, kept=True)
    svc = BlueprintService.create(output_dir=out, app_id="t", name="Shop", domain="retail")
    svc.save()
    answer = app_payments.choose(svc, gateways=[], needed=False, output_dir=str(out))
    assert "edit-old-line" in answer["note"] and "saved" in answer["note"]


def test_the_data_studio_door_answers_in_words(tmp_path, monkeypatch):
    from services.data_studio import doorway
    out = _misfit_app(tmp_path, kept=False)
    monkeypatch.setattr(doorway.app_settings, "studio_key", lambda o, **k: "key")
    monkeypatch.setattr(doorway.app_settings, "write_preview_env", lambda o: None)

    def _refused(*a, **k):
        raise EditsNoLongerFit([file_edit.Misfit(STORAGE, "edit-old-line", "the file no longer holds the text")])
    monkeypatch.setattr("services.smith.sync_app.refresh_engine", _refused)
    answer = doorway.prepare(out, {})
    assert "edit-old-line" in answer["note"] and answer["changed"] == []


def test_the_data_studio_door_does_not_write_a_kept_app(tmp_path, monkeypatch):
    from services.data_studio import doorway
    out = _misfit_app(tmp_path, kept=True)
    monkeypatch.setattr(doorway.app_settings, "studio_key", lambda o, **k: "key")
    monkeypatch.setattr(doorway.app_settings, "write_preview_env", lambda o: None)
    before = _files(out)
    doorway.prepare(out, {})
    assert _files(out) == before and _status(out)["edit-old-line"] == "active"


# --------------------------------------------------------------------------- #
# (i) a sync, and a Smith turn that syncs
# --------------------------------------------------------------------------- #

def test_a_sync_of_a_kept_app_is_refused_with_nothing_written(tmp_path):
    from services.smith.sync_app import sync
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    with pytest.raises(EditsNoLongerFit):
        sync(SimpleNamespace(doc={"security": {"authentication": "none"}}), str(out / "app"))
    assert _files(out) == before


def test_the_sync_tool_and_the_turn_say_why(tmp_path, monkeypatch):
    import importlib
    from services.smith import sync_app
    from services.smith4.outcome import Outcome
    handle = importlib.import_module("services.smith4.handle")
    out = _misfit_app(tmp_path, kept=True)
    monkeypatch.setattr("services.blueprint.service.BlueprintService.load",
                        lambda **k: SimpleNamespace(doc={"security": {"authentication": "none"}}))
    said = sync_app.run(str(out))
    assert not said["applied"] and "edit-old-line" in said["reason"]
    turn = handle._in_step(str(out), -1, Outcome(status="resolved", said="Done.", touched=["x"]))
    assert turn.said.startswith("Done.") and "edit-old-line" in turn.said


# --------------------------------------------------------------------------- #
# (j) the data route as the platform changed it
# --------------------------------------------------------------------------- #

#: Spans of the route as it was that the platform's next copy changed.
CHANGED = {
    "edit-signature": ('function deniedFor(entity: string | undefined, session: { user?: { role?: unknown } } | null, '
                       'op: "read" | "write"): boolean {'),
    "edit-access": "  const access = ENTITY_ACCESS[entity];\n",
    "edit-roles": "  const roles = access[op] ?? [];",
    "edit-role-check": '  return !roles.includes(String(session.user.role ?? ""));',
    "edit-create": ('  if (deniedFor(entity, session as any, "write")) {\n    return NextResponse.json({ error: "Forbidden" }, '
                    '{ status: 403 });\n  }\n  const refusedCreate'),
    "edit-update": ('  if (deniedFor(entity, session as any, "write")) {\n    return NextResponse.json({ error: "Forbidden" }, '
                    '{ status: 403 });\n  }\n  const refusedUpdate'),
    "edit-delete": ('  if (deniedFor(entity, session as any, "write")) {\n    return NextResponse.json({ error: "Forbidden" }, '
                    '{ status: 403 });\n  }\n  const refusedDelete'),
}
#: Spans both copies have.
STEADY_SPANS = {
    "edit-read": "export async function GET(",
    "edit-update-check": '  const refusedUpdate = await appRefused(session as any, entity, "update");',
    "edit-delete-check": '  const refusedDelete = await appRefused(session as any, entity, "delete");',
}


def _mine(find: str) -> str:
    """The app's own edit of a span: a note added where the span's first line ends."""
    head, nl, rest = find.partition("\n")
    return f"{head} // the app's own{nl}{rest}"


def test_a_real_route_change_names_exactly_the_edits_it_moved(tmp_path):
    from services.smith.sync_app import refresh_engine
    for span in CHANGED.values():
        assert ROUTE_BEFORE.count(span) == 1 and span not in ROUTE_NOW
    for span in STEADY_SPANS.values():
        assert ROUTE_BEFORE.count(span) == 1 and ROUTE_NOW.count(span) == 1
    out = _app(tmp_path, kept=True, blueprint=False)
    edits = [*CHANGED.items(), *STEADY_SPANS.items()]
    route = ROUTE_BEFORE
    for _id, find in edits:
        route = route.replace(find, _mine(find), 1)
    _write(out, DATA_ROUTE, route)
    _edits(out, *[(pid, DATA_ROUTE, find, _mine(find)) for pid, find in edits])
    before = _files(out)
    with pytest.raises(EditsNoLongerFit) as raised:
        refresh_engine(out / "app", None)
    assert [m.patch for m in raised.value.misfits] == list(CHANGED)
    assert {m.file for m in raised.value.misfits} == {DATA_ROUTE}
    assert _files(out) == before
    assert set(_status(out).values()) == {"active"}
