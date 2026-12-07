"""Build the benchmark's briefs on the Forge this checkout holds, one at a time,
the way the UI's approved build runs them (`_run_dag`, in-process).

    cd <main checkout>/backend && set -a && . ./.env && set +a
    python -m scripts.design_bench.build <label> [brief ...] [--root DIR] [--max-usd N]

Each run gets `<root>/<label>/bench-<label>-<brief>/` with the app under `app/`,
a progress log `bench.log`, and `bench.json`: the brief, the commit it was built
on, how long it took, what it cost by stage, and what the build reported.

A run that already exists is never built over: pick a new label, or move the
old one away yourself.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from scripts.design_bench import common

#: Spend ceiling per build. The 2026-12-03 Claimsdesk baseline cost $22.78; a
#: build that passes twice that is retrying something, not designing.
DEFAULT_MAX_USD = 45.0


def _writer(log: Path, started: float):
    def emit(kind: Any, payload: Any = None) -> None:
        line: dict[str, Any] = {"t": round(time.time() - started), "kind": str(kind)}
        if isinstance(payload, dict):
            for k in ("text", "node", "status", "message", "done", "total"):
                if k in payload:
                    line[k] = str(payload[k])[:300]
        elif payload is not None:
            line["text"] = str(payload)[:300]
        with log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    return emit


def _record(out: Path, data: dict[str, Any]) -> None:
    (out / "bench.json").write_text(json.dumps(data, indent=1, default=str), "utf-8")


def build_one(brief: dict[str, str], label: str, root: Path, max_usd: float) -> dict[str, Any]:
    out = common.run_dir(root, label, brief["id"])
    if out.exists():
        raise SystemExit(f"{out} already exists — pick a new label, or move it away first")
    from routers.blueprint_generate import _run_dag
    from services.build_usage import RunBudgetSpent, run_budget, usage_scope

    out.mkdir(parents=True)
    started = time.time()
    emit = _writer(out / "bench.log", started)
    data: dict[str, Any] = {"brief": brief["id"], "app_name": brief["app_name"], "label": label,
                            "checkout": common.checkout_state(), "started": started, "status": "building",
                            "max_usd": max_usd}
    _record(out, data)
    emit("start", {"text": f"{brief['id']} on {data['checkout']['commit']}"})
    report: Any = None
    try:
        with run_budget(max_usd), usage_scope(agent="design_bench", output_dir=str(out), phase="build",
                                              kind="generation"):
            report = _run_dag(str(out), str(out / "app"), brief["brief"], approved=True, emit=emit,
                              app_name=brief["app_name"], phase="build", announce_completion=False)
        # A build that asked the person something instead of building says so.
        data["status"] = outcome(report)
    except RunBudgetSpent as exc:
        data["status"], data["error"] = "over budget", str(exc)
    except Exception as exc:  # noqa: BLE001 — a crashed build is a result too
        data["status"], data["error"] = "crashed", f"{type(exc).__name__}: {exc}"[:600]
    finished = time.time()
    # the usage scope writes what nobody claimed as it closes; read after it
    data.update(finished=finished, minutes=round((finished - started) / 60, 1),
                spend=common.spend_of(common.read_ledger(), out.name, since=started - 1, until=finished + 60),
                report=_short(report))
    _record(out, data)
    emit("end", {"text": f"{data['status']} in {data['minutes']} min, ${data['spend']['usd']}"})
    return data


def outcome(report: Any) -> str:
    """"built" when the graph ran; otherwise what `_run_dag` said instead
    ("asked", "needs_user", "busy") — a brief it answered with a question
    did not build, and must not be judged as if it had."""
    if isinstance(report, dict) and isinstance(report.get("report"), dict):
        return "built"
    if isinstance(report, dict) and report.get("status"):
        return str(report["status"])
    return "did not build"


def _short(report: Any) -> Any:
    """What the build said about itself, without the whole Blueprint: its
    forecast, its state, and which nodes completed or failed."""
    if not isinstance(report, dict):
        return report
    short = {k: report[k] for k in ("status", "state", "phase", "forecast") if k in report}
    inner = report.get("report")
    if isinstance(inner, dict):
        for k, v in inner.items():
            short[k] = v if not isinstance(v, (list, dict)) else (v if len(json.dumps(v, default=str)) < 2000 else len(v))
    return short


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("label")
    ap.add_argument("briefs", nargs="*", help="brief ids (default: all)")
    ap.add_argument("--root", type=Path, default=common.DEFAULT_ROOT)
    ap.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD, help="spend ceiling per build")
    args = ap.parse_args(argv)
    label = common.check_label(args.label)
    chosen = common.briefs(args.briefs)
    missing = common.missing_build_parts()
    if missing:
        raise SystemExit("this checkout cannot build (missing: " + ", ".join(missing)
                         + "). Run from the main checkout, where the packages are built.")
    state = common.checkout_state()
    if state["dirty"]:
        print(f"note: {state['commit']} has uncommitted changes; the run records that", file=sys.stderr)
    for brief in chosen:
        print(f"building {brief['id']} as {label} on {state['commit']} …", flush=True)
        data = build_one(brief, label, args.root, args.max_usd)
        print(json.dumps({k: data.get(k) for k in ("brief", "status", "minutes", "spend", "error")}, default=str),
              flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
