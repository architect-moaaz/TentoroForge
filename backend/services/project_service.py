"""Project lifecycle service — create, retrieve, authorize."""

import os
import re
import shutil
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.auth import PlatformUser
from models.org import OrgMember, OrgMemberRole, InviteStatus
from models.project import Project, ProjectStatus, _generate_short_id

#: Where a project's application lives.
#:
#: REDIRECTABLE, because the test suite creates projects and this pointed at
#: the developer's real one. Every run left eight to ten empty git repos in
#: `output/` beside the actual applications — 300 of them, 23MB, indistinguish-
#: able from a project someone had started and abandoned. Nothing cleaned them
#: up because nothing knew they were test output.
#:
#: Read from the environment at import, the same way `DATABASE_URL` is, so the
#: isolation lives in `tests/conftest.py` with the rest of it rather than in a
#: fixture each test has to remember.
OUTPUT_BASE = Path(os.environ.get("FORGE_OUTPUT_BASE")
                   or Path(__file__).parent.parent.parent / "output")
OUTPUT_BASE.mkdir(parents=True, exist_ok=True)


async def create_project(
    org_id: uuid.UUID,
    owner_id: uuid.UUID,
    name: str,
    description: str | None,
    db: AsyncSession,
    mobile_target: str | None = None,
) -> Project:
    """Create a new project with output directory and git init.

    `mobile_target` is the person's choice in the create dialog (`responsive` or `native`); it is kept beside the
    Blueprint-to-be and read when the Blueprint is created (`services.blueprint.app_target`)."""
    short_id = _generate_short_id()
    output_dir = str(OUTPUT_BASE / short_id)
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    if mobile_target:
        from services.blueprint import app_target
        app_target.write(output_dir, mobile_target)

    project = Project(
        org_id=org_id,
        owner_id=owner_id,
        name=name,
        description=description,
        short_id=short_id,
        output_dir=output_dir,
        status=ProjectStatus.draft,
    )
    db.add(project)
    await db.flush()
    await db.refresh(project)

    # Git init the output directory
    from services.git_service import git_init
    await git_init(output_dir)

    return project


# Matches a trailing " (Copy)" or " (Copy N)" so we can strip it before
# re-suffixing — otherwise duplicating a duplicate stacks "(Copy)(Copy)".
_COPY_SUFFIX_RE = re.compile(r"^(?P<base>.*?)\s*\(Copy(?:\s+(?P<n>\d+))?\)\s*$")


def _strip_copy_suffix(name: str) -> str:
    m = _COPY_SUFFIX_RE.match(name or "")
    return m.group("base").strip() if m else (name or "").strip()


async def _unique_copy_name(source: Project, db: AsyncSession) -> str:
    """BUG-007: build the duplicate's name without stacking "(Copy)(Copy)".

    Strips any existing "(Copy)"/"(Copy N)" suffix to get the base, then picks
    the first free "<base> (Copy)", "<base> (Copy 2)", … that no sibling project
    in the same org already uses. So:
      Notes App            -> Notes App (Copy)        (or (Copy 2) if that's taken)
      Notes App (Copy)     -> Notes App (Copy 2)
      Notes App (Copy 2)   -> Notes App (Copy 3)
    """
    base = _strip_copy_suffix(source.name)
    result = await db.execute(
        select(Project.name).where(Project.org_id == source.org_id)
    )
    existing = {row[0] for row in result.all()}
    candidate = f"{base} (Copy)"
    n = 1
    while candidate in existing:
        n += 1
        candidate = f"{base} (Copy {n})"
    return candidate


async def copy_project(
    source: Project,
    db: AsyncSession,
) -> Project:
    """Duplicate a project: copy metadata, files, and git-init the new dir."""
    short_id = _generate_short_id()
    output_dir = str(OUTPUT_BASE / short_id)
    copy_name = await _unique_copy_name(source, db)

    # Copy files, excluding heavy directories
    if source.output_dir and Path(source.output_dir).exists():
        shutil.copytree(
            source.output_dir,
            output_dir,
            ignore=shutil.ignore_patterns("node_modules", ".next", ".git"),
        )
    else:
        Path(output_dir).mkdir(parents=True, exist_ok=True)

    project = Project(
        org_id=source.org_id,
        owner_id=source.owner_id,
        name=copy_name,
        description=source.description,
        short_id=short_id,
        output_dir=output_dir,
        status=ProjectStatus.draft,
    )
    db.add(project)
    await db.flush()
    await db.refresh(project)
    # The copy is for whoever the original is for: without this a copy of an
    # app an admin had closed would be open.
    await _copy_access(db, source.id, project.id)

    # Git init the new output directory
    from services.git_service import git_init
    await git_init(output_dir)

    return project


