"""App settings → Languages (2026-12-28): the languages an app is shown in, and
every word it shows in each — read from the app as it is (its pages, frame,
menu and choices), typed, read from a spreadsheet or filled by the AI, each a
Blueprint version projected into the app at once. What a page says itself in
`t({ en, ar })` counts as translated, and nothing typed is replaced.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from services import app_languages as L
from services.blueprint.service import BlueprintService

PAGE = '''"use client";
import { useT } from "@/sdk/i18n";
export default function Orders() {
  const t = useT();
  return (
    <div>
      <h1>{t({ en: "Orders", ar: "الطلبات" })}</h1>
      <button>{t({ en: "Save", ar: "حفظ" })}</button>
      <p>No orders yet</p>
      <input placeholder="Search orders" />
      <span className="text-sm">{3}</span>
    </div>
  );
}
'''
LAYOUT = '''export default function RootLayout({ children }) {
  return (
    <html
      lang="en"
      dir="ltr"
      suppressHydrationWarning
    >
      <body>{children}</body>
    </html>
  );
}
'''


@pytest.fixture
def app(tmp_path: Path) -> Path:
    L._SCANNED.clear()
    L._JOBS.clear()
    svc = BlueprintService.create(output_dir=tmp_path, app_id="shop", name="Corner Shop", domain="retail")
    svc.doc["data"] = {"entities": [{"id": "ENTITY-001", "name": "Order", "table": "orders", "fields": [
        {"name": "status", "type": "enum", "enumValues": ["Open", "Shipped"]}]}]}
    svc.save()
    root = tmp_path / "app"
    (root / "src/app/(dashboard)/orders").mkdir(parents=True)
    (root / "src/app/(dashboard)/orders/page.tsx").write_text(PAGE, "utf-8")
    (root / "src/app/layout.tsx").write_text(LAYOUT, "utf-8")
    (root / "src/app/api/orders").mkdir(parents=True)
    (root / "src/app/api/orders/route.tsx").write_text('export const GET = () => <p>Server only</p>;', "utf-8")
    # "Save" is translated by the orders page itself, and shown as it is on this built-in toolbar.
    (root / "src/components").mkdir(parents=True)
    (root / "src/components/Toolbar.tsx").write_text("export const Toolbar = () => <button>Save</button>;", "utf-8")
    (root / "src/schemas").mkdir(parents=True)
    (root / "src/schemas/shell.json").write_text(json.dumps({"nav": [{"label": "Customers", "href": "/customers"}]}), "utf-8")
    return tmp_path


def _doc(out: Path) -> dict:
    return BlueprintService.load(output_dir=str(out)).doc


def test_tags_are_tidied_and_nonsense_refused():
    assert L.tidy_tag("pt_br") == "pt-BR" and L.tidy_tag("ZH-hant") == "zh-Hant" and L.tidy_tag("fil") == "fil"
    assert L.tidy_tag("Arabic") == "" and L.tidy_tag("") == "" and L.tidy_tag("en-") == ""


def test_languages_are_set_as_a_version_and_reach_the_app(app):
    before = _doc(app)["version"]
    out = L.set_languages(app, "en", ["ar", "fr", "AR"])
    doc = _doc(app)
    assert doc["product"]["locale"] == "en" and doc["product"]["languages"] == ["ar", "fr"]
    assert doc["version"] == before + 1
    assert [r["tag"] for r in out["languages"]] == ["ar", "fr"] and out["languages"][0]["dir"] == "rtl"
    ts = (app / "app/src/lib/languages.ts").read_text()
    assert '"tag": "ar"' in ts and '"dir": "rtl"' in ts
    # The same again changes nothing.
    assert L.set_languages(app, "en", ["ar", "fr"])["said"] == "Nothing changed."
    assert _doc(app)["version"] == before + 1


def test_a_new_primary_language_relays_the_pages_lang_and_dir(app):
    L.set_languages(app, "ar", ["en"])
    layout = (app / "app/src/app/layout.tsx").read_text()
    assert 'lang="ar"' in layout and 'dir="rtl"' in layout and 'lang="en"' not in layout
    L.set_languages(app, "en", ["ar"])
    layout = (app / "app/src/app/layout.tsx").read_text()
    assert 'lang="en"' in layout and 'dir="ltr"' in layout


def test_a_refused_change_says_why(app):
    with pytest.raises(L.LanguagesRefused, match="not a language tag"):
        L.set_languages(app, "English", [])
    with pytest.raises(L.LanguagesRefused, match="same language"):
        L.set_languages(app, "en", ["pt", "pt-BR"])
    with pytest.raises(L.LanguagesRefused, match="at most"):
        L.set_languages(app, "en", ["ar", "fr", "de", "es", "it", "nl", "sv", "da", "fi", "pl", "cs", "ro", "hu"])
    L.set_languages(app, "en", ["ar"])
    with pytest.raises(L.LanguagesRefused) as no:
        L.words(app, "de")
    assert no.value.status == 404


def test_every_word_the_app_shows_is_listed_with_the_pages_own(app):
    L.set_languages(app, "en", ["ar"])
    view = L.words(app, "ar")
    rows = {r["source"]: r for r in view["rows"]}
    # Its page, its placeholder, its menu and its choices; not a server route, not a number.
    assert {"Orders", "No orders yet", "Search orders", "Customers", "Open", "Shipped"} <= set(rows)
    assert "Server only" not in rows and "3" not in rows
    assert rows["Orders"]["page"] == "الطلبات" and rows["Orders"]["text"] == ""
    assert rows["No orders yet"]["where"] == ["/orders"] and rows["Customers"]["where"] == ["Menu and frame"]
    # The page's own translation counts: "Orders" is not missing.
    assert "Orders" not in L.untranslated(app, _doc(app), "ar")
    assert view["missing"] == view["total"] - 1
    assert L.view(app)["words"]["missing"]["ar"] == view["missing"]


def test_typed_words_are_one_version_and_reach_the_app(app):
    L.set_languages(app, "en", ["ar"])
    before = _doc(app)["version"]
    out = L.set_words(app, "ar", {"No orders yet": "  لا طلبات بعد ", "Customers": "العملاء", "Unknown": ""})
    assert out["saved"] == 2 and out["removed"] == 0 and out["skipped"] == 0 and out["version"] == before + 1
    doc = _doc(app)
    assert doc["product"]["words"]["ar"] == {"No orders yet": "لا طلبات بعد", "Customers": "العملاء"}
    assert json.loads((app / "app/public/words/ar.json").read_text())["Customers"] == "العملاء"
    # A blank removes the word.
    L.set_words(app, "ar", {"Customers": ""})
    assert "Customers" not in _doc(app)["product"]["words"]["ar"]
    assert L.set_words(app, "ar", {"No orders yet": "لا طلبات بعد"})["said"] == "Nothing changed."


def test_a_word_the_page_translates_itself_is_skipped_and_said(app):
    """The page's own wins (review of #98): a word typed for one would change
    nothing shown, so it is not saved, and the save says so."""
    L.set_languages(app, "en", ["ar"])
    before = _doc(app)["version"]
    out = L.set_words(app, "ar", {"Orders": "الطلبيات"})
    assert out["saved"] == 0 and out["skipped"] == 1 and out["version"] is None
    assert "1 word the page translates itself was skipped" in out["said"] and "asking Smith" in out["said"]
    assert _doc(app)["version"] == before and "Orders" not in ((_doc(app)["product"].get("words") or {}).get("ar") or {})
    # The page's own text, sent back unchanged (as a downloaded spreadsheet does), is neither saved nor counted.
    out = L.set_words(app, "ar", {"Orders": "الطلبات", "Open": "مفتوح"})
    assert out["saved"] == 1 and out["skipped"] == 0
    assert {r["source"]: r for r in L.words(app, "ar")["rows"]}["Orders"] == {
        "source": "Orders", "where": ["/orders"], "text": "", "page": "الطلبات"}
    # And from a spreadsheet.
    got = L.read_sheet(app, "en,ar\nOrders,الطلبيات\nShipped,تم الشحن\n")
    assert got["saved"] == 1 and got["pageOwn"] == 1 and "1 word the page translates itself was skipped" in got["said"]


def test_the_spreadsheet_goes_out_and_comes_back(app):
    L.set_languages(app, "en", ["ar", "fr"])
    L.set_words(app, "fr", {"Customers": "Clients"})
    name, text = L.sheet(app)
    assert name == "Corner-Shop-words.csv" and text.startswith("\ufeff")
    rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    assert rows[0] == ["en", "ar", "fr", "Where it shows"]
    by = {r[0]: r for r in rows[1:]}
    assert by["Customers"][2] == "Clients" and by["Orders"][1] == "الطلبات"      # the page's own, filled in
    back = io.StringIO()
    w = csv.writer(back)
    w.writerow(["en", "fr", "ar"])
    w.writerow(["Customers", "", "العملاء"])          # an empty cell changes nothing
    w.writerow(["Shipped", "Expédiée", ""])
    w.writerow(["Not in the app", "x", "y"])
    out = L.read_sheet(app, back.getvalue())
    assert out["saved"] == 2 and out["skipped"] == 1 and out["languages"] == ["ar", "fr"]
    words = _doc(app)["product"]["words"]
    assert words["fr"] == {"Customers": "Clients", "Shipped": "Expédiée"} and words["ar"] == {"Customers": "العملاء"}
    with pytest.raises(L.LanguagesRefused, match="first row"):
        L.read_sheet(app, "de,fr\nHallo,Salut\n")


def test_the_ai_fills_only_the_words_with_none(app):
    L.set_languages(app, "en", ["ar"])
    L.set_words(app, "ar", {"Customers": "الزبائن"})
    asked: list[list[str]] = []

    def client(*, system, user, schema):
        sent = json.loads(user.split("\n", 1)[1])
        asked.append(sent)
        # It answers for a typed word too: that answer is not kept.
        return SimpleNamespace(text=json.dumps({"words": [{"source": w, "text": f"«{w}»"} for w in [*sent, "Customers"]]}))

    done = L.start_translation(app, "ar", client=client, wait=True)
    assert done == L.job(app) and done["languages"] == ["ar"] and done["words"] == len(asked[0])
    assert done["state"] == "done" and "Translated" in done["said"]
    sent = set(asked[0])
    assert "Customers" not in sent and "Orders" not in sent and {"No orders yet", "Open"} <= sent
    table = _doc(app)["product"]["words"]["ar"]
    assert table["Customers"] == "الزبائن" and table["No orders yet"] == "«No orders yet»"
    with pytest.raises(L.LanguagesRefused, match="already has a translation"):
        L.start_translation(app, "ar", client=client)


def test_one_translation_at_a_time(app):
    L.set_languages(app, "en", ["ar"])
    L._JOBS[str(Path(app).resolve())] = {"state": "running"}
    with pytest.raises(L.LanguagesRefused) as busy:
        L.start_translation(app, "ar", client=lambda **k: None)
    assert busy.value.status == 409


def test_what_is_saved_while_the_model_answers_is_kept(app):
    """The model takes minutes. A word typed in the settings and another change
    to the Blueprint in that time both survive the translation's commit."""
    L.set_languages(app, "en", ["ar"])
    saved = []

    def client(*, system, user, schema):
        sent = json.loads(user.split("\n", 1)[1])
        if not saved:      # while the model is answering
            L.set_words(app, "ar", {"No orders yet": "كتبه شخص"})
            svc = BlueprintService.load(output_dir=str(app))
            before = svc.snapshot()
            svc.doc["application"]["description"] = "changed while the model ran"
            svc.commit(user_request="another change", smith_interpretation="x", before=before, affected=[])
            saved.append(True)
        return SimpleNamespace(text=json.dumps({"words": [{"source": w, "text": f"«{w}»"} for w in sent]}))

    done = L.start_translation(app, "ar", client=client, wait=True)
    assert done["state"] == "done", done
    doc = _doc(app)
    assert doc["application"]["description"] == "changed while the model ran"
    table = doc["product"]["words"]["ar"]
    assert table["No orders yet"] == "كتبه شخص"          # typed mid-run, not the model's
    assert table["Open"] == "«Open»"                     # the model's for the rest
    assert json.loads((app / "app/public/words/ar.json").read_text())["No orders yet"] == "كتبه شخص"


