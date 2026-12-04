"""Judge every page of the benchmark's builds again, with one critic, in one
sitting, so builds made on different code are scored alike.

    cd <main checkout>/backend && set -a && . ./.env && set +a
    python -m scripts.design_bench.judge <label> [<label> ...] [--root DIR] [--only BRIEF ...]

The score the build gave itself is not comparable across builds: the critic,
its prompt and the page's references all move with the code under test
(November's picture-vs-page scores were likeness, not design). So each page's
final code is rendered again — desktop, phone, and under crowded and empty
data — and judged by the critic of the checkout doing the judging. Judge the
base and the new side from the same checkout, on the same day.

Writes `judged.json` in each run: per page the score, verdict, issues, what
the browser measured (contrast, headline, motion, sideways scroll, printed
undefined/NaN) and the shots; and a summary. Judging spends, and is recorded
under its own project (`design-bench-judge:<label>`), never the build's.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

from scripts.design_bench import common


def summarise(rows: list[dict[str, Any]], doc: dict[str, Any]) -> dict[str, Any]:
    """The numbers a comparison reads. A page that could not be looked at is
    counted, never dropped: a page nobody saw is a finding, not a gap in the
    average."""
    scores = [r["score"] for r in rows if isinstance(r.get("score"), (int, float))]
    measured = [m for r in rows for m in r.get("measured") or []]
    written = [c for c in doc.get("pageCode") or [] if isinstance(c, dict) and c.get("view")]
    return {
        "pages": len(doc.get("pages") or []),
        "written": len(written),
        "scored": len(scores),
        "unlooked": sum(1 for r in rows if r.get("error")),
        "median": statistics.median(scores) if scores else None,
        "mean": round(statistics.mean(scores), 2) if scores else None,
        "lowest": min(scores) if scores else None,
        "passing": sum(1 for r in rows if r.get("verdict") == "pass"),
        "high_issues": sum(1 for r in rows for i in r.get("issues") or [] if i.get("severity") == "high"),
        "measured_faults": len(measured),
        "pages_with_measured_faults": sum(1 for r in rows if r.get("measured")),
        "motion_faults": sum(1 for m in measured if "motion" in m),
        "kit_parts": len((doc.get("componentKit") or {}).get("parts") or []),
    }


def _row(page: dict[str, Any], verdict: dict[str, Any], look: dict[str, Any]) -> dict[str, Any]:
    measured = list(look.get("measured") or [])
    status = verdict.get("verdict")
    if measured and status == "pass":
        status = "revise"     # measured, not judged — the build's own rule (`page_look.look_at`)
    return {"page": str(page.get("id")), "name": page.get("name"), "pattern": page.get("pattern"),
            "score": verdict.get("score"), "verdict": status,
            "issues": [{k: i.get(k) for k in ("severity", "where", "problem", "fix") if k in i}
                       for i in verdict.get("issues") or [] if isinstance(i, dict)],
            "measured": measured, "errors": list(look.get("errors") or []),
            "shots": {k: str(v) for k, v in (look.get("shots") or {}).items()}}


def judge_run(run: Path, critic: Any, *, stress: bool = True) -> dict[str, Any]:
    from services.blueprint import page_look, references
    from services.blueprint.service import BlueprintService

    doc = BlueprintService.load(output_dir=str(run)).doc
    pages = {str(p.get("id")): p for p in doc.get("pages") or []}
    app_root = run / "app"
    shown = references.paths(run) if getattr(critic, "accepts_images", True) else []
    rows: list[dict[str, Any]] = []
    for code in doc.get("pageCode") or []:
        page = pages.get(str(code.get("page")))
        if not page or not code.get("view"):
            continue
        parts = code.get("parts") if isinstance(code.get("parts"), dict) else None
        shots_dir = run / "judged" / str(page.get("id"))
        try:
            look = page_look.render(doc, page, app_root, code.get("load") or "", code["view"], shots_dir,
                                    parts=parts, stress=stress)
            verdict, _ = page_look.judge(doc, page, look, critic, references=shown)
        except Exception as exc:  # noqa: BLE001 — said per page, and counted
            rows.append({"page": str(page.get("id")), "name": page.get("name"),
                         "error": f"{type(exc).__name__}: {exc}"[:300]})
            print(f"  {page.get('id')} {page.get('name')}: could not be looked at — {exc}"[:200], flush=True)
            continue
        rows.append(_row(page, verdict, look))
        print(f"  {page.get('id')} {page.get('name')}: {verdict.get('score')}/10 {rows[-1]['verdict']}"
              f"{'  measured: ' + str(len(rows[-1]['measured'])) if rows[-1]['measured'] else ''}", flush=True)
    return {"summary": summarise(rows, doc), "pages": rows}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("labels", nargs="+")
    ap.add_argument("--root", type=Path, default=common.DEFAULT_ROOT)
    ap.add_argument("--only", nargs="*", default=[], help="brief ids (default: every built run)")
    ap.add_argument("--no-stress", action="store_true", help="skip the crowded and empty data shots")
    args = ap.parse_args(argv)

    from services.blueprint.executors import tiered_router
    from services.build_usage import usage_scope

    critic = tiered_router().for_task("page_look", "page_reviewer")
    judged_by = common.checkout_state()
    for label in map(common.check_label, args.labels):
        runs = common.runs_of(args.root, label)
        if not runs:
            print(f"{label}: no runs under {args.root / label}", flush=True)
        for run in runs:
            meta = json.loads((run / "bench.json").read_text("utf-8"))
            if args.only and meta.get("brief") not in args.only:
                continue
            if meta.get("status") != "built":
                print(f"{label}/{meta.get('brief')}: not judged — the build {meta.get('status')}", flush=True)
                continue
            print(f"{label}/{meta.get('brief')}:", flush=True)
            started = time.time()
            project = f"design-bench-judge:{label}"
            with usage_scope(agent="design_bench_judge", project=project, phase="change", kind="generation"):
                result = judge_run(run, critic, stress=not args.no_stress)
            result["judged_by"] = judged_by
            result["judged_at"] = started
            result["spend"] = common.spend_of(common.read_ledger(), project, since=started - 1)
            (run / "judged.json").write_text(json.dumps(result, indent=1, default=str), "utf-8")
            print(json.dumps(result["summary"]), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
