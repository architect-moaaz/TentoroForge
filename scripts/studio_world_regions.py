#!/usr/bin/env python3
"""Country outlines for Data Studio's filled map (plan 2026-12-27, part 7).

Reads a Natural Earth "Admin 0 – Countries" GeoJSON (public domain, naturalearthdata.com) and writes
frontend/public/studio-assets/world-regions.json: one SVG path per country, keyed by the two-letter code Data Studio's
places (backend/services/data_studio/places.py) reads (land it has no code for is keyed "~<name>", drawn but never
filled), in a plain longitude/latitude frame of 360 by 180 (x = lng + 180,
y = 90 − lat), simplified and rounded so the file stays small.

    python3 scripts/studio_world_regions.py <natural-earth-admin0.geojson>
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend"))

from services.data_studio import places  # noqa: E402

OUT = ROOT / "frontend" / "public" / "studio-assets" / "world-regions.json"
TOLERANCE = 0.18           # degrees: what a country's edge may move when simplified
SMALLEST = 0.05            # square degrees: an island smaller than this is left out (its country keeps its mainland)


def _dp(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas–Peucker, without recursion."""
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5 or 1e-12
        far, at = 0.0, -1
        for i in range(a + 1, b):
            x0, y0 = pts[i]
            d = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / norm
            if d > far:
                far, at = d, i
        if far > tol and at > 0:
            keep[at] = True
            stack += [(a, at), (at, b)]
    return [p for p, k in zip(pts, keep) if k]


def _area(ring: list[tuple[float, float]]) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]))) / 2


def _path(geom: dict) -> str:
    polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
    out = []
    for poly in polys:
        for k, ring in enumerate(poly):
            pts = [(round(x + 180, 1), round(90 - y, 1)) for x, y in ring]
            if k == 0 and _area(pts) < SMALLEST and len(polys) > 1:
                break                                  # a speck of an island: its holes go with it
            # a ring ends where it starts, so it is simplified as two halves split at its point farthest from the start
            open_ = pts[:-1] if pts[0] == pts[-1] else pts
            if len(open_) < 3:
                continue
            far = max(range(len(open_)), key=lambda i: (open_[i][0] - open_[0][0]) ** 2 + (open_[i][1] - open_[0][1]) ** 2)
            ring_ = _dp(open_[:far + 1], TOLERANCE)[:-1] + _dp(open_[far:] + [open_[0]], TOLERANCE)[:-1]
            if len(ring_) < 3:
                continue
            out.append("M" + "L".join(f"{x:g},{y:g}" for x, y in ring_) + "Z")
    return "".join(out)


def main(src: str) -> None:
    by_iso3 = {iso3: code for code, (_name, iso3, _lat, _lng) in places.BY_CODE.items()}
    regions: dict[str, str] = {}
    missed = []
    for f in json.load(open(src))["features"]:
        p = f["properties"]
        code = p.get("iso_a2") if p.get("iso_a2") not in (None, "-99") else None
        code = code if code in places.BY_CODE else by_iso3.get(p.get("adm0_a3") or "") or by_iso3.get(p.get("iso_a3") or "")
        code = code or ("XK" if p.get("adm0_a3") == "KOS" else None)
        if not code:
            # land Data Studio has no code for (Greenland, Western Sahara…): drawn, never filled
            missed.append(p.get("name"))
            code = "~" + str(p.get("name") or len(missed))
        d = _path(f["geometry"])
        if d:
            regions[code] = regions.get(code, "") + d
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "source": "Natural Earth, Admin 0 – Countries, 1:110m (public domain, naturalearthdata.com); simplified",
        "frame": "x = longitude + 180, y = 90 - latitude, 360 by 180", "regions": dict(sorted(regions.items())),
    }, separators=(",", ":")))
    print(f"{len(regions)} shapes, {OUT.stat().st_size // 1024} KB; land with no code: {', '.join(m for m in missed if m) or 'none'}")


if __name__ == "__main__":
    main(sys.argv[1])
