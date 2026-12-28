"""A text written with a code is listed as the page shows it (review of #98).

`<p>Don&apos;t</p>` shows "Don't": JSX decodes the XHTML named codes and the
`&#…;` numbers in the text between tags and in a quoted attribute. The words
reader read the raw source, so the text was listed as `Don&apos;t`, and a
translation saved for it never matched what the page shows. A translation kept
under the old spelling is carried to the text the page shows.
"""
from __future__ import annotations

import json
import re
import subprocess
from html.entities import name2codepoint

from services import app_languages as L
from services.blueprint import languages as lang
from services.blueprint.service import BlueprintService
from services.drawn import words as drawn_words

SCRIPT = L._SCRIPT


def _read(code: str) -> list[str]:
    out = subprocess.run(["node", str(SCRIPT)], input=json.dumps([{"id": "a", "code": code}]), capture_output=True,
                         text=True, check=True, cwd=str(SCRIPT.parent))
    return json.loads(out.stdout)["a"]


def test_the_reader_decodes_what_jsx_decodes_and_nothing_else():
    got = _read('const x = <div title="Mom&apos;s" placeholder="A &amp; B"><p>Don&apos;t &amp; won&#39;t &#x2014; ok '
                '&bogus;</p>{"Tom &amp; Jerry"}<b>{ok ? "It&apos;s" : "No"}</b></div>;')
    assert "Mom's" in got and "A & B" in got and "Don't & won't — ok &bogus;" in got
    assert "Tom &amp; Jerry" in got and "It&apos;s" in got, "a string inside {} is shown as written"


def test_the_reader_knows_the_same_codes_as_jsx():
    names = dict(re.findall(r"(\w+):(\d+)", re.search(r'new Map\("([^"]+)"', SCRIPT.read_text("utf-8")).group(1)))
    assert {k: int(v) for k, v in names.items()} == {**name2codepoint, "apos": 39}
    assert lang.jsx_decoded("browser&apos;s &#8212; &eacute; &nope;") == "browser's — é &nope;"


def _app(tmp_path, view: str, words: dict | None = None):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail")
    svc.doc.setdefault("product", {}).update({"locale": "en", "languages": ["ar"], **({"words": words} if words else {})})
    svc.save()
    page = tmp_path / "app/src/app/help/page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text(view, "utf-8")
    L._SCANNED.clear()
    return svc


def test_a_translation_kept_under_the_old_spelling_is_carried_to_the_text_the_page_shows(tmp_path):
    _app(tmp_path, "export default function P() { return <><p>You&apos;re offline</p><p>Saved</p></>; }",
         {"ar": {"You&apos;re offline": "أنت غير متصل", "Saved": "تم الحفظ"}})
    rows = {r["source"]: r for r in L.words(tmp_path, "ar")["rows"]}
    assert rows["You're offline"]["text"] == "أنت غير متصل" and not rows["You're offline"].get("gone")
    assert "You&apos;re offline" not in rows, "not listed again as a word the app no longer shows"
    L.set_words(tmp_path, "ar", {"Saved": "حُفظ"})
    kept = BlueprintService.load(output_dir=str(tmp_path)).doc["product"]["words"]["ar"]
    assert kept == {"You're offline": "أنت غير متصل", "Saved": "حُفظ"}, "the next save keeps it under the shown text"


def test_the_page_finds_a_translation_kept_under_the_old_spelling_before_any_save(tmp_path):
    doc = {"product": {"locale": "en", "languages": ["ar"], "words": {"ar": {"browser&apos;s menu": "قائمة المتصفح"}}}}
    lang.project_languages(doc, tmp_path)
    table = json.loads((tmp_path / "public/words/ar.json").read_text("utf-8"))
    assert table["browser's menu"] == "قائمة المتصفح"


def test_a_shown_text_with_its_own_translation_keeps_it(tmp_path):
    assert lang.respelled({"It&apos;s": "old", "It's": "new"}) == {"It's": "new"}


def test_smith_does_not_ask_again_for_a_word_kept_under_the_old_spelling():
    doc = {"product": {"words": {"ar": {"Don&apos;t": "لا"}}},
           "drawnViews": [{"code": "export default function V() { return <p>Don&apos;t</p>; }"}]}
    assert "Don't" in drawn_words.shown_words(doc)
    assert drawn_words.untranslated(doc, "ar") == []
