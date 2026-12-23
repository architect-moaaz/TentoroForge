"""A custom chart (plan 2026-12-23 part I): an ECharts option written as JSON and bound to the answer's columns.

No code runs. JSON holds no functions, and ECharts never evaluates a string. What this cleans away is what could
still reach past the chart: a picture or link fetched from another host (a symbol, a background or a texture
naming a URL would send the request, and with it whatever the author put in the address), an HTML tooltip (the
chart draws its tooltips as text instead), parts that load other things (`graphic`, `geo`, `media`, `timeline`,
`toolbox`), and the author's own data (the answer's rows are the chart's dataset, read with the reader's row rules,
so a custom chart can show no more than a table would).

A series is bound with `encode`, naming the answer's columns by key or by label: `{"x": "Region", "y": "Revenue"}`.
"""
from __future__ import annotations

import json
from typing import Any

MAX_BYTES = 20_000
MAX_DEPTH = 8
MAX_SERIES = 12
TOP = frozenset({"title", "legend", "grid", "xAxis", "yAxis", "polar", "radiusAxis", "angleAxis", "radar", "tooltip",
                 "visualMap", "series", "color", "backgroundColor", "textStyle", "dataZoom", "singleAxis", "parallel",
                 "parallelAxis", "calendar", "aria", "animation", "animationDuration", "darkMode"})
SERIES = frozenset({"bar", "line", "pie", "scatter", "effectScatter", "radar", "funnel", "gauge", "heatmap", "boxplot",
                    "candlestick", "pictorialBar", "themeRiver", "parallel"})
#: Never inside a series: its own rows (the answer's are bound), or a link out
DROPPED = frozenset({"data", "dataset", "datasetIndex", "datasetId", "link", "sublink", "target", "subtarget", "url"})


class VisualProblem(ValueError):
    pass


def _safe_text(s: str, where: str) -> str:
    low = s.strip().lower()
    if low.startswith("path://"):
        return s                      # an SVG path drawn on the chart: nothing is fetched
    if "://" in low or low.startswith(("image:", "data:", "javascript:", "//")) or "url(" in low:
        raise VisualProblem(f"{where} names a link or a picture. A custom chart draws only from the answer; "
                            "take out the address.")
    return s[:500]


def _walk(v: Any, where: str, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise VisualProblem("The chart's settings are nested too deep.")
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if not isinstance(k, str) or k.startswith("_"):
                continue
            if k in DROPPED or k == "renderMode":
                continue
            out[k] = _walk(x, f"{where}.{k}", depth + 1)
        return out
    if isinstance(v, list):
        return [_walk(x, f"{where}[{i}]", depth + 1) for i, x in enumerate(v[:200])]
    if isinstance(v, str):
        return _safe_text(v, where)
    if isinstance(v, bool) or v is None or isinstance(v, (int, float)):
        return v
    raise VisualProblem(f"{where} is not a value a chart setting can be.")


def clean(option: Any) -> dict[str, Any]:
    """The option as it is kept: allowed parts only, every series a known kind bound by `encode`, nothing fetched."""
    if isinstance(option, str):
        try:
            option = json.loads(option)
        except ValueError as exc:
            raise VisualProblem(f"That is not JSON: {exc}.") from exc
    if not isinstance(option, dict):
        raise VisualProblem("A custom chart is an ECharts option: a JSON object with a `series` list.")
    if len(json.dumps(option, default=str)) > MAX_BYTES:
        raise VisualProblem(f"A custom chart's settings stop at {MAX_BYTES // 1000} KB.")
    unknown = sorted(k for k in option if k not in TOP)
    if unknown:
        raise VisualProblem(f"A custom chart can't use {', '.join(unknown)}. It can use {', '.join(sorted(TOP))}.")
    out = _walk(option, "option", 0)
    series = out.get("series")
    if isinstance(series, dict):
        series = [series]
    if not isinstance(series, list) or not series:
        raise VisualProblem("Say at least one series, such as {\"type\": \"bar\", \"encode\": {\"x\": \"Region\", \"y\": \"Revenue\"}}.")
    if len(series) > MAX_SERIES:
        raise VisualProblem(f"A custom chart draws up to {MAX_SERIES} series.")
    for i, s in enumerate(series):
        if not isinstance(s, dict) or s.get("type") not in SERIES:
            raise VisualProblem(f"Series {i + 1} needs a type: one of {', '.join(sorted(SERIES))}.")
    out["series"] = series
    return out


def bind(option: dict[str, Any], columns: list[dict[str, Any]]) -> dict[str, Any]:
    """Each `encode` naming a column by its label, named by its key, as the dataset's dimensions are; a name that is
    no column is said, so a chart never quietly draws nothing."""
    by = {str(c["label"]).strip().lower(): c["key"] for c in columns} | {c["key"].lower(): c["key"] for c in columns}

    def key(v: Any) -> Any:
        if isinstance(v, list):
            return [key(x) for x in v]
        if isinstance(v, str):
            k = by.get(v.strip().lower())
            if k is None:
                raise VisualProblem(f"The chart names “{v}”, which this answer has no column for. "
                                    f"It has {', '.join(str(c['label']) for c in columns)}.")
            return k
        return v
    series = []
    for s in option.get("series") or []:
        enc = s.get("encode")
        series.append({**s, "encode": {k: key(v) for k, v in enc.items()}} if isinstance(enc, dict) else s)
    return {**option, "series": series}
