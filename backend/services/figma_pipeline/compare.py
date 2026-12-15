"""Milestone 2: how close is the built page to the Figma picture? Measured by code, not by eye.

The steps, each its own function:

1. `render_react_page`      opens the built page in a headless browser and saves a screenshot.
2. `compare_react_to_figma` lines that screenshot up with Figma's own picture of the frame and
                            measures how alike they are:
     * pixel_match — the share of dots whose colour is nearly the same (a small tolerance,
       because a browser and Figma draw text edges a little differently);
     * ssim        — "structural similarity": compares small patches (brightness, contrast,
       shape) the way an eye does, so a slightly different text edge does not count as a
       different page. 1.0 is identical;
     * worst_regions — the squares that differ most, each named by the Figma layer drawn
       there, so a difference points at what to look at;
     * a diff picture — the design in grey, every different dot in red.

No model and no network (besides the local page): the same two pictures always give the
same numbers. Only Pillow and numpy, both already installed.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

#: Two dots "match" when no colour channel differs by more than this (0-255).
TOLERANCE = 24
#: The side, in px, of the squares the page is cut into to find where it differs.
REGION = 40
#: Patch size for the structural similarity.
SSIM_BLOCK = 8
#: How far (px) a dot may sit from its twin and still match. Figma and a browser draw the
#: same font with edges up to a pixel apart; without this, every word counts as "different"
#: and the score measures font smoothing instead of real mistakes.
SHIFT = 1


@dataclass(frozen=True)
class Region:
    x: int
    y: int
    width: int
    height: int
    mismatch: float          #: share of this square's dots that differ, 0..1
    layer: str = ""          #: the Figma layer drawn here, when the frame is given


@dataclass(frozen=True)
class CompareReport:
    width: int
    height: int
    pixel_match: float       #: share of dots that match, allowing each a `SHIFT`-px nudge, 0..1
    ssim: float              #: structural similarity, 1.0 = identical
    pixel_match_strict: float = 0.0  #: the same with no nudge allowed (every edge counts)
    worst_regions: list[Region] = field(default_factory=list)
    diff_png: str = ""
    #: how long it took; not part of the result, so two equal results compare equal
    seconds: float = field(default=0.0, compare=False)

    def summary(self) -> str:
        return (f"{self.width}x{self.height}: {self.pixel_match:.1%} of dots match "
                f"({self.pixel_match_strict:.1%} strict), similarity {self.ssim:.3f}")


def render_react_page(url: str, width: int, height: int, save_to: str | Path, *, wait_ms: int = 1500) -> Path:
    """Screenshot ``url`` at ``width`` x ``height`` (the frame's size) with a headless Chromium."""
    from playwright.sync_api import sync_playwright

    path = Path(save_to)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": width, "height": height})
            page.goto(url, wait_until="networkidle")
            page.wait_for_timeout(wait_ms)  # web fonts settle
            page.screenshot(path=str(path), clip={"x": 0, "y": 0, "width": width, "height": height})
        finally:
            browser.close()
    return path


def compare_react_to_figma(built_png: str | Path, figma_png: str | Path, *, frame: dict | None = None,
                           diff_to: str | Path | None = None, top: int = 8, shift: int = SHIFT) -> CompareReport:
    """Measure how alike the built page's screenshot and Figma's picture are.

    Both are compared at the Figma picture's size (the built one is cropped or padded
    with white to match). ``frame`` (the Figma JSON) names the layer under each of the
    worst regions."""
    started = time.perf_counter()
    figma = _rgb(figma_png)
    built = _fit(_rgb(built_png), figma.shape)
    h, w = figma.shape[:2]

    strict = _far(built, figma)
    # A dot differs only if it has no near twin within `shift` px in the other picture —
    # checked both ways, so something missing AND something extra are both caught.
    differs = (_far_from_all_near(built, figma, shift) | _far_from_all_near(figma, built, shift)) if shift else strict
    pixel_match = 1.0 - float(differs.mean())
    ssim = _ssim(_grey(figma), _grey(built))
    regions = _worst_regions(differs, top)
    if frame is not None:
        regions = [Region(r.x, r.y, r.width, r.height, r.mismatch,
                          layer_at(frame, r.x + r.width / 2, r.y + r.height / 2)) for r in regions]

    diff_path = ""
    if diff_to is not None:
        diff_path = str(_diff_picture(figma, differs, Path(diff_to)))
    return CompareReport(width=w, height=h, pixel_match=round(pixel_match, 4), ssim=round(ssim, 4),
                         pixel_match_strict=round(1.0 - float(strict.mean()), 4),
                         worst_regions=regions, diff_png=diff_path,
                         seconds=round(time.perf_counter() - started, 3))


def layer_at(frame: dict, x: float, y: float) -> str:
    """The name of the smallest visible Figma layer whose box holds the point (x, y),
    measured from the frame's top-left corner."""
    origin = frame.get("absoluteBoundingBox") or {}
    ox, oy = float(origin.get("x", 0)), float(origin.get("y", 0))
    best: tuple[float, str] | None = None
    stack: list[Any] = [frame]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict) or node.get("visible") is False:
            continue
        box = node.get("absoluteBoundingBox") or {}
        try:
            left, top = float(box["x"]) - ox, float(box["y"]) - oy
            right, bottom = left + float(box["width"]), top + float(box["height"])
        except (KeyError, TypeError, ValueError):
            continue
        if left <= x <= right and top <= y <= bottom:
            area = (right - left) * (bottom - top)
            if best is None or area < best[0]:
                best = (area, str(node.get("name") or node.get("id") or ""))
            stack.extend(node.get("children") or [])
    return best[1] if best else ""


