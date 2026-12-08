"""The organisation store (spec §7): each app's records as Parquet files, one
folder per organisation, read by DuckDB.

Phase 1 keeps it on the platform's own disk (Forge's cloud); "your own bucket"
is a later phase and changes only where `root()` points. The manifest says
where each app's copy came from and when, so every number can show its
freshness.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

_BACKEND = Path(__file__).resolve().parents[2]


def root() -> Path:
    return Path(os.environ.get("FORGE_STUDIO_DIR") or (_BACKEND / "data" / "studio"))


def org_dir(org_id: uuid.UUID | str) -> Path:
    return root() / str(uuid.UUID(str(org_id)))      # a uuid, so never a path a caller shaped


def table_path(org_id: uuid.UUID | str, app: str, table: str) -> Path:
    safe = lambda s: "".join(c for c in str(s) if c.isalnum() or c in "_-")  # noqa: E731
    return org_dir(org_id) / safe(app) / f"{safe(table)}.parquet"


def manifest(org_id: uuid.UUID | str) -> dict[str, Any]:
    p = org_dir(org_id) / "manifest.json"
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return {"apps": {}, "state": "empty"}


def write_manifest(org_id: uuid.UUID | str, data: dict[str, Any]) -> None:
    d = org_dir(org_id)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, default=str)
    os.replace(tmp, d / "manifest.json")


def update_manifest(org_id: uuid.UUID | str, **changes: Any) -> dict[str, Any]:
    data = manifest(org_id)
    data.update(changes)
    data["updated_at"] = time.time()
    write_manifest(org_id, data)
    return data


def write_table(org_id: uuid.UUID | str, app: str, table: str, arrow_table: Any) -> Path:
    """Replace one copied table at once: a reader sees the old file or the new
    one, never half of either."""
    import pyarrow.parquet as pq

    path = table_path(org_id, app, table)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".parquet")
    os.close(fd)
    pq.write_table(arrow_table, tmp, compression="zstd")
    os.replace(tmp, path)
    return path
