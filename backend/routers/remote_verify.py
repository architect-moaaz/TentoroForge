"""Verify & fix with Chrome on the person's own computer — the doors a runner uses.

`services.remote_verify` says what each door is for. Starting a run needs the person to be a
member of the project; every other door is opened by the run's one-time token alone, because the
runner on their machine is a program, not a signed-in browser.
"""
from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from models.project import Project
from services import remote_verify
from services.project_access import member_project

router = APIRouter(tags=["remote-verify"])

#: The runner program a person starts on their computer (served as it is, so it is never out of step).
RUNNER = Path(__file__).resolve().parents[1] / "scripts" / "forge_runner.mjs"


def _run(token: str) -> remote_verify.RemoteRun:
    try:
        return remote_verify.get(token)
    except remote_verify.RemoteRunError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/projects/{project_id}/remote-verify")
async def start_remote_verify(project_id: uuid.UUID, request: Request,
                              project: Project = Depends(member_project)) -> dict[str, Any]:
    """Bring up the app copy for a run whose browser will be on the caller's computer."""
    from routers.blueprint_generate import _output_dir
    output_dir = _output_dir(project)
    run = await asyncio.to_thread(remote_verify.start, output_dir, output_dir / "app")
    # The address the PERSON's computer reaches, as the chat's card says it (`_runner_card`). Behind the proxy the request's own
    # address is http and may be an internal name, and the runner's POSTs died on the redirect (PR #39 review, 2026-12-02).
    from config import FORGE_PUBLIC_URL
    server = FORGE_PUBLIC_URL
    return {
        "token": run.token,
        "status": run.status,
        "runner": f"{server}/api/remote-verify/runner.mjs",
        "command": f"node forge_runner.mjs {server} {run.token}",
    }


@router.get("/api/remote-verify/runner.mjs")
async def runner_program() -> FileResponse:
    if not RUNNER.is_file():
        raise HTTPException(status_code=404, detail="the runner is not installed on this server")
    return FileResponse(RUNNER, media_type="text/javascript", filename="forge_runner.mjs")


@router.get("/api/remote-verify/{token}/status")
async def status(token: str) -> dict[str, Any]:
    run = _run(token)
    return {"status": run.status, "error": run.error, "results": run.results}


@router.get("/api/remote-verify/{token}/manifest")
async def manifest(token: str) -> dict[str, Any]:
    """Waits (a little at a time) for the copy to come up, then hands over the journey files."""
    run = _run(token)
    await asyncio.to_thread(remote_verify.wait_for, run, "ready", 25)
    if run.status == "starting":
        return JSONResponse({"status": "starting"}, status_code=202)   # the runner asks again
    if run.status == "failed":
        raise HTTPException(status_code=409, detail=run.error or "the app copy could not be started")
    try:
        return {"status": "ready", **remote_verify.manifest(run)}
    except remote_verify.RemoteRunError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.api_route("/api/remote-verify/{token}/proxy/{path:path}",
                  methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"])
async def proxy(token: str, path: str, request: Request) -> dict[str, Any]:
    """One request of the browser, forwarded to the app copy; its answer comes back as data."""
    run = _run(token)
    body = await request.body()
    try:
        return await asyncio.to_thread(
            remote_verify.forward, run, request.method, path, request.url.query,
            {k: v for k, v in request.headers.items() if k.lower() not in ("host", "authorization")}, body)
    except remote_verify.RemoteRunError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 — the copy did not answer; the runner shows a 502
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {str(exc)[:160]}") from exc


class Query(BaseModel):
    text: str
    params: list[Any] = Field(default_factory=list)


@router.post("/api/remote-verify/{token}/query")
async def ask_the_copy(token: str, body: Query) -> dict[str, Any]:
    run = _run(token)
    try:
        return {"rows": await asyncio.to_thread(remote_verify.query, run, body.text, body.params)}
    except remote_verify.RemoteRunError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {str(exc)[:200]}") from exc


@router.post("/api/remote-verify/{token}/results")
async def results(token: str, request: Request) -> dict[str, Any]:
    run = _run(token)
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="results must be Playwright's JSON report")
    return await asyncio.to_thread(remote_verify.accept_results, run, payload)