# -- helpers -----------------------------------------------------------------------

def _far(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Where a dot of ``a`` and the dot of ``b`` in the same place differ by more than TOLERANCE."""
    return np.abs(a.astype(np.int16) - b.astype(np.int16)).max(axis=2) > TOLERANCE


def _far_from_all_near(a: np.ndarray, b: np.ndarray, shift: int) -> np.ndarray:
    """Where a dot of ``a`` differs from EVERY dot of ``b`` within ``shift`` px of it."""
    h, w = a.shape[:2]
    pad = np.pad(b, ((shift, shift), (shift, shift), (0, 0)), mode="edge")
    out = np.ones((h, w), dtype=bool)
    for dy in range(2 * shift + 1):
        for dx in range(2 * shift + 1):
            out &= _far(a, pad[dy:dy + h, dx:dx + w])
    return out

def _rgb(path: str | Path) -> np.ndarray:
    """A picture as RGB dots; see-through parts are laid on white, as a page shows them."""
    image = Image.open(path).convert("RGBA")
    white = Image.new("RGBA", image.size, (255, 255, 255, 255))
    return np.asarray(Image.alpha_composite(white, image).convert("RGB"))


def _fit(image: np.ndarray, shape: tuple[int, ...]) -> np.ndarray:
    """``image`` cropped, or padded with white, to ``shape``'s height and width."""
    h, w = shape[:2]
    out = np.full((h, w, 3), 255, dtype=np.uint8)
    ch, cw = min(h, image.shape[0]), min(w, image.shape[1])
    out[:ch, :cw] = image[:ch, :cw]
    return out


def _grey(image: np.ndarray) -> np.ndarray:
    return image.astype(np.float64) @ np.array([0.299, 0.587, 0.114])


def _ssim(a: np.ndarray, b: np.ndarray, block: int = SSIM_BLOCK) -> float:
    """Mean structural similarity over non-overlapping ``block`` x ``block`` patches."""
    h, w = (a.shape[0] // block) * block, (a.shape[1] // block) * block
    if not h or not w:
        return 1.0
    pa = a[:h, :w].reshape(h // block, block, w // block, block).swapaxes(1, 2).reshape(-1, block * block)
    pb = b[:h, :w].reshape(h // block, block, w // block, block).swapaxes(1, 2).reshape(-1, block * block)
    ma, mb = pa.mean(axis=1), pb.mean(axis=1)
    va, vb = pa.var(axis=1), pb.var(axis=1)
    cov = ((pa - ma[:, None]) * (pb - mb[:, None])).mean(axis=1)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    score = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma ** 2 + mb ** 2 + c1) * (va + vb + c2))
    return float(score.mean())


def _worst_regions(differs: np.ndarray, top: int, size: int = REGION) -> list[Region]:
    h, w = differs.shape
    cells: list[Region] = []
    for y in range(0, h, size):
        for x in range(0, w, size):
            cell = differs[y:y + size, x:x + size]
            share = float(cell.mean())
            if share > 0:
                cells.append(Region(x, y, cell.shape[1], cell.shape[0], round(share, 3)))
    # MOST DIFFERING DOTS FIRST, not the highest share: a 1px sliver at the page's
    # edge is 100% "different" and still the least of what is wrong.
    cells.sort(key=lambda r: (-round(r.mismatch * r.width * r.height), r.y, r.x))  # ties by place: stable
    return cells[:top]


def _diff_picture(figma: np.ndarray, differs: np.ndarray, path: Path) -> Path:
    """The design faded to grey, every differing dot painted red."""
    grey = _grey(figma)
    faded = (255 - (255 - grey) * 0.35).astype(np.uint8)
    out = np.stack([faded, faded, faded], axis=2)
    out[differs] = (230, 30, 30)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(out).save(path)
    return path
