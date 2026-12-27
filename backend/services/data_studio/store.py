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


# ── history: the copy as it was on each day (plan 2026-12-27, part 3) ─────
#
# Each refresh keeps that day's copy of every table under `_history/<app>/<table>/<day>.parquet`. A day whose table
# is the same as the day before keeps no new file: it points at the earlier one. `history.json` (dates only, never
# rows) says which file each day reads. Every day is kept for HISTORY_DAYS; after that, the first kept day of each
# month, for HISTORY_MONTHS; then nothing.

HISTORY_DAYS = 90
HISTORY_MONTHS = 24


def _safe(s: Any) -> str:
    return "".join(c for c in str(s) if c.isalnum() or c in "_-")


def _history_rel(app: str, table: str, day: str) -> str:
    return f"_history/{_safe(app)}/{_safe(table)}/{_safe(day)}.parquet"


def history(org_id: uuid.UUID | str) -> dict[str, Any]:
    try:
        return json.loads((org_dir(org_id) / "history.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def _write_history(org_id: uuid.UUID | str, data: dict[str, Any]) -> None:
    d = org_dir(org_id)
    d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, d / "history.json")


def history_ref(org_id: uuid.UUID | str, app: str, table: str, day: str) -> str:
    """Where DuckDB reads one kept day of a table: a local file, or s3://bucket/... ."""
    loc = location(org_id)
    if loc.get("kind") in ("s3", "gcs"):
        _, base, _ = _bucket(loc)
        return f"s3://{base}/{uuid.UUID(str(org_id))}/{_history_rel(app, table, day)}"
    return str(org_dir(org_id) / _history_rel(app, table, day))


def _put(org_id: uuid.UUID | str, ref: str, arrow_table: Any) -> None:
    import pyarrow.parquet as pq

    loc = location(org_id)
    if loc.get("kind") in ("s3", "gcs"):
        f, _, _ = _bucket(loc)
        pq.write_table(arrow_table, ref[len("s3://"):], filesystem=f, compression="zstd")
        return
    path = Path(ref)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".parquet")
    os.close(fd)
    pq.write_table(arrow_table, tmp, compression="zstd")
    os.replace(tmp, path)


def _drop(org_id: uuid.UUID | str, ref: str) -> None:
    try:
        loc = location(org_id)
        if loc.get("kind") in ("s3", "gcs"):
            f, _, _ = _bucket(loc)
            f.delete_file(ref[len("s3://"):])
        else:
            Path(ref).unlink(missing_ok=True)
    except OSError:
        pass


def kept_days(days: dict[str, str], today: Any) -> dict[str, str]:
    """Which days stay: every day of the last HISTORY_DAYS, then the first kept day of each month for
    HISTORY_MONTHS."""
    import datetime as dt

    t = today if isinstance(today, dt.date) else dt.date.fromisoformat(str(today))
    recent = (t - dt.timedelta(days=HISTORY_DAYS)).isoformat()
    y, m = divmod(t.year * 12 + t.month - 1 - HISTORY_MONTHS, 12)
    oldest = dt.date(y, m + 1, 1).isoformat()
    first_of: dict[str, str] = {}
    for d in sorted(days):
        first_of.setdefault(d[:7], d)
    return {d: f for d, f in days.items() if d >= recent or (d >= oldest and first_of.get(d[:7]) == d)}


def keep_history(org_id: uuid.UUID | str, app: str, table: str, arrow_table: Any, digest: str | None,
                 today: Any = None) -> str:
    """Keep today's copy of one table; the day it reads from (an earlier day's file when nothing changed)."""
    import datetime as dt

    day = (today or dt.datetime.now(dt.timezone.utc).date()).isoformat()
    h = history(org_id)
    t = h.setdefault(app, {}).setdefault(table, {"days": {}})
    days: dict[str, str] = t["days"]
    if digest and t.get("digest") == digest and t.get("file") in days.values():
        days[day] = t["file"]                         # nothing changed since the last kept file: point at it
    else:
        _put(org_id, history_ref(org_id, app, table, day), arrow_table)
        days[day] = t["file"] = day
        t["digest"] = digest
    kept = kept_days(days, day)
    for gone in {f for f in days.values()} - set(kept.values()):
        _drop(org_id, history_ref(org_id, app, table, gone))
    t["days"] = kept
    _write_history(org_id, h)
    return kept[day]


def history_day(org_id: uuid.UUID | str, app: str, table: str, as_at: Any) -> tuple[str | None, str | None]:
    """(the kept day on or before `as_at`, the file day it reads) — or (None, the first kept day) when Data Studio
    kept nothing that early, (None, None) when it kept nothing at all."""
    days = ((history(org_id).get(app) or {}).get(table) or {}).get("days") or {}
    if not days:
        return None, None
    on = [d for d in sorted(days) if d <= str(as_at)[:10]]
    if not on:
        return None, min(days)
    return on[-1], days[on[-1]]


def history_days(org_id: uuid.UUID | str, app: str, table: str) -> list[str]:
    return sorted(((history(org_id).get(app) or {}).get(table) or {}).get("days") or {})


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
    kept = list(local.glob("_history/*/*/*.parquet")) if old.get("kind", "forge") == "forge" else []
    try:
        if old.get("kind", "forge") == "forge":
            for path in local.glob("*/*.parquet"):
                write_table(org_id, path.parent.name, path.stem, pq.read_table(path))
                moved += 1
            for path in kept:            # the kept days go too, or "as at" would read nothing
                _put(org_id, history_ref(org_id, path.parent.parent.name, path.parent.name, path.stem), pq.read_table(path))
    except Exception:
        set_location(org_id, old)
        raise
    if old.get("kind", "forge") == "forge":
        for path in [*local.glob("*/*.parquet"), *kept]:
            path.unlink()
    return {"moved": moved}
