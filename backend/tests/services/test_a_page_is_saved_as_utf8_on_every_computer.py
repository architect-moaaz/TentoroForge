"""The React editor saved a page with `write_text(code)`: no encoding, so Windows used its own. A dash in a page ("No boards yet — create…")
became the single byte 0x97, and the web build refused the file ("stream did not contain valid UTF-8"): /boards, /boards/new and /account
answered 500 (2026-11-30). Every read and write of a page's code names its encoding."""
from __future__ import annotations

import re
from pathlib import Path

EDITOR = Path(__file__).resolve().parents[2] / "services" / "react_editor"


def test_every_read_and_write_of_a_pages_code_names_utf8():
    for name in ("jit.py", "service.py"):
        text = (EDITOR / name).read_text(encoding="utf-8")
        assert not re.search(r"\.read_text\(\)", text), f"{name}: a read with the computer's own encoding"
        assert not re.search(r"\.write_text\((?:annotated|annotated_part|load|code)\)", text), \
            f"{name}: a write with the computer's own encoding"
