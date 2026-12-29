"""A language save changes only what the language needs (review of #98, 2026-12-28).

Adding a language in App settings → Languages, or by asking Smith, wrote the
whole of `src/app/tokens.css` again from the current projector. An app whose
file came from an older Forge got everything the projector had learned since:
a heading scale (sizes, line heights, letter spacing), shadows and motion it
never had, and 11 of 14 headings on 16 pages of a real app changed. What a
language needs there is the face its script is drawn in, and nothing else.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from services import app_languages as L
from services.blueprint import languages as lang
from services.blueprint.service import BlueprintService

# The shape an older Forge wrote: one @import naming every family, a few roles, a body rule, the scripts' rules
# unmarked, and no heading scale. Invented values; the shape is what matters.
OLDER = """/* Generated from the Living Blueprint (designSystem).
   Edit the Blueprint, not this file. */
@import url("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700{arabic}&display=swap");
html:root {{
  --primary: 210 60% 40%;
  --background: 0 0% 100%;
  --radius: 0.5rem;
  --font-body: "Inter", ui-sans-serif, system-ui, sans-serif;
}}
body {{
  font-family: var(--font-body), ui-sans-serif, system-ui, sans-serif;
}}
{arabic_rule}"""
ARABIC_RULE = (':lang(ar), :lang(ar) h1, :lang(ar) h2, :lang(ar) h3, :lang(ar) .font-heading {\n'
               '  font-family: "Noto Sans Arabic", var(--font-body, ui-sans-serif), system-ui, sans-serif;\n}\n')


def _older(with_arabic: bool) -> str:
    return OLDER.format(arabic="&family=Noto+Sans+Arabic:wght@400;500;600;700" if with_arabic else "",
                        arabic_rule=ARABIC_RULE if with_arabic else "")


def _doc(*others: str) -> dict:
    return {"product": {"locale": "en", "languages": list(others)}}


def _app(tmp_path, text: str):
    path = tmp_path / "src/app/tokens.css"
    path.parent.mkdir(parents=True)
    path.write_text(text, "utf-8")
    return path


def _outside_the_marks(text: str) -> str:
    return lang._unmarked(lang._unmarked(text, lang._FACES), lang._SCRIPTS)


@pytest.mark.parametrize("with_arabic", [False, True], ids=["older file", "older file that already loads Arabic"])
def test_a_latin_language_leaves_an_older_tokens_file_byte_for_byte(tmp_path, with_arabic):
    path = _app(tmp_path, _older(with_arabic))
    before = path.read_bytes()
    assert lang.project_script_fonts(_doc("fr"), tmp_path) == []
    assert lang.project_script_fonts(_doc("fr", "de"), tmp_path) == []
    assert path.read_bytes() == before


def test_an_rtl_language_adds_only_its_face_and_taking_it_away_puts_the_file_back(tmp_path):
    path = _app(tmp_path, _older(False))
    before = path.read_text("utf-8")
    assert lang.project_script_fonts(_doc("ar"), tmp_path) == ["src/app/tokens.css"]
    now = path.read_text("utf-8")
    assert _outside_the_marks(now) == before, "nothing of the design's changed"
    assert "family=Noto+Sans+Arabic" in now and ':lang(ar)' in now
    assert now.index("Noto+Sans+Arabic") < now.index("html:root"), "the face's @import comes before every rule"
    assert "--text-h1" not in now and "h1 {" not in now, "no heading scale the file never had"
    assert lang.project_script_fonts(_doc(), tmp_path) == ["src/app/tokens.css"]
    assert path.read_text("utf-8") == before


def test_an_ltr_language_in_another_script_adds_its_face_and_goes_again(tmp_path):
    path = _app(tmp_path, _older(True))
    before = path.read_text("utf-8")
    lang.project_script_fonts(_doc("ar", "hi"), tmp_path)
    now = path.read_text("utf-8")
    assert _outside_the_marks(now) == before
    assert "Noto+Sans+Devanagari" in now and ":lang(hi)" in now
    assert now.count(":lang(ar), ") == 1 and now.count("Noto+Sans+Arabic") == 1, "a script the file already sets is not added twice"
    lang.project_script_fonts(_doc("ar", "hi"), tmp_path)
    assert path.read_text("utf-8") == now, "saved again, nothing moves"
    lang.project_script_fonts(_doc("ar"), tmp_path)
    assert path.read_text("utf-8") == before


def test_the_languages_page_and_smith_both_save_only_the_languages_part(tmp_path):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail")
    svc.save()
    path = _app(tmp_path / "app", _older(False))
    before = path.read_text("utf-8")
    L.set_languages(tmp_path, "en", ["ar", "fr"])
    assert _outside_the_marks(path.read_text("utf-8")) == before
    L.set_languages(tmp_path, "en", ["fr"])
    assert path.read_text("utf-8") == before

    import json as _json
    from services.smith import definition_change as dc
    svc = BlueprintService.load(output_dir=str(tmp_path))
    reply = {"name": "Shop", "description": "", "objectives": [], "locale": "en", "languages": ["fr", "hi"],
             "changed": ["languages"]}
    dc.edit_product(svc, "show it in Hindi too", app_root=str(tmp_path / "app"), client=lambda **k: _json.dumps(reply))
    assert _outside_the_marks(path.read_text("utf-8")) == before and ":lang(hi)" in path.read_text("utf-8")


def test_the_design_projection_writes_the_languages_part_in_the_same_marks(tmp_path):
    from services.blueprint.projection import project_design_tokens
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail")
    svc.doc.setdefault("product", {})["languages"] = ["ar"]
    project_design_tokens(svc.doc, tmp_path)
    text = (tmp_path / "src/app/tokens.css").read_text("utf-8")
    assert lang._FACES[0] in text and lang._SCRIPTS[0] in text and text.count(":lang(ar), ") == 1
    svc.doc["product"]["languages"] = []
    lang.project_script_fonts(svc.doc, tmp_path)
    assert ":lang(ar)" not in (tmp_path / "src/app/tokens.css").read_text("utf-8")


# -- the read of an app's words is kept on disk ---------------------------------

def _coded(tmp_path):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail")
    svc.save()
    page = tmp_path / "app/src/app/orders/page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function P() { return <h1>Orders</h1>; }", "utf-8")
    return svc.doc, page


def test_the_read_of_the_words_is_kept_across_a_restart_and_read_again_when_the_code_changes(tmp_path, monkeypatch):
    doc, page = _coded(tmp_path)
    L._SCANNED.clear()
    first = L.scan(tmp_path, doc)
    assert "Orders" in first["words"] and L._kept(tmp_path).is_file()

    L._SCANNED.clear()                                     # a restart: memory gone, the disk kept
    real = subprocess.run
    calls = []
    monkeypatch.setattr(L.subprocess, "run", lambda *a, **k: calls.append(a) or real(*a, **k))
    again = L.scan(tmp_path, doc)
    assert again == first and calls == [], "read from disk, not by the reader"

    import os, time
    page.write_text("export default function P() { return <h1>Orders and returns</h1>; }", "utf-8")
    os.utime(page, (time.time() + 5, time.time() + 5))
    L._SCANNED.clear()
    assert "Orders and returns" in L.scan(tmp_path, doc)["words"] and len(calls) == 1

    L._SCANNED.clear()
    doc.setdefault("product", {})["locale"] = "ar"                       # another primary language reads the code differently
    L.scan(tmp_path, doc)
    assert len(calls) == 2


def test_a_kept_read_that_is_unreadable_is_read_again(tmp_path):
    doc, _page = _coded(tmp_path)
    L._SCANNED.clear()
    L.scan(tmp_path, doc)
    L._kept(tmp_path).write_text("{not json", "utf-8")
    L._SCANNED.clear()
    assert "Orders" in L.scan(tmp_path, doc)["words"]
    assert json.loads(L._kept(tmp_path).read_text("utf-8"))["words"]


def test_a_download_of_the_project_leaves_the_kept_read_out(tmp_path):
    from services.deploy import self_host
    doc, _page = _coded(tmp_path)
    L._SCANNED.clear()
    L.scan(tmp_path, doc)
    kept = L._kept(tmp_path)
    assert kept.is_file() and kept.relative_to(tmp_path).parts[:2] == self_host.CACHE
    assert not self_host.exported(kept.relative_to(tmp_path))
    assert self_host.exported((tmp_path / ".forge/blueprint/current.json").relative_to(tmp_path)), "the Blueprint still goes"
    import io, zipfile
    names = zipfile.ZipFile(io.BytesIO(self_host.zip_bytes(tmp_path, slug="t"))).namelist()
    assert ".forge/blueprint/current.json" in names and not [n for n in names if n.startswith(".forge/cache/")]
