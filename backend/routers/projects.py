"""Project CRUD, file browsing, conversations, and version history endpoints."""
import re

import shutil
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from auth import get_current_user
from database import get_db
from models.auth import PlatformUser
from models.org import OrgMember, OrgMemberRole, InviteStatus
from services.org_access import require_org_member
from models.project import (
    Project,
    ProjectStatus,
    Conversation,
    AgentJob,
    Version,
)
from schemas.project import (
    AppDoor,
    ProjectCreate,
    ProjectUpdate,
    ProjectResponse,
    ConversationResponse,
    AgentJobResponse,
    VersionResponse,
)
from services.project_service import (
    create_project, copy_project, get_project_with_auth, reconcile_ready_status,
)
from preview import start_preview, stop_preview, get_preview_port, health_check
from services.features import feature_gate

router = APIRouter(tags=["projects"])


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: The one membership check (`services.org_access`), so a blocked or removed
#: organisation refuses its projects' routes too.
_require_org_member = require_org_member


# ===========================================================================
# Project CRUD
# ===========================================================================

@router.post("/api/orgs/{org_id}/projects", response_model=ProjectResponse, status_code=201)
async def create_project_endpoint(
    org_id: uuid.UUID,
    req: ProjectCreate,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await _require_org_member(org_id, user, db)
    project = await create_project(
        org_id=org_id,
        owner_id=user.id,
        name=req.name,
        description=req.description,
        db=db,
        mobile_target=req.mobile_target,
    )
    await db.commit()
    await db.refresh(project)
    return project


@router.get("/api/orgs/{org_id}/projects", response_model=list[ProjectResponse])
async def list_projects(
    org_id: uuid.UUID,
    status: str | None = None,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    member = await _require_org_member(org_id, user, db)
    q = select(Project).where(
        Project.org_id == org_id,
        Project.status != ProjectStatus.archived,
    )
    if status:
        q = q.where(Project.status == status)
    q = q.order_by(Project.updated_at.desc())
    projects = list((await db.execute(q)).scalars().all())
    # EVERY APP IS SHOWN, ONLY SOME OPEN: one for another department is listed
    # by name, without its id, addresses or ports (`app_access.handle`).
    from services import app_access as aa
    got = await aa.decisions(db, org_id, user, member, projects)
    out = []
    for p in projects:
        d = got[p.id]
        row = ProjectResponse.model_validate(p)
        row.access = AppDoor(can_open=d.allowed, reason=d.reason, request=d.request)
        if not d.allowed:
            row.id, row.short_id, row.preview_port, row.db_port = aa.handle(p.id), "", None, None
        out.append(row)
    return out


@router.get("/api/projects/{project_id}", response_model=ProjectResponse)
async def get_project(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    # A build that passed but whose SSE handler died still becomes ready here,
    # so Publish reflects the app that was actually built.
    return await reconcile_ready_status(project, db)


@router.put("/api/projects/{project_id}", response_model=ProjectResponse)
async def update_project(
    project_id: uuid.UUID,
    req: ProjectUpdate,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    # A NEW NAME DOES NOT OPEN THE DOOR: who an app is for is read from its
    # name, so renaming "HR Portal" to "Portal" would have opened it to all.
    from services import app_access as aa
    before = (await aa.OrgRules.load(db, project.org_id, [project.id])).policy(project)
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    await aa.keep_closed(db, project, before, user)
    await db.commit()
    await db.refresh(project)
    return project


@router.delete("/api/projects/{project_id}", status_code=204)
async def delete_project(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)

    # THE ONE TEARDOWN (`services.teardown`): the preview, the folder and the
    # rows as before — and the app's database on the apps server and its Neon
    # projects, which a delete used to leave behind, nameless.
    from services.teardown import remove_project
    await remove_project(db, project)


@router.post("/api/projects/{project_id}/copy", response_model=ProjectResponse, status_code=201)
async def copy_project_endpoint(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    source = await get_project_with_auth(project_id, user, db)
    project = await copy_project(source=source, db=db)
    await db.commit()
    await db.refresh(project)
    return project


# ===========================================================================
# File browsing
# ===========================================================================

@router.get("/api/projects/{project_id}/files", dependencies=[Depends(feature_gate("code_view"))])
async def list_project_files(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    project_dir = Path(project.output_dir) if project.output_dir else None
    if not project_dir or not project_dir.exists():
        return {"project_id": str(project.id), "files": []}

    files = []
    skip_dirs = {"node_modules", ".next", ".git", "__pycache__", ".forge-jit", ".forge-check", ".forge-drafts"}
    for path in sorted(project_dir.rglob("*")):
        if path.is_file() and not any(part in skip_dirs for part in path.parts):
            rel = str(path.relative_to(project_dir))
            files.append(rel)
    return {"project_id": str(project.id), "files": files}


@router.get("/api/projects/{project_id}/file", dependencies=[Depends(feature_gate("code_view"))])
async def read_project_file(
    project_id: uuid.UUID,
    path: str = Query(...),
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    project_dir = Path(project.output_dir) if project.output_dir else None
    if not project_dir:
        raise HTTPException(status_code=404, detail="Project directory not found")

    file_path = project_dir / path
    if not file_path.resolve().is_relative_to(project_dir.resolve()):
        raise HTTPException(status_code=400, detail="Invalid path")
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="File not found")

    content = file_path.read_text(errors="replace")
    return {"path": path, "content": content}


@router.get("/api/projects/{project_id}/download", dependencies=[Depends(feature_gate("code_export"))])
async def download_project(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    project_dir = Path(project.output_dir) if project.output_dir else None
    if not project_dir or not project_dir.exists():
        raise HTTPException(status_code=404, detail="Project directory not found")

    # WHAT A DOWNLOAD CARRIES (`services.deploy.self_host`): the source, never built
    # output or the editor's scratch, and NO SETTINGS FILE but the example —
    # `.env.local` held the local database, the app's own keys and the
    # organisation's integration keys, and went out in every zip (2026-12-03).
    # And the files to run it yourself (Docker Compose, Kubernetes), made fresh
    # from the application, in its `deploy/` folder.
    from services.deploy import self_host
    buf = BytesIO(self_host.zip_bytes(project_dir, slug=project.short_id, app_name=project.name))
    buf.seek(0)
    return StreamingResponse(
        buf,
        media_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={project.short_id}.zip"},
    )


# ===========================================================================
# Conversations
# ===========================================================================

@router.get("/api/projects/{project_id}/conversations", response_model=list[ConversationResponse])
async def list_conversations(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    result = await db.execute(
        select(Conversation)
        .where(Conversation.project_id == project.id)
        # Order by the monotonic insertion key (seq); created_at is the shared
        # transaction timestamp and can't order rows written together. COALESCE
        # keeps any pre-migration rows (seq NULL) roughly in place via created_at.
        .order_by(Conversation.seq.asc().nullslast(), Conversation.created_at.asc())
    )
    rows = result.scalars().all()
    # Control-signal messages ([APPROVE_PLAN], [SELECT_TEMPLATE:x], …) are hidden
    # in the LIVE chat but were persisted as user rows; on reload they resurfaced
    # as raw text bubbles, making the restored transcript look different/broken.
    # Filter them out of the restored history (they carry no display value).
    return [c for c in rows if not _is_control_signal(getattr(c, "content", ""))]


_SIGNAL_NAMES = frozenset({
    "APPROVE_DISCOVERY", "APPROVE_PLAN", "APPROVE", "SELECT_TEMPLATE",
    "REJECT_PLAN", "ADJUST_PLAN", "BEGIN_QUEST", "START_BUILD",
    "GENERATION_PROFILE", "SELECT_PROFILE", "APPLY_FIX", "SEED_DATA",
    "VALIDATE_REPAIR", "DONE",
})
# Matches "[SIGNAL]", "[SIGNAL:arg]", AND the JSON-payload forms the UI actually
# sends — "[APPROVE_DISCOVERY] {\"mode\":\"fast\"}", "[SELECT_TEMPLATE:id] {...}".
# The OLD check required the string to END with "]", so every JSON-payload signal
# slipped through and rendered as a raw bubble on reload (verified live).
_SIGNAL_RE = re.compile(r"^\[([A-Z_]+)(?::[^\]]*)?\]\s*(\{.*\})?\s*$", re.DOTALL)


def _is_control_signal(content: str) -> bool:
    """A machine control token the user never typed (mirrors the frontend's
    live `isSignal` skip in ChatPanel). These must not render as chat bubbles."""
    m = _SIGNAL_RE.match((content or "").strip())
    return bool(m) and m.group(1) in _SIGNAL_NAMES


# ===========================================================================
# Versions
# ===========================================================================

@router.get("/api/projects/{project_id}/versions", response_model=list[VersionResponse])
async def list_versions(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Build history — every commit in the app's git repo, augmented
    with any metadata already sitting on a matching Version row
    (agent_job_id, files_changed).

    Reconcile-on-read: only the initial full generation writes a Version
    row directly. Every subsequent edit (Smith, refine, page/rule
    editors, seams) creates a real git commit but never touched this
    table — so the sidebar used to freeze on "Initial generation". This
    endpoint now backfills any commit missing from the DB so the view
    always reflects git truth.
    """
    from datetime import datetime as _dt
    from services.git_service import git_log

    project = await get_project_with_auth(project_id, user, db)

    # 1. Existing rows keyed by commit_hash.
    result = await db.execute(
        select(Version)
        .where(Version.project_id == project.id)
        .order_by(Version.created_at.desc())
    )
    rows = list(result.scalars().all())
    by_hash: dict[str, Version] = {
        r.commit_hash: r for r in rows if r.commit_hash
    }

    # 2. Read git log (source of truth). Skip if the project has no
    #    output_dir yet — nothing to reconcile against.
    if project.output_dir:
        try:
            entries = await git_log(project.output_dir, limit=50)
        except Exception:
            entries = []

        # 3. Insert a Version for every commit we don't already have.
        new_rows: list[Version] = []
        for e in entries:
            h = e.get("hash")
            if not h or h in by_hash:
                continue
            try:
                # git log emits ISO 8601 with a space separator; normalize.
                dt = _dt.fromisoformat(str(e.get("date")).replace(" ", "T", 1))
            except Exception:
                dt = None
            v = Version(
                project_id=project.id,
                commit_hash=h,
                message=str(e.get("message") or "")[:2000],
            )
            if dt is not None:
                v.created_at = dt
            db.add(v)
            new_rows.append(v)
            by_hash[h] = v
        if new_rows:
            try:
                await db.commit()
                for v in new_rows:
                    await db.refresh(v)
            except Exception:
                await db.rollback()

        # 4. Rebuild the return list, ordered by git history (newest first),
        #    then append any DB-only rows (e.g. rows whose commit was garbage-
        #    collected) at the end.
        ordered: list[Version] = []
        used: set[uuid.UUID] = set()
        for e in entries:
            h = e.get("hash")
            if h and h in by_hash:
                v = by_hash[h]
                ordered.append(v)
                used.add(v.id)
        for r in rows:
            if r.id not in used:
                ordered.append(r)
        return ordered

    return rows


# ===========================================================================
# Preview
# ===========================================================================

def _serve_url(project: Project) -> str:
    """The preview at its own origin, which is what a frame loads
    (`services/preview_origin.py`)."""
    from services import preview_origin
    return preview_origin.origin() + preview_serve_path(project)


def preview_serve_path(project: Project) -> str:
    """Where a browser reaches this project's preview.

    The dev server is registered under the short id and started with
    ``NEXT_BASE_PATH`` set to this prefix, so every page and asset URL it emits
    begins here, and the proxy in ``routers.preview_proxy`` looks the server
    up by the same id. A client that composes the prefix itself has to know
    both facts — the Workspace composed ``/preview/<route>`` from the
    project's UUID, which no route serves — so the endpoints say it instead.
    """
    return f"/api/projects/{project.short_id}/preview/serve"


def preview_app_dir(project: Project) -> Path | None:
    """The directory ``next dev`` runs in, or None when there is no app yet.

    The Blueprint engine projects the application into ``<output_dir>/app``
    (``blueprint_generate``'s ``app_root``); the row's ``output_dir`` is the
    project root holding it beside the Blueprint, contracts and compose files.
    Earlier generators wrote the app at that root. Whichever holds the
    package.json is the application — starting ``next dev`` at the root of a
    Blueprint project ran ``npm install`` in a directory with nothing to
    install and then waited thirty seconds for a server that never came.
    """
    if not project.output_dir:
        return None
    root = Path(project.output_dir)
    for candidate in (root / "app", root):
        if (candidate / "package.json").is_file():
            return candidate
    return None


@router.post("/api/projects/{project_id}/preview/start")
async def preview_start(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    if not project.output_dir or not Path(project.output_dir).exists():
        raise HTTPException(status_code=404, detail="Project directory not found")
    app_dir = preview_app_dir(project)
    if app_dir is None:
        raise HTTPException(
            status_code=404,
            detail="No application to preview yet — nothing has been built "
                   "into this project.",
        )
    # Its failures reach Smith's inbox (services/app_reporting).
    from services.app_reporting import wire as _wire_reporting
    try:
        _wire_reporting(app_dir, getattr(project, "id", None))
    except OSError:
        pass
    from services import dev_servers
    try:
        port = await start_preview(project.short_id, str(app_dir))
        project.preview_port = port
        await db.commit()
        return {"port": port, "servePath": preview_serve_path(project), "serveUrl": _serve_url(project)}
    except dev_servers.SlotUnavailable as e:
        # The machine had no room for it: busy, not broken, and the next open tries again.
        raise HTTPException(status_code=503, detail=f"The machine is busy right now; try the Preview again in a minute ({e}).")
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/projects/{project_id}/preview/stop")
async def preview_stop(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    stopped = stop_preview(project.short_id)
    if stopped:
        project.preview_port = None
        await db.commit()
    return {"stopped": stopped}


@router.get("/api/projects/{project_id}/preview/status")
async def preview_status(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    project = await get_project_with_auth(project_id, user, db)
    port = get_preview_port(project.short_id)
    return {
        "running": port is not None,
        "port": port,
        "servePath": preview_serve_path(project),
        "serveUrl": _serve_url(project),
    }


@router.get("/api/projects/{project_id}/preview/health")
async def preview_health(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Health check for a project's preview server."""
    project = await get_project_with_auth(project_id, user, db)
    result = await health_check(project.short_id)
    return result


# ===========================================================================
# Blueprint — manual rebuild
# ===========================================================================

@router.post("/api/projects/{project_id}/rebuild-blueprint")
async def rebuild_blueprint(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Force-rebuild the app's ``BLUEPRINT.md``.

    Returns ``{written, path, byte_size}``. Callers use this after
    external edits (e.g. someone hand-edited a schema file) to bring
    the blueprint back into agreement with what's actually on disk.
    """
    project = await get_project_with_auth(project_id, user, db)
    if not project.output_dir:
        raise HTTPException(status_code=400, detail="project has no output_dir")
    if not Path(project.output_dir).is_dir():
        raise HTTPException(
            status_code=404,
            detail=f"output_dir missing: {project.output_dir}",
        )

    from services.blueprint_writer import write_blueprint_safe
    result = write_blueprint_safe(
        project.output_dir,
        source="manual",
        summary=f"Manual rebuild by user {user.email or user.id}",
    )
    return result


@router.get("/api/projects/{project_id}/blueprint-drift")
async def blueprint_drift(
    project_id: uuid.UUID,
    user: PlatformUser = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Report whether the on-disk ``BLUEPRINT.md`` matches what a fresh
    rebuild would produce.

    A ``stale: true`` result means someone edited a schema / contract /
    workflow outside the four wire-in seams — the blueprint is behind
    reality. Callers use this to prompt the user to click "Rebuild
    Blueprint" (or automate the rebuild themselves).

    Returns the full drift report from
    :func:`services.blueprint_drift.check_drift`.
    """
    project = await get_project_with_auth(project_id, user, db)
    if not project.output_dir:
        raise HTTPException(status_code=400, detail="project has no output_dir")
    if not Path(project.output_dir).is_dir():
        raise HTTPException(
            status_code=404,
            detail=f"output_dir missing: {project.output_dir}",
        )

    from services.blueprint_drift import check_drift
    return check_drift(project.output_dir)