def test_the_languages_writes_share_one_lock_per_app(app, tmp_path):
    assert L.app_lock(app) is L.app_lock(str(app) + "/") and L.app_lock(app) is not L.app_lock(tmp_path / "other")


def test_a_word_one_page_translates_and_another_shows_as_it_is_stays_editable(app):
    """Review of #98: "Save" in one page's `t({ en, ar })` and on a plain button
    elsewhere. The page keeps its own Arabic; the plain button has only the
    table, so the word is missing until filled, editable, saved and sent to the AI."""
    L.set_languages(app, "en", ["ar"])
    seen = L.scan(app, _doc(app))
    assert "Save" in seen["plain"] and "Orders" not in seen["plain"]
    assert L.page_owned(seen, "ar") == {"Orders": "الطلبات"}
    rows = {r["source"]: r for r in L.words(app, "ar")["rows"]}
    assert rows["Save"] == {"source": "Save", "where": ["/orders", "Built-in parts"], "text": "", "page": "حفظ", "shared": True}
    assert "shared" not in rows["Orders"]
    left = L.untranslated(app, _doc(app), "ar")
    assert "Save" in left and "Orders" not in left
    out = L.set_words(app, "ar", {"Save": "احفظ", "Orders": "الطلبيات"})
    assert out["saved"] == 1 and out["skipped"] == 1                    # "Save" saved; "Orders" only in t(): skipped
    assert _doc(app)["product"]["words"]["ar"] == {"Save": "احفظ"}
    assert "Save" not in L.untranslated(app, _doc(app), "ar")
    # The spreadsheet: the shared word is the table's, the page-only one the page's.
    by = {r[0]: r for r in csv.reader(io.StringIO(L.sheet(app)[1].lstrip("\ufeff")))}
    assert by["Save"][1] == "احفظ" and by["Orders"][1] == "الطلبات"


def test_the_ai_is_asked_for_a_shared_word_but_not_a_page_only_one(app):
    L.set_languages(app, "en", ["ar"])
    asked = []

    def client(*, system, user, schema):
        sent = json.loads(user.split("\n", 1)[1])
        asked.extend(sent)
        return SimpleNamespace(text=json.dumps({"words": [{"source": w, "text": f"«{w}»"} for w in sent]}))

    L.start_translation(app, "ar", client=client, wait=True)
    assert "Save" in asked and "Orders" not in asked
    assert _doc(app)["product"]["words"]["ar"]["Save"] == "«Save»"
