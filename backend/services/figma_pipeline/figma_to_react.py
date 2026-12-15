"""One Figma frame -> one React component, with no model.

The steps, each its own function:

1. `fetch_figma_design`  asks the Figma REST API for a frame and saves the raw JSON.
2. `load_figma_json`     reads a saved JSON back (so a rebuild costs no Figma call).
3. `find_frame`          picks the frame to convert out of the saved JSON.
4. `figma_to_react`      converts that frame into React, THROUGH THE IR:

       frame --figma_json_to_ir--> IR --ir_to_react--> React

`figma_to_react` is DETERMINISTIC: the same frame always gives byte-for-byte the
same code (its `fingerprint` proves it). Every element carries
`data-node="<figma id>"`, so any line of the output can be traced back to the
Figma layer it came from.

(Until milestone 3 this went straight from Figma JSON to React through Forge's
converter, `services.drawn.tsx.Emitter`. The IR path scored exactly the same on
both test pages, so it replaced it: one converter to keep, not two.)
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from services.drawn.tsx import component_name
from services.figma_pipeline.ir import figma_json_to_ir
from services.figma_pipeline.ir_to_react import _growing, _pinned, ir_assets, ir_to_react


@dataclass(frozen=True)
class ReactPage:
    """One converted frame."""

    node_id: str                 #: the Figma frame it came from
    frame_name: str              #: the frame's name in Figma
    component: str               #: the React component's name, made from the frame name
    code: str                    #: the component's source
    assets: dict[str, tuple[str, str]] = field(default_factory=dict)
    #: ``{file: (figma node id, "svg" | "png")}`` — pictures Figma must render for this page
    ir: dict = field(default_factory=dict, compare=False, repr=False)
    #: the IR the code was written from (milestone 3)
    seconds: float = field(default=0.0, compare=False)   #: how long the conversion took

    @property
    def fingerprint(self) -> str:
        """A short hash of the code: equal fingerprints mean identical output."""
        return hashlib.sha256(self.code.encode("utf-8")).hexdigest()[:16]

    @property
    def traced_nodes(self) -> int:
        """How many elements carry the Figma id they came from."""
        return self.code.count('data-node="')


async def fetch_figma_design(file_key: str, node_id: str, token: str, save_to: str | Path) -> dict:
    """Ask Figma for one frame (ONE REST call) and save its raw JSON to ``save_to``.

    Reuses `services.figma_client.fetch_figma_node`, which already retries and
    honours Figma's rate limit. Returns the frame's document."""
    from services.figma_client import fetch_figma_node

    document = await fetch_figma_node(file_key, node_id, token)
    if not document:
        raise ValueError(f"Figma returned no node {node_id!r} in file {file_key!r}")
    path = Path(save_to)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"nodes": {node_id: {"document": document}}}, ensure_ascii=False),
                    encoding="utf-8")
    return document


def load_figma_json(path: str | Path) -> dict:
    """Read a saved Figma response (the `/files/{key}/nodes` shape, or a bare node)."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def find_frame(figma_json: dict, node_id: str) -> dict:
    """The node ``node_id`` anywhere in a saved response.

    A saved response holds one requested node at the top
    (``nodes[id].document``); the frame asked for may be that node or any
    node inside it (a frame inside a section)."""
    roots: list[Any] = [v.get("document") for v in (figma_json.get("nodes") or {}).values()]
    if figma_json.get("id"):
        roots.append(figma_json)
    stack = [r for r in roots if isinstance(r, dict)]
    while stack:
        node = stack.pop()
        if str(node.get("id")) == node_id:
            return node
        stack.extend(c for c in node.get("children") or [] if isinstance(c, dict))
    raise KeyError(f"node {node_id!r} is not in this Figma JSON")


def page_height_boxes(frame: dict) -> set[str]:
    """The ids of the boxes as tall as the page: on the web they grow with their
    content instead of clipping it (decided on the IR, `ir_to_react._growing`)."""
    return _growing(figma_json_to_ir(frame))


def side_panels(frame: dict) -> set[str]:
    """The ids of the side panels that stay on screen while the page scrolls
    (decided on the IR, `ir_to_react._pinned`)."""
    return _pinned(figma_json_to_ir(frame))


def figma_to_react(frame: dict, *, scrolls: bool = True) -> ReactPage:
    """Convert one Figma frame into a React component. No model, no network.

    1. `figma_json_to_ir` reads the frame into the IR: one plain shape per layer.
    2. `ir_to_react` writes one tag per IR node — text -> ``<p>``, icon ->
       ``<img src="/drawn/….svg">``, image -> a ``<div>`` with the photo behind it,
       box -> a ``<div>`` whose classes say its layout, size and paint.
    Nothing is guessed, so the same frame always gives the same code.

    ``scrolls`` (default on): the page grows and scrolls past the drawn frame's
    height, and a side panel stays on screen. Off gives the frame exactly as drawn."""
    if not isinstance(frame, dict) or not frame.get("id"):
        raise ValueError("figma_to_react needs a Figma node with an id")
    started = time.perf_counter()
    ir = figma_json_to_ir(frame)
    code = ir_to_react(ir, scrolls=scrolls)
    return ReactPage(
        node_id=str(frame["id"]),
        frame_name=str(frame.get("name") or ""),
        component=component_name(str(frame.get("name") or "Frame")),
        code=code,
        assets=ir_assets(ir),
        ir=ir,
        seconds=round(time.perf_counter() - started, 4),
    )
