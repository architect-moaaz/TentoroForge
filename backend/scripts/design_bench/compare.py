"""Compare two labels' judged builds, brief by brief: the numbers side by side
in the terminal, and one HTML page with every page's desktop shot from both.

    python -m scripts.design_bench.compare <base label> <new label> [--root DIR]

Writes `<root>/compare-<base>-vs-<new>.html`. Pages are not paired one to one:
two builds of a brief need not have the same pages, so each side is shown as
it was built, in name order.
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import os
from pathlib import Path
from typing import Any

from scripts.design_bench import common

#: (key, label, which way is better). None: no direction (a count to read, not to win).
METRICS: list[tuple[str, str, str | None]] = [
    ("median", "Median score", "up"),
    ("mean", "Mean score", "up"),
    ("lowest", "Lowest page", "up"),
    ("passing", "Pages passing", "up"),
    ("written", "Pages written", None),
    ("unlooked", "Pages that could not be looked at", "down"),
    ("high_issues", "High-severity issues", "down"),
    ("measured_faults", "Measured faults (contrast, headline, motion, data)", "down"),
    ("motion_faults", "Motion faults", "down"),
    ("kit_parts", "Kit parts", None),
    ("minutes", "Build minutes", "down"),
    ("usd", "Build spend (USD)", "down"),
]


def side(root: Path, label: str) -> dict[str, dict[str, Any]]:
    """Every brief's run under a label: its bench record and its judgement."""
    out: dict[str, dict[str, Any]] = {}
    for run in common.runs_of(root, label):
        bench = json.loads((run / "bench.json").read_text("utf-8"))
        judged_path = run / "judged.json"
        judged = json.loads(judged_path.read_text("utf-8")) if judged_path.exists() else None
        out[bench["brief"]] = {"run": run, "bench": bench, "judged": judged}
    return out


def numbers(entry: dict[str, Any] | None) -> dict[str, Any]:
    """The flat metrics of one run; empty when it never built."""
    if not entry:
        return {}
    flat = dict(((entry.get("judged") or {}).get("summary")) or {})
    bench = entry.get("bench") or {}
    flat["minutes"] = bench.get("minutes")
    flat["usd"] = (bench.get("spend") or {}).get("usd")
    flat["status"] = bench.get("status")
    flat["judged"] = entry.get("judged") is not None
    return flat


