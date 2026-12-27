"""Exports: PDF, PNG, Excel, CSV and PowerPoint (spec §10).

An export is made from the same answers the screen shows — the same rows, the
same slice of rows, the same masking — and every file says who exported it,
when, and how fresh the data was. Excel and PowerPoint charts are native
charts their own programs can edit, not pictures. PDF and PNG are the board
drawn by a headless browser from one plain HTML page.
"""
from __future__ import annotations

import csv
import datetime as dt
import html
import io
from typing import Any, Callable

FORMATS = {"pdf": "application/pdf", "png": "image/png",
           # a paged report (plan 2026-12-23 part G): every row to PAGED_MAX, printed for paper
           "paged": "application/pdf",
           "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
           "csv": "text/csv; charset=utf-8",
           "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def _value(v: Any, kind: str | None) -> str:
    if v is None or v == "":
        return "—"
    if isinstance(v, float):
        return f"{v:,.2f}" if kind == "money" else (f"{v:,.0f}" if v.is_integer() else f"{v:,.2f}")
    if isinstance(v, int) and not isinstance(v, bool):
        return f"{v:,}"
    return str(v)


def footer(who: str, fresh: str) -> str:
    now = dt.datetime.now(dt.timezone.utc).strftime("%d %b %Y %H:%M UTC")
    return f"Exported by {who} on {now} · {fresh}"


def filename(name: str, ext: str) -> str:
    safe = "".join(c if c.isalnum() or c in " -_" else "" for c in name).strip().replace(" ", "-") or "export"
    return f"{safe[:80]}.{'pdf' if ext == 'paged' else ext}"


def most_rows(fmt: str) -> int | None:
    """How many rows a format reads: a paged report every row to PAGED_MAX, the rest what a screen shows."""
    from services.data_studio.query import PAGED_MAX
    return PAGED_MAX if fmt == "paged" else None


# ── CSV ────────────────────────────────────────────────────────────────────

def to_csv(tile: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow([c["label"] for c in tile.get("columns") or []])
    for r in tile.get("rows") or []:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue().encode("utf-8-sig")


# ── the HTML a browser turns into PDF and PNG ──────────────────────────────

def _draw(t: dict[str, Any]) -> Any:
    """The chart a still page or a file can draw: a map is drawn as the bars it is made from."""
    return "bar" if t.get("chart") == "map" else t.get("chart")


def _svg_bars(tile: dict[str, Any]) -> str:
    cols, rows = tile["columns"], tile["rows"]
    mi = next((i for i, c in enumerate(cols) if c.get("role") == "measure"), len(cols) - 1)
    di = next((i for i, c in enumerate(cols) if c.get("role") == "dimension"), 0)
    vals = [float(r[mi] or 0) for r in rows][:25]
    top = max([1.0] + vals)
    out = []
    for k, r in enumerate(rows[:25]):
        pct = max(0.5, vals[k] / top * 100)
        out.append(f'<div class="bar"><span class="lab">{html.escape(_value(r[di], cols[di].get("kind")))}</span>'
                   f'<span class="track"><span class="fill" style="width:{pct:.1f}%"></span></span>'
                   f'<span class="num">{html.escape(_value(r[mi], cols[mi].get("kind")))}</span></div>')
    return "".join(out)


def _svg_line(tile: dict[str, Any]) -> str:
    cols, rows = tile["columns"], tile["rows"]
    mi = next((i for i, c in enumerate(cols) if c.get("role") == "measure"), len(cols) - 1)
    di = next((i for i, c in enumerate(cols) if c.get("role") == "dimension"), 0)
    vals = [float(r[mi] or 0) for r in rows]
    top = max([1.0] + vals)
    w, h, pad = 640, 200, 10
    step = (w - 2 * pad) / max(1, len(vals) - 1)
    pts = " ".join(f"{pad + i * step:.1f},{h - pad - v / top * (h - 2 * pad):.1f}" for i, v in enumerate(vals))
    first = html.escape(_value(rows[0][di], None)) if rows else ""
    last = html.escape(_value(rows[-1][di], None)) if rows else ""
    return (f'<svg viewBox="0 0 {w} {h}" class="line"><polyline points="{pts}" fill="none" stroke="#2448C9" '
            f'stroke-width="3"/></svg><div class="ends"><span>{first}</span><span>{last}</span></div>')


def _table(tile: dict[str, Any], limit: int = 30) -> str:
    cols, rows = tile["columns"], tile["rows"]
    head = "".join(f"<th>{html.escape(c['label'])}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{html.escape(_value(v, cols[i].get('kind')))}</td>" for i, v in enumerate(r))
                   + "</tr>" for r in rows[:limit])
    more = f'<p class="more">…and {len(rows) - limit} more rows (in the Excel or CSV export).</p>' if len(rows) > limit else ""
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>{more}"


def _compare_line(t: dict[str, Any]) -> str:
    """"+12.5% — the month before" under a number that was compared, in words; nothing when it was not."""
    cols, row = t.get("columns") or [], (t.get("rows") or [[]])[0]
    prev = next((i for i, c in enumerate(cols) if c.get("role") == "compare" and str(c.get("key", "")).endswith(("__prev", "__target"))), None)
    chg = next((i for i, c in enumerate(cols) if c.get("role") == "compare" and str(c.get("key", "")).endswith("__change")), None)
    if prev is None or chg is None:
        return ""
    pct = row[chg]
    said = "no earlier figure to compare with" if pct is None else f"{'+' if pct > 0 else ''}{pct:g}%"
    return f'<div class="sub">{html.escape(said)} — {html.escape(str(cols[prev]["label"]).split("(", 1)[-1].rstrip(")") if "(" in str(cols[prev]["label"]) else cols[prev]["label"])}: {html.escape(_value(row[prev], cols[prev].get("kind")))}</div>'


def _tile_html(t: dict[str, Any]) -> str:
    title = html.escape(t.get("title") or "")
    if t.get("kind") == "text":
        return f'<section class="tile w{t.get("w", 2)}"><h2>{title}</h2><p class="text">{html.escape(t.get("text") or "")}</p></section>'
    if t.get("error"):
        return f'<section class="tile w{t.get("w", 2)}"><h2>{title}</h2><p class="err">{html.escape(t["error"])}</p></section>'
    chart = _draw(t)
    if not t.get("rows"):
        inner = '<p class="more">Nothing matches.</p>'
    elif chart == "number":
        m = t["columns"][0]
        inner = f'<div class="big">{html.escape(_value(t["rows"][0][0], m.get("kind")))}</div><div class="sub">{html.escape(m["label"])}</div>'
        inner += _compare_line(t)
    elif chart in ("bar", "donut"):      # a still page draws the parts of a whole as bars
        inner = _svg_bars(t)
    elif chart == "line":
        inner = _svg_line(t)
    else:
        inner = _table(t)
    said = "".join(f"<li>{html.escape(s)}</li>" for s in ((t.get("analysis") or {}).get("said") or [])[:4])
    note = (f'<ul class="how">{said}</ul>' if said else "") + f'<p class="how">{html.escape(t.get("how") or "")}</p>'
    return f'<section class="tile w{t.get("w", 2)}"><h2>{title}</h2>{inner}{note}</section>'


_CSS = """
*{box-sizing:border-box} body{margin:0;font:13px/1.45 Inter,-apple-system,Segoe UI,Arial,sans-serif;color:#1c1917;background:#fff}
.page{padding:28px 32px} .cover h1{font-size:26px;margin:0 0 6px} .cover p{margin:2px 0;color:#57534e}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin-top:20px}
.tile{border:1px solid #e4e4df;border-radius:10px;padding:14px;break-inside:avoid;page-break-inside:avoid}
.w1{grid-column:span 1}.w2{grid-column:span 2}.w3{grid-column:span 3}.w4{grid-column:span 4}
h2{font-size:14px;margin:0 0 10px} .big{font-size:34px;font-weight:600} .sub,.how,.more,.ends{color:#57534e;font-size:11px}
.how{margin-top:8px} .err{color:#b42318}
.bar{display:grid;grid-template-columns:minmax(0,140px) 1fr auto;gap:8px;align-items:center;margin:4px 0}
.lab{overflow:hidden;text-overflow:ellipsis;white-space:nowrap} .track{height:12px;background:#f1f1ee;border-radius:3px}
.fill{display:block;height:12px;background:#2448C9;border-radius:3px} .num{font-variant-numeric:tabular-nums}
svg.line{width:100%;height:160px} .ends{display:flex;justify-content:space-between}
table{border-collapse:collapse;width:100%;font-size:11px} th,td{text-align:left;padding:4px 6px;border-bottom:1px solid #eee}
th{color:#57534e} footer{margin-top:18px;color:#78716c;font-size:10px}
"""


def board_html(title: str, result: dict[str, Any], *, filters_text: str, foot: str) -> str:
    tiles = "".join(_tile_html(t) for t in result.get("tiles") or [])
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title><style>{_CSS}</style></head>"
            f"<body><div class='page'><div class='cover'><h1>{html.escape(title)}</h1>"
            f"<p>{html.escape(filters_text)}</p></div><div class='grid'>{tiles}</div>"
            f"<footer>{html.escape(foot)}</footer></div></body></html>")


