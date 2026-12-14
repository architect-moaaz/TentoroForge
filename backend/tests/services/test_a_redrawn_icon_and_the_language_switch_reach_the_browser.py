"""Two things a browser kept wrong after the app had changed (DITANS QA,
2026-12-14).

57B6 — the tab icon stayed the old monogram for weeks after the icons were
redrawn with the owner's logo: the shell worker keeps the icons cache-first
under a cache name made from the manifest and the icon PATHS, and a redraw
changes neither. The name now reads the pictures too.

4F70 — in Arabic the language switch read "الإنجليزية | العربية": the word
table translates every text of the page, the switch's "English" with it. Each
language now says its own name in its own script."""
from __future__ import annotations

import re
from pathlib import Path

from services.blueprint import projection
from services.blueprint.projection import project_pwa

ROOT = Path(__file__).resolve().parents[2]
DOC = {"application": {"name": "Field Crew"}, "mobile": {}, "designSystem": {}, "roles": [{"id": "ROLE-001", "name": "Worker"}]}


def _version(root: Path) -> str:
    m = re.search(r'const VERSION = "([0-9a-f]+)"', (root / "public/sw.js").read_text())
    assert m, "the worker names its cache"
    return m.group(1)


def test_the_same_icons_keep_the_same_cache_name(tmp_path):
    project_pwa(DOC, tmp_path / "a")
    project_pwa(DOC, tmp_path / "b")
    assert _version(tmp_path / "a") == _version(tmp_path / "b")


def test_a_redrawn_icon_under_the_same_name_changes_the_cache_name(tmp_path, monkeypatch):
    project_pwa(DOC, tmp_path / "before")
    drawn = projection._render_icon

    def redrawn(dest, size, **kw):           # the owner's logo arrives: same files, other pictures
        drawn(dest, size, **{**kw, "bg_hex": "#0443fa"})

    monkeypatch.setattr(projection, "_render_icon", redrawn)
    project_pwa(DOC, tmp_path / "after")
    before, after = tmp_path / "before/public", tmp_path / "after/public"
    assert (before / "manifest.webmanifest").read_text() == (after / "manifest.webmanifest").read_text(), "nothing but the pictures changed"
    assert (before / "icons/icon-192.png").read_bytes() != (after / "icons/icon-192.png").read_bytes()
    assert _version(tmp_path / "before") != _version(tmp_path / "after"), "the old icons would be served from the cache"


def test_the_language_switch_is_never_translated():
    src = (ROOT / "templates/app-foundation/src/sdk/i18n.tsx").read_text()
    head, switch = src.split("export function LanguageSwitch", 1)
    switch = switch[: switch.index("\n}\n")]
    assert 'translate="no"' in switch, "each language keeps its own name"
    assert "[translate='no']" in head, "the word table passes over it"