async def _copy_access(db: AsyncSession, source_id: uuid.UUID, copy_id: uuid.UUID) -> None:
    from models.app_access import AppAccessSetting
    from models.rules import AppAccessPolicy

    setting = await db.get(AppAccessSetting, source_id)
    if setting is not None:
        db.add(AppAccessSetting(project_id=copy_id, mode=setting.mode, allow_outsiders=setting.allow_outsiders,
                                updated_by=setting.updated_by))
    for p in (await db.execute(select(AppAccessPolicy).where(AppAccessPolicy.project_id == source_id))).scalars().all():
        db.add(AppAccessPolicy(project_id=copy_id, target_type=p.target_type, target_id=p.target_id, access_level=p.access_level))
    await db.flush()


async def get_project_with_auth(
    project_id: uuid.UUID,
    user: PlatformUser,
    db: AsyncSession,
) -> Project:
    """Fetch a project and verify the user has access via org membership.
    The membership check is the shared one (`services.org_access`), so a
    blocked or removed organisation refuses every app route with it."""
    from services.org_access import require_org_member

    result = await db.execute(
        select(Project).where(Project.id == project_id)
    )
    project = result.scalar_one_or_none()
    if not project:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Project not found")

    member = await require_org_member(project.org_id, user, db)
    # WHO THE APP IS FOR: an HR app opens for HR (`services.app_access`). Here,
    # because every app route, stream and ticket comes through here.
    from services.app_access import require
    await require(db, project, user, member)
    return project


async def project_for(project_ref: str, user: PlatformUser, db: AsyncSession) -> Project:
    """The project a route names by id OR short id, for a member of its
    organisation — the editor routes that lived under `output/<short_id>/`
    take either. A folder with no row is 404: an orphan is nobody's."""
    from fastapi import HTTPException

    ref = str(project_ref or "").strip()
    project = None
    try:
        project = await db.get(Project, uuid.UUID(ref))
    except ValueError:
        project = (await db.execute(select(Project).where(Project.short_id == ref))).scalar_one_or_none()
    if project is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return await get_project_with_auth(project.id, user, db)


def _build_passed(output_dir: str | None) -> bool:
    """A preview build ran and PASSED — the application is genuinely built.

    The `preview` node writes ``runtime.build.status == "passed"`` into the
    Blueprint the moment the projected app compiles, so it is the artifact that
    says an application exists, independent of any request lifecycle.
    """
    if not output_dir:
        return False
    import json
    path = Path(output_dir) / ".forge" / "blueprint" / "current.json"
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return False
    # PASSED WITH ISSUES IS PASSED. The assembly records "passed_with_issues"
    # when the build compiled and booted but a runtime note was kept for
    # Smith (a sample row the database refused, a process that did not run
    # through); read as not built, ECom L2 sat in draft with Publish disabled
    # over an application that was running (2026-10-11).
    return str(((doc.get("runtime") or {}).get("build") or {}).get("status") or "").startswith("passed")


async def reconcile_ready_status(project: Project, db: AsyncSession) -> Project:
    """Derive `ready` from the build artifact, not the request that ran it.

    The status→`ready` flip lived only in the ``/generate/blueprint`` SSE
    handler, *after* the stream. A ~15-20 minute generation the user navigated
    away from finished in the background — the run ledger recorded ``run:end``
    and the ``preview`` build passed — but the handler that marks the project
    ready died with the connection, so a genuinely BUILT application sat in
    ``draft`` with Publish disabled over a run that had actually succeeded.

    On read, a ``draft`` project whose build passed is reconciled to ``ready``.
    Only ``draft`` is touched: ``generating`` means a run is in flight, and the
    terminal states own themselves. Idempotent — a ready project is returned
    unchanged.
    """
    if project.status != ProjectStatus.draft:
        return project
    if _build_passed(project.output_dir):
        project.status = ProjectStatus.ready
        await db.commit()
        await db.refresh(project)
    return project