def render(html_text: str, fmt: str, *, header: str | None = None, footer: str | None = None,
           landscape: bool = True) -> bytes:
    """PDF or PNG of one HTML page, drawn by a headless Chromium. With `header`/`footer`, every printed page carries
    them, the footer with "Page n of m"."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2 if fmt == "png" else 1)
            page.set_content(html_text, wait_until="load")
            if fmt == "pdf" and (header or footer):
                small = "font:8px Inter,Arial,sans-serif;color:#78716c;width:100%;padding:0 12mm;"
                return page.pdf(format="A4", landscape=landscape, print_background=True, display_header_footer=True,
                                header_template=f'<div style="{small}">{html.escape(header or "")}</div>',
                                footer_template=(f'<div style="{small}display:flex;justify-content:space-between">'
                                                 f'<span>{html.escape(footer or "")}</span><span>Page <span class="pageNumber"></span>'
                                                 ' of <span class="totalPages"></span></span></div>'),
                                margin={"top": "16mm", "bottom": "16mm", "left": "10mm", "right": "10mm"})
            if fmt == "pdf":
                return page.pdf(format="A4", landscape=True, print_background=True,
                                margin={"top": "10mm", "bottom": "10mm", "left": "8mm", "right": "8mm"})
            return page.screenshot(full_page=True, type="png")
        finally:
            browser.close()


# ── Excel ──────────────────────────────────────────────────────────────────

def to_xlsx(title: str, result: dict[str, Any], *, foot: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.chart import BarChart, DoughnutChart, LineChart, Reference
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    how = wb.create_sheet("How these were made")
    how.append([title])
    how["A1"].font = Font(bold=True, size=14)
    how.append([foot])
    how.append([])
    used: set[str] = set()
    for t in result.get("tiles") or []:
        if t.get("kind") != "report" or t.get("error") or not t.get("columns"):
            continue
        name = "".join(c for c in (t.get("title") or "Report") if c not in "[]:*?/\\")[:28] or "Report"
        base, n = name, 2
        while name in used:
            name, n = f"{base[:25]} {n}", n + 1
        used.add(name)
        ws = wb.create_sheet(name)
        ws.append([c["label"] for c in t["columns"]])
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in t["rows"]:
            ws.append(r)
        how.append([t.get("title") or name, t.get("how") or ""])
        dims = [i for i, c in enumerate(t["columns"]) if c.get("role") == "dimension"]
        meas = [i for i, c in enumerate(t["columns"]) if c.get("role") == "measure"]
        if _draw(t) in ("bar", "line", "donut") and dims and meas and len(t["rows"]) > 1:
            chart = LineChart() if _draw(t) == "line" else DoughnutChart() if _draw(t) == "donut" else BarChart()
            if _draw(t) == "bar":
                chart.type = "bar"
            chart.title = t.get("title") or name
            chart.height, chart.width = 9, 18
            data = Reference(ws, min_col=meas[0] + 1, min_row=1, max_row=len(t["rows"]) + 1)
            cats = Reference(ws, min_col=dims[0] + 1, min_row=2, max_row=len(t["rows"]) + 1)
            chart.add_data(data, titles_from_data=True)
            chart.set_categories(cats)
            ws.add_chart(chart, f"{chr(ord('A') + len(t['columns']) + 1)}2")
    how.column_dimensions["A"].width = 40
    how.column_dimensions["B"].width = 100
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ── PowerPoint ─────────────────────────────────────────────────────────────

def takeaway_rule(t: dict[str, Any]) -> str:
    """A plain one-line takeaway when no model is asked: the largest group, or the number."""
    cols, rows = t.get("columns") or [], t.get("rows") or []
    if not rows:
        return "Nothing matches yet."
    said = (t.get("analysis") or {}).get("said") or []
    if said:
        return said[0]                  # the trend (or an unusual point), worked out from the rows
    meas = [i for i, c in enumerate(cols) if c.get("role") == "measure"]
    dims = [i for i, c in enumerate(cols) if c.get("role") == "dimension"]
    if not dims and meas:
        return f"{cols[meas[0]]['label']}: {_value(rows[0][meas[0]], cols[meas[0]].get('kind'))}."
    if dims and meas:
        mi, di = meas[0], dims[0]
        if _draw(t) == "line" and len(rows) > 1:
            a, b = float(rows[0][mi] or 0), float(rows[-1][mi] or 0)
            way = "up" if b > a else "down" if b < a else "flat"
            return f"{cols[mi]['label']} is {way} from {_value(rows[0][mi], cols[mi].get('kind'))} to {_value(rows[-1][mi], cols[mi].get('kind'))}."
        top = max(rows, key=lambda r: float(r[mi] or 0))
        return f"Highest: {_value(top[di], cols[di].get('kind'))} at {_value(top[mi], cols[mi].get('kind'))}."
    return ""


def takeaways(result: dict[str, Any], complete: Callable[..., str] | None = None) -> dict[str, str]:
    """One line per tile, written by the model once per export; the rule when it cannot."""
    import json

    tiles = [t for t in result.get("tiles") or [] if t.get("kind") == "report" and not t.get("error")]
    rule = {t["id"]: takeaway_rule(t) for t in tiles}
    if complete is None or not tiles:
        return rule
    brief = [{"id": t["id"], "title": t.get("title"), "columns": [c["label"] for c in t["columns"]],
              "rows": t["rows"][:20]} for t in tiles]
    try:
        text = complete(system="For each chart, write one short plain sentence a manager would take away from it. "
                               "Reply with one JSON object {\"<id>\": \"<sentence>\"}. No numbers that are not in the data.",
                        messages=[{"role": "user", "content": json.dumps(brief, default=str)}], max_tokens=1200)
        got = json.loads(text[text.index("{"): text.rindex("}") + 1])
        return {k: str(got.get(k) or v)[:200] for k, v in rule.items()}
    except Exception:  # noqa: BLE001 — a takeaway is never worth failing an export for
        return rule


def to_pptx(title: str, result: dict[str, Any], *, foot: str, lines: dict[str, str] | None = None) -> bytes:
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = title
    cover.placeholders[1].text = foot
    blank = prs.slide_layouts[5]
    for t in result.get("tiles") or []:
        if t.get("kind") != "report":
            continue
        s = prs.slides.add_slide(blank)
        s.shapes.title.text = t.get("title") or "Report"
        line = (lines or {}).get(t["id"]) or ""
        box = s.shapes.add_textbox(Inches(0.6), Inches(1.35), Inches(12), Inches(0.6)).text_frame
        box.text = t.get("error") or line
        box.paragraphs[0].runs[0].font.size = Pt(18) if box.paragraphs[0].runs else None
        cols, rows = t.get("columns") or [], t.get("rows") or []
        dims = [i for i, c in enumerate(cols) if c.get("role") == "dimension"]
        meas = [i for i, c in enumerate(cols) if c.get("role") == "measure"]
        if t.get("error") or not rows:
            continue
        if _draw(t) in ("bar", "line", "donut") and dims and meas:
            data = CategoryChartData()
            data.categories = [str(_value(r[dims[0]], cols[dims[0]].get("kind"))) for r in rows[:40]]
            for mi in meas:
                data.add_series(cols[mi]["label"], [float(r[mi] or 0) for r in rows[:40]])
            kind = (XL_CHART_TYPE.LINE_MARKERS if _draw(t) == "line"
                    else XL_CHART_TYPE.DOUGHNUT if _draw(t) == "donut" else XL_CHART_TYPE.BAR_CLUSTERED)
            s.shapes.add_chart(kind, Inches(0.6), Inches(2.1), Inches(12), Inches(5), data)
        elif _draw(t) == "number" and meas:
            tb = s.shapes.add_textbox(Inches(0.6), Inches(2.5), Inches(12), Inches(2)).text_frame
            tb.text = _value(rows[0][meas[0]], cols[meas[0]].get("kind"))
            tb.paragraphs[0].runs[0].font.size = Pt(72)
        else:
            n_rows, n_cols = min(len(rows), 15) + 1, len(cols)
            table = s.shapes.add_table(n_rows, n_cols, Inches(0.6), Inches(2.1), Inches(12), Inches(0.4) * n_rows).table
            for j, c in enumerate(cols):
                table.cell(0, j).text = c["label"]
            for i, r in enumerate(rows[: n_rows - 1], start=1):
                for j, v in enumerate(r):
                    table.cell(i, j).text = _value(v, cols[j].get("kind"))
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


#: A still page (PDF, picture, Excel, PowerPoint) draws each way of showing as the nearest it can, and says so.
STILL = {"kpi": "number", "area": "line", "combo": "bar", "waterfall": "bar", "funnel": "bar", "treemap": "bar",
         "stacked": "table", "heatmap": "table", "scatter": "table", "map": "table", "custom": "table",
         "gauge": "number", "ring": "number", "bullet": "table", "cards": "table", "histogram": "bar", "boxplot": "table",
         "sankey": "table", "sunburst": "table", "tree": "table", "breakdown": "table", "graph": "table",
         "calendar": "line", "gantt": "table", "regions": "bar", "wordcloud": "bar"}


def matrix_table(m: dict[str, Any]) -> tuple[list[dict[str, Any]], list[list[Any]]]:
    """A matrix as rows a file can hold: the row groupings, a column per value across (and per value), a total
    column, then every line in order (each group's subtotal above its members) and the grand total last."""
    rows_c, values, heads = m["rows"], m["values"], m["heads"]
    many = len(values) > 1
    cols = [{**c, "role": "dimension"} for c in rows_c]
    for h in heads:
        for v in values:
            cols.append({**v, "label": f"{'' if h is None else h}{' · ' + v['label'] if many else ''}", "role": "measure"})
    for v in values:
        cols.append({**v, "label": f"Total{' · ' + v['label'] if many else ''}" if m.get("across") else v["label"], "role": "measure"})
    if not m.get("across"):
        cols = cols[:len(rows_c)] + cols[len(rows_c) + len(heads) * len(values):]
    nd = len(rows_c)

    def cells(line: dict[str, Any]) -> list[Any]:
        out: list[Any] = []
        if m.get("across"):
            for c in line["cells"]:
                out += list(c) if c else [None] * len(values)
        return out + list(line.get("all") or [None] * len(values))

    body = []
    for ln in m["lines"]:
        at = list(ln["at"])
        if ln.get("total"):
            at[-1] = f"{'' if at[-1] is None else at[-1]} (subtotal)"
        body.append(at + [None] * (nd - len(at)) + cells(ln))
    body.append(["Grand total"] + [None] * (nd - 1) + cells(m["grand"]))
    return cols, body


def still(t: dict[str, Any]) -> dict[str, Any]:
    """The tile as a still page draws it, with a line saying what it was drawn as on screen."""
    from services.data_studio.query import SHOW_WORDS
    if t.get("chart") == "matrix" and t.get("matrix"):
        cols, rows = matrix_table(t["matrix"])
        return {**t, "chart": "table", "columns": cols, "rows": rows, "from_matrix": True,
                "how": ((t.get("how") or "") + " Each group's subtotal is the line above its members.").strip()}
    to = STILL.get(str(t.get("chart") or ""))
    if not to:
        return t
    said = f"On screen this is {SHOW_WORDS.get(t['chart'], t['chart'])}; here it is {SHOW_WORDS.get(to, to)}."
    return {**t, "chart": to, "how": ((t.get("how") or "") + " " + said).strip()}


# ── a paged report (plan 2026-12-23 part G) ─────────────────────────────────

def totals(t: dict[str, Any]) -> list[Any] | None:
    """The line at the end of a paged report: what can be added up from the rows shown (a count, a total, a smallest
    and a largest, an amount listed), left empty where it can't (an average of averages is not the average)."""
    cols, rows = t.get("columns") or [], t.get("rows") or []
    if t.get("from_matrix") or not rows or not cols:
        return None            # a matrix carries its own grand total
    out: list[Any] = []
    for i, c in enumerate(cols):
        vals = [r[i] for r in rows if isinstance(r[i], (int, float)) and not isinstance(r[i], bool)]
        v: Any = None
        if c.get("role") == "measure" and not c.get("as"):
            agg = c.get("aggregation")
            v = sum(vals) if agg in ("count", "sum") else min(vals) if agg == "min" and vals else \
                max(vals) if agg == "max" and vals else None
        elif c.get("role") == "column" and c.get("kind") in ("money", "number") and vals:
            v = sum(vals)
        out.append(round(v, 2) if isinstance(v, float) else v)
    if all(v is None for v in out):
        return None
    if out[0] is None:
        out[0] = "Total"
    return out


_PAGED_CSS = """
*{box-sizing:border-box} body{margin:0;font:10px/1.4 Inter,-apple-system,Segoe UI,Arial,sans-serif;color:#1c1917}
h1{font-size:18px;margin:0 0 4px} p{margin:0 0 4px;color:#57534e}
table{border-collapse:collapse;width:100%;margin-top:10px}
thead{display:table-header-group} tfoot{display:table-row-group} tr{break-inside:avoid;page-break-inside:avoid}
th{text-align:left;color:#57534e;font-weight:600;border-bottom:1.5px solid #a8a29e;padding:4px 6px;background:#f5f5f4}
td{padding:3px 6px;border-bottom:1px solid #eeeeea} td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
tr.total td{font-weight:700;border-top:1.5px solid #a8a29e;border-bottom:none}
.more{margin-top:8px}
"""


def paged_html(title: str, t: dict[str, Any], *, filters_text: str) -> str:
    """Every row of one report for paper: the column headings repeated on each page, the totals at the end."""
    cols, rows = t.get("columns") or [], t.get("rows") or []
    num = [c.get("kind") in ("money", "number", "percent") or c.get("role") == "measure" for c in cols]
    head = "".join(f'<th class="{"n" if num[i] else ""}">{html.escape(c["label"])}</th>' for i, c in enumerate(cols))
    body = "".join("<tr>" + "".join(f'<td class="{"n" if num[i] else ""}">{html.escape(_value(v, cols[i].get("kind")))}</td>'
                                    for i, v in enumerate(r)) + "</tr>" for r in rows)
    tot = totals(t)
    foot = ("<tfoot><tr class='total'>" + "".join(
        f'<td class="{"n" if num[i] else ""}">{html.escape(_value(v, cols[i].get("kind")) if not isinstance(v, str) else v)}</td>'
        for i, v in enumerate(tot)) + "</tr></tfoot>") if tot else ""
    said = f"{len(rows):,} row{'s' if len(rows) != 1 else ''}"
    if t.get("cut"):
        said += f" — the first {len(rows):,}; there are more. Filter the report to print the rest."
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title><style>{_PAGED_CSS}</style></head>"
            f"<body><h1>{html.escape(title)}</h1><p>{html.escape(filters_text)}</p><p>{html.escape(t.get('how') or '')}</p>"
            f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody>{foot}</table>"
            f"<p class='more'>{html.escape(said)}</p></body></html>")