def rows(base: dict[str, Any], new: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per metric: both values, the change, and whether it is better."""
    out = []
    for key, label, better in METRICS:
        a, b = base.get(key), new.get(key)
        delta = round(b - a, 2) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None
        verdict = None
        if delta and better:
            verdict = "better" if (delta > 0) == (better == "up") else "worse"
        out.append({"key": key, "label": label, "base": a, "new": b, "delta": delta, "verdict": verdict})
    return out


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".")
    return str(v)


def text_table(brief: str, base: dict[str, Any], new: dict[str, Any]) -> str:
    lines = [f"== {brief}: base {base.get('status', 'missing')}, new {new.get('status', 'missing')}"]
    for r in rows(base, new):
        mark = {"better": "  ↑ better", "worse": "  ↓ worse"}.get(r["verdict"] or "", "")
        d = f"{r['delta']:+g}" if r["delta"] else ""
        lines.append(f"  {r['label']:<52} {_fmt(r['base']):>7} → {_fmt(r['new']):<7} {d:>7}{mark}")
    return "\n".join(lines)


def _cards(entry: dict[str, Any] | None, page_html: Path) -> str:
    if not entry:
        return '<p class="none">Not built under this label.</p>'
    judged = entry.get("judged")
    if not judged:
        status = (entry.get("bench") or {}).get("status")
        return f'<p class="none">Not judged (the build {html.escape(str(status))}).</p>'
    cards = []
    for p in sorted(judged.get("pages") or [], key=lambda p: str(p.get("name") or "")):
        name = html.escape(str(p.get("name") or p.get("page")))
        if p.get("error"):
            cards.append(f'<figure class="card bad"><figcaption><b>{name}</b> — could not be looked at: '
                         f'{html.escape(str(p["error"]))}</figcaption></figure>')
            continue
        shot = (p.get("shots") or {}).get("desktop")
        img = ""
        if shot:
            rel = os.path.relpath(shot, page_html.parent)
            img = f'<a href="{html.escape(rel)}"><img loading="lazy" src="{embedded(Path(shot)) or html.escape(rel)}" alt="{name}"></a>'
        issues = "".join(f'<li class="{html.escape(str(i.get("severity")))}">{html.escape(str(i.get("problem") or ""))[:240]}</li>'
                         for i in (p.get("issues") or [])[:3])
        measured = "".join(f"<li class=\"measured\">{html.escape(str(m))[:200]}</li>" for m in (p.get("measured") or [])[:3])
        cls = "card" + (" pass" if p.get("verdict") == "pass" else "")
        cards.append(f'<figure class="{cls}">{img}<figcaption><b>{name}</b> '
                     f'<span class="score">{_fmt(p.get("score"))}/10 · {html.escape(str(p.get("verdict")))}</span>'
                     f'<ul>{measured}{issues}</ul></figcaption></figure>')
    return "".join(cards)


#: Width of a shot as the page carries it; the full-size file stays one click away.
THUMB_WIDTH = 720


def embedded(shot: Path) -> str:
    """The shot as a data URI, scaled to `THUMB_WIDTH` — the page is one file
    that shows its pictures wherever it is opened. A relative path did not: the
    app's file preview opens a file outside the project as a snapshot of the
    page alone, and every picture was blank (2026-12-04). Empty when the shot
    cannot be read, and the page falls back to the path."""
    try:
        from PIL import Image

        with Image.open(shot) as im:
            im = im.convert("RGB")
            if im.width > THUMB_WIDTH:
                im = im.resize((THUMB_WIDTH, round(im.height * THUMB_WIDTH / im.width)), Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=72, optimize=True)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001 — a missing or unreadable shot falls back to its path
        return ""


_STYLE = """
:root { --bg:#fafaf9; --fg:#1c1917; --muted:#57534e; --line:#e7e5e4; --card:#fff; --good:#15803d; --bad:#b91c1c; }
@media (prefers-color-scheme: dark) { :root { --bg:#1c1917; --fg:#f5f5f4; --muted:#a8a29e; --line:#44403c;
  --card:#292524; --good:#4ade80; --bad:#f87171; } }
body { margin:0; padding:24px 16px 64px; background:var(--bg); color:var(--fg);
  font:14px/1.5 system-ui, -apple-system, sans-serif; }
main { max-width:1400px; margin:0 auto; }
h1 { font-size:22px; margin:0 0 4px; } h2 { font-size:18px; margin:40px 0 12px; }
.sub { color:var(--muted); margin:0 0 24px; }
table { border-collapse:collapse; width:100%; max-width:820px; font-variant-numeric:tabular-nums; }
th, td { text-align:left; padding:6px 10px; border-bottom:1px solid var(--line); }
td.n { text-align:right; } .better { color:var(--good); } .worse { color:var(--bad); }
.sides { display:grid; grid-template-columns:1fr 1fr; gap:24px; margin-top:16px; }
@media (max-width:800px) { .sides { grid-template-columns:1fr; } }
.sides h3 { font-size:15px; margin:0 0 8px; }
.card { margin:0 0 16px; background:var(--card); border:1px solid var(--line); border-radius:8px; overflow:hidden; }
.card.pass { border-color:var(--good); } .card.bad { border-color:var(--bad); }
.card img { display:block; width:100%; height:auto; border-bottom:1px solid var(--line); }
figcaption { padding:8px 12px; } .score { color:var(--muted); margin-left:6px; }
figcaption ul { margin:6px 0 0; padding-left:18px; color:var(--muted); font-size:13px; }
li.high, li.measured { color:var(--bad); } .none { color:var(--muted); }
"""


def render_html(base_label: str, new_label: str, base: dict[str, dict], new: dict[str, dict], page_html: Path) -> str:
    order = [b["id"] for b in common.briefs()]
    briefs = [b for b in order if b in base or b in new]
    out = [f"<!doctype html><html lang=en><head><meta charset=utf-8>"
           f"<meta name=viewport content='width=device-width,initial-scale=1'>"
           f"<title>Design benchmark</title><style>{_STYLE}</style></head><body><main>",
           f"<h1>Design benchmark: {html.escape(base_label)} → {html.escape(new_label)}</h1>"]
    commits = []
    for label, s in ((base_label, base), (new_label, new)):
        c = sorted({(e["bench"].get("checkout") or {}).get("commit", "?") for e in s.values()})
        commits.append(f"{html.escape(label)} built on {html.escape(', '.join(c) or '—')}")
    out.append(f"<p class=sub>{'; '.join(commits)}. Every page judged again by one critic.</p>")
    for brief in briefs:
        a, b = numbers(base.get(brief)), numbers(new.get(brief))
        out.append(f"<h2>{html.escape(brief)}</h2><table><tr><th></th><th>{html.escape(base_label)}</th>"
                   f"<th>{html.escape(new_label)}</th><th>Change</th></tr>")
        for r in rows(a, b):
            d = f"{r['delta']:+g}" if r["delta"] else ""
            out.append(f"<tr><td>{html.escape(r['label'])}</td><td class=n>{_fmt(r['base'])}</td>"
                       f"<td class=n>{_fmt(r['new'])}</td><td class='n {r['verdict'] or ''}'>{d}</td></tr>")
        out.append("</table><div class=sides>")
        for label, s in ((base_label, base), (new_label, new)):
            out.append(f"<section><h3>{html.escape(label)}</h3>{_cards(s.get(brief), page_html)}</section>")
        out.append("</div>")
    out.append("</main></body></html>")
    return "".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("base")
    ap.add_argument("new")
    ap.add_argument("--root", type=Path, default=common.DEFAULT_ROOT)
    args = ap.parse_args(argv)
    base_label, new_label = common.check_label(args.base), common.check_label(args.new)
    base, new = side(args.root, base_label), side(args.root, new_label)
    if not base and not new:
        raise SystemExit(f"nothing built under {base_label} or {new_label} in {args.root}")
    for brief in [b["id"] for b in common.briefs()]:
        if brief in base or brief in new:
            print(text_table(brief, numbers(base.get(brief)), numbers(new.get(brief))))
    page = args.root / f"compare-{base_label}-vs-{new_label}.html"
    page.write_text(render_html(base_label, new_label, base, new, page), "utf-8")
    print(f"\n{page}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
