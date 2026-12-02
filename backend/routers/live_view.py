"""The live picture of a run: the stream the chat card shows. The token in the address is the only key."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse

from services import live_view

router = APIRouter(tags=["live-view"])


def _view(token: str) -> live_view.LiveView:
    view = live_view.get(token)
    if view is None:
        raise HTTPException(status_code=404, detail="this live view has ended")
    return view


@router.get("/api/live-view/{token}/stream")
async def stream(token: str, request: Request) -> StreamingResponse:
    """Pictures in a row. `<img src=".../stream">` shows it as video; it ends when the run ends or the watcher leaves."""
    view = _view(token)
    return StreamingResponse(
        live_view.stream(view, request.is_disconnected),
        media_type=f"multipart/x-mixed-replace; boundary={live_view.BOUNDARY}",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/api/live-view/{token}/now")
async def now(token: str) -> dict[str, Any]:
    """Which journey and step the run is on."""
    return _view(token).now()


@router.get("/api/live-view/{token}/frame.jpg")
async def frame(token: str) -> Response:
    """The latest single picture (for a client that cannot show a stream)."""
    data = _view(token).frame()
    if data is None:
        raise HTTPException(status_code=404, detail="no picture yet")
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