def make(fmt: str, title: str, result: dict[str, Any], *, who: str, fresh: str, filters_text: str,
         tile_id: str | None = None, complete: Callable[..., str] | None = None) -> bytes:
    """One file in `fmt` for a board's (or one report's) result."""
    if fmt not in FORMATS:
        raise ValueError(f"Data Studio cannot export {fmt}.")
    foot = footer(who, fresh)
    result = {**result, "tiles": [still(t) for t in result.get("tiles") or []]}
    if tile_id:
        result = {**result, "tiles": [t for t in result.get("tiles") or [] if t.get("id") == tile_id]}
    if fmt == "csv":
        tile = next((t for t in result.get("tiles") or [] if t.get("kind") == "report" and not t.get("error")), None)
        if tile is None:
            raise ValueError("There are no rows to put in a CSV.")
        return to_csv(tile)
    if fmt == "xlsx":
        return to_xlsx(title, result, foot=foot)
    if fmt == "pptx":
        return to_pptx(title, result, foot=foot, lines=takeaways(result, complete))
    if fmt == "paged":
        tile = next((t for t in result.get("tiles") or [] if t.get("kind") == "report" and not t.get("error")), None)
        if tile is None:
            raise ValueError("There are no rows to print.")
        name = title if len(result.get("tiles") or []) == 1 else f"{title} — {tile.get('title') or ''}".rstrip(" —")
        return render(paged_html(name, tile, filters_text=filters_text), "pdf", header=name, footer=foot,
                      landscape=len(tile.get("columns") or []) > 6)
    return render(board_html(title, result, filters_text=filters_text, foot=foot), fmt)
