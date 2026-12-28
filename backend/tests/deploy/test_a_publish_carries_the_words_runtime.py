"""A publish carries `ViewerTime` and the `@/sdk/i18n` it imports together, and
the language list that file imports, to an app built before them (review of
#98). 40 of 49 apps on the UAT host had an i18n without `DrawnWords`, and 22
had no `src/lib/languages.ts`; the SDK refresh that brings both swallows its
errors, so a failure there would have shipped a root layout that cannot build.
"""
from __future__ import annotations

import json
from pathlib import Path

from services.blueprint.languages import ensure_languages_module
from services.deploy import vercel_provider as vp

OLD_I18N = '''"use client";
import { LANGUAGES, PRIMARY } from "@/lib/languages";
export function useT() { return (t: string) => t; }
export function LanguageSwitch() { return null; }
'''
LAYOUT = '''import { ViewerTime } from "@/components/ViewerTime";
export default function RootLayout({ children }) {
  return (
    <html lang="{lang}" dir="{dir}">
      <body>
        <ViewerTime />
        {children}
      </body>
    </html>
  );
}
'''


def _old_app(root: Path, lang: str = "en", dir_: str = "ltr") -> Path:
    (root / "src/sdk").mkdir(parents=True)
    (root / "src/app").mkdir(parents=True)
    (root / "src/sdk/i18n.tsx").write_text(OLD_I18N, "utf-8")
    (root / "src/app/layout.tsx").write_text(LAYOUT.replace("{lang}", lang).replace("{dir}", dir_), "utf-8")
    return root


def test_viewer_time_and_the_i18n_it_imports_go_together(tmp_path):
    app = _old_app(tmp_path / "app")
    vp._refresh_platform_files(app)
    viewer = (app / "src/components/ViewerTime.tsx").read_text()
    i18n = (app / "src/sdk/i18n.tsx").read_text()
    assert 'import { DrawnWords } from "@/sdk/i18n";' in viewer and "<DrawnWords />" in viewer
    assert "export function DrawnWords()" in i18n and i18n == (vp._TEMPLATE_FOUNDATION_DIR / "src/sdk/i18n.tsx").read_text()
    # …and the list it imports, though no Blueprint could be read: the layout's own language, alone.
    ts = (app / "src/lib/languages.ts").read_text()
    assert 'export const PRIMARY: string = "en";' in ts and '"dir": "ltr"' in ts


def test_the_list_comes_from_the_blueprint_when_there_is_one(tmp_path):
    app = _old_app(tmp_path / "app")
    (tmp_path / ".forge/blueprint").mkdir(parents=True)
    (tmp_path / ".forge/blueprint/current.json").write_text(json.dumps({"product": {"locale": "ar", "languages": ["en"]}}))
    assert vp._ensure_languages(app) is True
    ts = (app / "src/lib/languages.ts").read_text()
    assert 'PRIMARY: string = "ar"' in ts and '"tag": "en"' in ts


def test_without_a_blueprint_the_layouts_language_is_kept(tmp_path):
    app = _old_app(tmp_path / "app", lang="ar", dir_="rtl")
    assert ensure_languages_module(app) == ["src/lib/languages.ts"]
    assert 'PRIMARY: string = "ar"' in (app / "src/lib/languages.ts").read_text()
    assert 'lang="ar" dir="rtl"' in (app / "src/app/layout.tsx").read_text()       # the layout is not touched


def test_a_list_already_there_is_never_touched(tmp_path):
    app = _old_app(tmp_path / "app")
    (app / "src/lib").mkdir(parents=True)
    (app / "src/lib/languages.ts").write_text("// the projection's\n", "utf-8")
    assert vp._ensure_languages(app) is False and ensure_languages_module(app, {"product": {"locale": "fr"}}) == []
    assert (app / "src/lib/languages.ts").read_text() == "// the projection's\n"
