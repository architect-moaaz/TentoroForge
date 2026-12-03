"""The account menu and the bell's panel stay on the screen wherever the frame
puts them (2026-12-04).

Both opened downward and lined up with their button's right edge — right for a
top bar, wrong at the foot of a side rail: in NGage (6syqqixq) the account menu
opened below the screen and past its left edge, and the rail's scrolling
clipped the rest to a blank box. They now open in `AnchoredPanel`, placed
against the window by `anchorPlace.place` and drawn into <body>.

Proven in a browser the same day with the real components at the foot of a
left rail: both panels opened upward, inside the window, and a press inside a
panel did not close it.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DASH = ROOT / "templates" / "app-foundation" / "src" / "app" / "(dashboard)"


def _place(anchor: tuple[float, float, float, float], panel: tuple[int, int], view: tuple[int, int]) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    left, top, right, bottom = anchor
    script = (f"import {{ place }} from {json.dumps(str(DASH / 'anchorPlace.ts'))};"
              f"const a = {{ left: {left}, top: {top}, right: {right}, bottom: {bottom}, "
              f"width: {right - left}, height: {bottom - top} }};"
              f"console.log(JSON.stringify(place(a, {{ width: {panel[0]}, height: {panel[1]} }}, "
              f"{{ width: {view[0]}, height: {view[1]} }})));")
    out = subprocess.run([node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0 and "strip-types" in out.stderr:
        pytest.skip("this node cannot strip types")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_at_the_foot_of_a_left_rail_it_opens_upward_from_the_buttons_left_edge():
    p = _place((96, 708, 267, 744), (240, 180), (1024, 768))
    assert "bottom" in p and "top" not in p                 # upward
    assert p["bottom"] == 768 - 708 + 8 and p["left"] == 96  # just above the chip, from its left edge
    assert p["left"] + p["width"] <= 1024 - 8


def test_in_a_top_bars_corner_it_opens_downward_lined_up_with_the_right_edge():
    p = _place((940, 12, 1010, 48), (240, 300), (1024, 768))
    assert p["top"] == 56 and p["left"] == 1010 - 240


def test_it_never_leaves_the_window():
    p = _place((2, 700, 40, 740), (352, 400), (360, 760))           # a phone, a wide panel
    assert p["left"] >= 8 and p["left"] + p["width"] <= 360 - 8
    assert p["maxHeight"] <= 700 - 8 - 8                            # scrolls within the space above


def test_both_popovers_open_in_it_and_are_not_absolutely_placed_any_more():
    for name in ("AccountMenu.tsx", "NotificationBell.tsx"):
        text = (DASH / name).read_text()
        assert "<AnchoredPanel" in text, name
        assert "absolute right-0 z-50 mt-2" not in text and "absolute z-50 mt-2" not in text, name
        assert "panel.current?.contains" in text, name      # a press inside the panel is not "away"
    assert "createPortal" in (DASH / "AnchoredPanel.tsx").read_text()


def test_an_app_already_built_gets_it_with_its_frame():
    from services.smith.frame_change import FRAME_PARTS
    from services.smith.sync_app import FRAME_FILES
    for rel in ("src/app/(dashboard)/AnchoredPanel.tsx", "src/app/(dashboard)/anchorPlace.ts"):
        assert rel in FRAME_FILES and rel in FRAME_PARTS


def test_the_name_has_room_in_the_rail():
    text = (DASH / "AccountMenu.tsx").read_text()
    assert "max-w-[20ch] truncate" in text and "max-w-[12ch]" not in text
