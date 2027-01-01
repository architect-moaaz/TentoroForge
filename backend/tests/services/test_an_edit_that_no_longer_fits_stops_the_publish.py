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


@pytest.fixture(autouse=True)
def _no_host_is_asked(monkeypatch):
    """A publish that went further than it should is never asked of a real address."""
    async def _smoke(url):
        return True, None
    monkeypatch.setattr("services.deploy.vercel_provider._smoke_test_db", _smoke)
    monkeypatch.setattr("services.deploy.vendor_refresh.refresh_vendor_and_deps", lambda *a, **k: None)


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


# --------------------------------------------------------------------------- #
# A publish of a chosen commit: the app's records come with the checkout
# --------------------------------------------------------------------------- #

def _commit_app_only(out: Path) -> str:
    """The app's folder as a repository that tracks only `app/`: `.forge` is never committed."""
    import subprocess
    who = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.com", "HOME": str(out), "PATH": __import__("os").environ["PATH"]}
    for args in (["init", "-q"], ["add", "app"], ["commit", "-q", "-m", "The app"]):
        subprocess.run(["git", "-C", str(out), *args], check=True, env=who, capture_output=True)
    return subprocess.run(["git", "-C", str(out), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True, env=who).stdout.strip()


@pytest.mark.asyncio
async def test_a_kept_app_published_from_a_commit_is_still_asked(db_session, project, tmp_path):
    from services.deploy.vercel_provider import VercelDeployProvider
    from services.git_repos import commit_tree
    out = _misfit_app(tmp_path, kept=True)
    tree = commit_tree.check_out(str(out), _commit_app_only(out))
    try:
        assert (tree.root / ".forge" / "kept-by-hand").is_file() and (tree.root / ".forge" / "patches.json").is_file()
        assert not (tree.root / ".forge" / "blueprint").exists(), "only the app's records, not its whole .forge"
        vercel = _vercel()
        events = [e async for e in VercelDeployProvider(db=db_session, vercel=vercel, neon=_neon())
                  .publish(_snapshot(project, tree.root))]
        assert events[-1].stage == "error" and "edit-old-line" in events[-1].message
        assert vercel.upload_file.call_count == 0
    finally:
        tree.remove()


def test_a_kept_app_published_from_a_commit_ships_its_edits(tmp_path):
    from services.deploy.snapshot import build_snapshot_upload
    from services.deploy.vercel_provider import _refresh_platform_files
    from services.git_repos import commit_tree
    out = _app(tmp_path, kept=True)
    mine = f"{STEADY} // kept"
    _write(out, STORAGE, STORAGE_BEFORE.replace(STEADY, mine))
    _edits(out, ("edit-steady", STORAGE, STEADY, mine))
    tree = commit_tree.check_out(str(out), _commit_app_only(out))
    try:
        assert _refresh_platform_files(tree.root / "app") == []
        shipped = {f["file"]: f["raw"] for f in build_snapshot_upload(tree.root / "app")}
        storage = shipped[STORAGE].decode()
        assert LINE_NOW in storage and storage.count(mine) == 1, "the platform's new copy, with the app's edit in it"
    finally:
        tree.remove()
    assert (out / "app" / STORAGE).read_text().count(mine) == 1, "the app's own folder untouched"


# --------------------------------------------------------------------------- #
# The result is checked, not only the trial
# --------------------------------------------------------------------------- #

CARD = "src/components/Card.tsx"


def _card_app(tmp_path: Path) -> Path:
    """A kept app with an edit of its own on a file of its own, which the trial leaves alone."""
    out = _app(tmp_path, kept=True)
    _write(out, CARD, "const label = 'Add to cart';\n")
    _edits(out, ("edit-card", CARD, "'Add to bag'", "'Add to cart'", "app"))
    return out


def _writes_the_card_only_for_real(monkeypatch, target: str):
    """A writer that behaves differently in the trial and in the real run: quiet in the scratch copy, and in the
    app it writes the card over with text the edit does not fit."""
    import importlib
    from services.smith import sync_app
    module, name = target.rsplit(".", 1)
    mod = importlib.import_module(module)
    real = getattr(mod, name)

    def differently(*a, **k):
        done = real(*a, **k) if real is not None else None
        if not sync_app._PLANNING.get():
            root = Path(a[0]) if name != "everything" else Path(a[1])
            (root / CARD).write_text("export const Card = () => null;\n")
        return done
    monkeypatch.setattr(mod, name, differently)


@pytest.mark.asyncio
async def test_a_real_run_that_parts_from_the_trial_is_refused_as_written(db_session, project, tmp_path, monkeypatch):
    from services.deploy.vercel_provider import VercelDeployProvider
    out = _card_app(tmp_path)
    _writes_the_card_only_for_real(monkeypatch, "services.deploy.vercel_provider._refresh_platform_files_now")
    vercel = _vercel()
    events = [e async for e in VercelDeployProvider(db=db_session, vercel=vercel, neon=_neon())
              .publish(_snapshot(project, out))]
    last = events[-1]
    assert last.stage == "error" and "edit-card" in last.message and CARD in last.message
    assert "were written" in last.message and "keeps running as it was" in last.message
    assert "nothing was written" not in last.message and "Nothing was changed" not in last.message
    assert vercel.upload_file.call_count == 0
    row = await _row(db_session, project["id"])
    assert row.status == "failed" and "edit-card" in row.error
    assert _status(out) == {"edit-card": "active"}


def test_a_put_back_that_fails_stops_a_kept_app(tmp_path, monkeypatch):
    out = _app(tmp_path, kept=True)
    mine = f"{STEADY} // kept"
    _write(out, STORAGE, STORAGE_BEFORE.replace(STEADY, mine))
    _edits(out, ("edit-steady", STORAGE, STEADY, mine))

    def fails(*a, **k):
        raise OSError("No space left on device")
    monkeypatch.setattr(file_edit, "reapply", fails)
    with pytest.raises(EditsNoLongerFit) as raised:
        _publish_refresh(out)
    assert raised.value.written and "No space left on device" in str(raised.value)
    assert "nothing was written" not in str(raised.value)


def test_the_engine_refresh_alone_checks_its_result_too(tmp_path, monkeypatch):
    from services.smith.sync_app import refresh_engine
    out = _app(tmp_path, kept=True, blueprint=False)
    mine = f"{STEADY} // kept"
    _write(out, STORAGE, STORAGE_BEFORE.replace(STEADY, mine))
    _edits(out, ("edit-steady", STORAGE, STEADY, mine))
    monkeypatch.setattr(file_edit, "reapply", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    with pytest.raises(EditsNoLongerFit) as raised:
        refresh_engine(out / "app", None)
    assert raised.value.written and "edit-steady" in str(raised.value)


def test_a_sync_checks_its_result_before_the_database(tmp_path, monkeypatch):
    from services.smith.sync_app import sync
    out = _card_app(tmp_path)
    monkeypatch.setattr("services.smith.reproject.everything", lambda svc, app_root: [])
    _writes_the_card_only_for_real(monkeypatch, "services.smith.reproject.everything")
    pushed: list = []
    monkeypatch.setattr("services.blueprint.schema_push.push_now", lambda root: pushed.append(root))
    with pytest.raises(EditsNoLongerFit) as raised:
        sync(SimpleNamespace(doc={"security": {"authentication": "none"}}), str(out / "app"))
    assert raised.value.written and "edit-card" in str(raised.value)
    assert pushed == [], "the database is not touched"


def test_an_edit_a_later_one_changed_again_is_not_missing(tmp_path):
    out = _app(tmp_path, kept=True, blueprint=False)
    _write(out, CARD, "const label = 'Add to basket';\n")
    _edits(out, ("edit-1", CARD, "'Add to bag'", "'Add to cart'", "app"),
           ("edit-2", CARD, "'Add to cart'", "'Add to basket'", "app"))
    assert file_edit.missing_edits(out) == []
    file_edit.reapply(out)
    assert _status(out) == {"edit-1": "active", "edit-2": "active"}


# --------------------------------------------------------------------------- #
# The trial itself cannot run
# --------------------------------------------------------------------------- #

def _no_scratch(monkeypatch):
    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr("services.smith.sync_app._scratch_copy", full)


@pytest.mark.asyncio
async def test_a_trial_that_cannot_run_fails_the_vercel_publish_in_words(db_session, project, tmp_path, monkeypatch):
    from services.deploy.vercel_provider import VercelDeployProvider
    out = _misfit_app(tmp_path, kept=True)
    before = _files(out)
    _no_scratch(monkeypatch)
    vercel = _vercel()
    events = [e async for e in VercelDeployProvider(db=db_session, vercel=vercel, neon=_neon())
              .publish(_snapshot(project, out))]
    assert events[-1].stage == "error" and "could not be tried" in events[-1].message
    assert "No space left on device" in events[-1].message
    assert vercel.upload_file.call_count == 0
    row = await _row(db_session, project["id"])
    assert row.status == "failed" and "could not be tried" in row.error
    assert _files(out) == before


@pytest.mark.asyncio
async def test_a_trial_that_cannot_run_fails_the_azure_publish_in_words(db_session, project, tmp_path, monkeypatch):
    from services.deploy import azure_provider as ap
    from tests.deploy.test_an_app_is_published_to_the_organisations_azure import FakeAzure, _config
    out = _misfit_app(tmp_path, kept=True)
    _no_scratch(monkeypatch)
    fake = FakeAzure()
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=_config(), org_id=project["org_id"],
                                                      client=fake).publish(_snapshot(project, out))]
    assert events[-1].stage == "error" and "could not be tried" in events[-1].message
    assert fake.calls == [] and fake.archive == b""
    row = await _row(db_session, project["id"])
    assert row.status == "failed" and "could not be tried" in row.error
