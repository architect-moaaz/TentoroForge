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


# ── where the copies live: Forge's disk, or the organisation's own bucket ──
#
# `location.json` beside the manifest says which. For a bucket it holds the
# bucket, folder, region and the keys SEALED (never plain); the copies then
# live only in the bucket, and the manifest here holds counts and field
# names, never rows.

def location(org_id: uuid.UUID | str) -> dict[str, Any]:
    try:
        return json.loads((org_dir(org_id) / "location.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {"kind": "forge"}


def set_location(org_id: uuid.UUID | str, loc: dict[str, Any]) -> None:
    d = org_dir(org_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "location.json").write_text(json.dumps(loc, indent=1), "utf-8")


def _bucket(loc: dict[str, Any]) -> tuple[Any, str, dict[str, Any]]:
    """(pyarrow filesystem, "bucket/prefix", the keys) for a bucket location."""
    from pyarrow import fs

    from services.data_studio import sealed
    keys = sealed.unseal(loc.get("sealed")) or {}
    endpoint = loc.get("endpoint") or None
    f = fs.S3FileSystem(access_key=keys.get("access_key_id"), secret_key=keys.get("secret_access_key"),
                        region=loc.get("region") or "us-east-1",
                        endpoint_override=endpoint.split("://")[-1] if endpoint else None)
    return f, f"{loc['bucket']}/{(loc.get('prefix') or '').strip('/')}".rstrip("/"), keys


def remote(org_id: uuid.UUID | str) -> bool:
    return location(org_id).get("kind") in ("s3", "gcs")


def table_ref(org_id: uuid.UUID | str, app: str, table: str) -> str:
    """Where DuckDB reads one copied table: a local file, or s3://bucket/... ."""
    loc = location(org_id)
    if loc.get("kind") in ("s3", "gcs"):
        safe = lambda s: "".join(c for c in str(s) if c.isalnum() or c in "_-")  # noqa: E731
        _, base, _ = _bucket(loc)
        return f"s3://{base}/{uuid.UUID(str(org_id))}/{safe(app)}/{safe(table)}.parquet"
    return str(table_path(org_id, app, table))


def duck_setup(org_id: uuid.UUID | str) -> list[str]:
    """Statements a DuckDB connection runs before it can read a bucket store."""
    loc = location(org_id)
    if loc.get("kind") not in ("s3", "gcs"):
        return []
    _, _, keys = _bucket(loc)
    esc = lambda v: str(v or "").replace("'", "''")  # noqa: E731
    endpoint = f", ENDPOINT '{esc(loc['endpoint'].split('://')[-1])}'" if loc.get("endpoint") else ""
    return ["INSTALL httpfs", "LOAD httpfs",
            f"CREATE OR REPLACE SECRET studio_store (TYPE S3, KEY_ID '{esc(keys.get('access_key_id'))}', "
            f"SECRET '{esc(keys.get('secret_access_key'))}', REGION '{esc(loc.get('region') or 'us-east-1')}'{endpoint})"]


def has_table(org_id: uuid.UUID | str, app: str, table: str) -> bool:
    if remote(org_id):
        got = ((manifest(org_id).get("apps") or {}).get(app) or {}).get("tables", {}).get(table) or {}
        return bool(got) and not got.get("error")
    return table_path(org_id, app, table).exists()


def write_table(org_id: uuid.UUID | str, app: str, table: str, arrow_table: Any) -> Path | str:
    """Replace one copied table at once: a reader sees the old file or the new
    one, never half of either."""
    import pyarrow.parquet as pq

    loc = location(org_id)
    if loc.get("kind") in ("s3", "gcs"):
        f, _, _ = _bucket(loc)
        ref = table_ref(org_id, app, table)[len("s3://"):]
        pq.write_table(arrow_table, ref, filesystem=f, compression="zstd")
        return "s3://" + ref
    path = table_path(org_id, app, table)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".parquet")
    os.close(fd)
    pq.write_table(arrow_table, tmp, compression="zstd")
    os.replace(tmp, path)
    return path


def read_table(org_id: uuid.UUID | str, app: str, table: str) -> Any:
    import pyarrow.parquet as pq
    loc = location(org_id)
    if loc.get("kind") in ("s3", "gcs"):
        f, _, _ = _bucket(loc)
        return pq.read_table(table_ref(org_id, app, table)[len("s3://"):], filesystem=f)
    return pq.read_table(table_path(org_id, app, table))


def move_to_bucket(org_id: uuid.UUID | str, loc: dict[str, Any]) -> dict[str, Any]:
    """Prove the bucket takes a write, a read and a delete; copy every table
    there; then switch, and remove the copies from Forge's disk."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    f, base, _ = _bucket(loc)
    probe = f"{base}/{uuid.UUID(str(org_id))}/_forge_probe.parquet"
    pq.write_table(pa.table({"ok": [1]}), probe, filesystem=f)
    if pq.read_table(probe, filesystem=f).num_rows != 1:
        raise RuntimeError("The bucket took the test file but did not give it back.")
    f.delete_file(probe)
    moved = 0
    local = org_dir(org_id)
    old = location(org_id)
    set_location(org_id, loc)
    try:
        if old.get("kind", "forge") == "forge":
            for path in local.glob("*/*.parquet"):
                write_table(org_id, path.parent.name, path.stem, pq.read_table(path))
                moved += 1
    except Exception:
        set_location(org_id, old)
        raise
    if old.get("kind", "forge") == "forge":
        for path in local.glob("*/*.parquet"):
            path.unlink()
    return {"moved": moved}
