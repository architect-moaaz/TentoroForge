"""A sentence with a value in it is translated whole (review of #98).

The platform's own pages wrote "If {sentTo} has an account here, …" as text
around a value, so the word table saw pieces — "If", "has an account here, …" —
that no translation can put in another language's order, and the pieces stayed
in English inside a right-to-left page. Messages kept for later (an error put
into state, a server page's problem, a route's reason) and the public menu's
names were never listed at all. Now a sentence is one text with a place for each
value (`<Sentence>`), a kept message is marked where it is written (`toShow`),
the menu's names are read from the Blueprint, and an app's untouched copy of a
platform page is brought up to date when it is synced or published.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from services import app_languages as L
from services.blueprint import languages as lang
from services.blueprint.service import BlueprintService
from services.smith import sync_app

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
FOUNDATION = TEMPLATES / "app-foundation"
RUNTIME = TEMPLATES / "runtime"

#: The platform's pages that say a sentence with a value, a kept message or a server reason.
PAGES = {
    "src/app/install/page.tsx": FOUNDATION / "src/app/install/page.tsx",
    "src/app/reset-password/page.tsx": FOUNDATION / "src/app/reset-password/page.tsx",
    "src/app/set-password/page.tsx": FOUNDATION / "src/app/set-password/page.tsx",
    "src/app/pay/stand-in/page.tsx": RUNTIME / "pages/pay/stand-in/page.tsx",
    "src/app/pay/razorpay/page.tsx": RUNTIME / "pages/pay/razorpay/page.tsx",
    "src/app/pay/razorpay/RazorpayCheckout.tsx": RUNTIME / "pages/pay/razorpay/RazorpayCheckout.tsx",
    "src/app/pay/confirming/ConfirmingPayment.tsx": RUNTIME / "pages/pay/confirming/ConfirmingPayment.tsx",
    "src/app/api/auth/set-password/route.ts": RUNTIME / "api-auth-set-password/route.ts",
}


def _app(tmp_path, pages: dict[str, Path] = PAGES, doc_extra: dict | None = None):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail")
    svc.doc.setdefault("product", {}).update({"locale": "en", "languages": ["ar"]})
    svc.doc.update(doc_extra or {})
    svc.save()
    for rel, src in pages.items():
        dst = tmp_path / "app" / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    L._SCANNED.clear()
    return svc


def test_the_platform_pages_say_whole_sentences_and_their_kept_messages(tmp_path):
    _app(tmp_path)
    words = set(L.words(tmp_path, "ar") and (r["source"] for r in L.words(tmp_path, "ar")["rows"]))
    for whole in ("If {email} has an account here, a 6-digit code is on its way. It works for 10 minutes.",
                  "Didn’t get it? Resend in 0:{seconds}",
                  "You can now sign in to {app} as {email}.", "For {email} on {app}.",
                  "Choose {action}.", "No Install button? Open your browser's menu and choose {install} or {add}.",
                  "This payment is {state} already.", "This card is saved already.", "Subscription to {plan}",
                  "Could not reach the server. Try again.", "The two passwords do not match.",
                  "This subscription is not waiting for Razorpay.", "The payment did not go through. You can try again.",
                  "Your account could not be checked just now. Try again in a moment.", "partly refunded"):
        assert whole in words, whole
    for piece in ("If", "has an account here, a 6-digit code is on its way. It works for 10 minutes.", "This", "is",
                  "already.", "You can now sign in to", "as", "on", "For", "Choose", "No Install button? Open your browser's menu and choose",
                  "or"):
        assert piece not in words, f"a piece of a sentence is listed: {piece!r}"


def test_the_public_menu_names_are_listed(tmp_path):
    pages = [{"id": "p1", "name": "Public Job Board", "route": "/jobs", "access": "public"},
             {"id": "p2", "name": "Splash", "route": "/", "access": "public"}]
    _app(tmp_path, {}, {"pages": pages})
    rows = {r["source"]: r["where"] for r in L.words(tmp_path, "ar")["rows"]}
    assert rows.get("Public Job Board") == ["Menu and frame"] and "Splash" in rows


def test_a_ts_file_is_read_only_for_what_it_marks(tmp_path):
    _app(tmp_path, {})
    lib = tmp_path / "app/src/lib"
    lib.mkdir(parents=True, exist_ok=True)
    (lib / "a.ts").write_text('import { toShow } from "@/sdk/words";\nexport const M = toShow("Kept for later.");\n'
                              'export const N = "Not shown.";\nexport function f<T>(x: T): T { return x; }\n', "utf-8")
    (lib / "b.ts").write_text('export const LABEL = "Never read.";\n', "utf-8")
    words = {r["source"] for r in L.words(tmp_path, "ar")["rows"]}
    assert "Kept for later." in words and "Not shown." not in words and "Never read." not in words


def test_a_translation_that_loses_a_place_is_not_saved(tmp_path):
    _app(tmp_path)
    out = L.set_words(tmp_path, "ar", {"For {email} on {app}.": "لـ {email}", "Choose {action}.": "اختر {action}."})
    kept = BlueprintService.load(output_dir=str(tmp_path)).doc["product"]["words"]["ar"]
    assert kept == {"Choose {action}.": "اختر {action}."} and out["saved"] == 1
    assert "not saved" in out["said"] and "{…}" in out["said"]
    assert lang.keeps_places("A {x} and {y}", "{y} و {x}") and not lang.keeps_places("A {x}", "A {z}")


# -- an app's copy of a platform page ------------------------------------------

def test_every_platform_page_as_written_now_is_one_the_refresh_knows():
    for rel, versions in sync_app.PLATFORM_PAGES.items():
        assert sync_app._page_checksum((FOUNDATION / rel).read_text("utf-8")) in versions, (
            f"{rel} changed: add its new checksum to sync_app.PLATFORM_PAGES (keep the old ones)")


def _older(rel: str) -> str | None:
    """The platform's previous version of a page, from git, where the history is there."""
    try:
        commits = subprocess.run(["git", "log", "--format=%H", "--", str(FOUNDATION / rel)], capture_output=True,
                                 text=True, check=True, cwd=FOUNDATION).stdout.split()
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True,
                             cwd=FOUNDATION).stdout.strip()
        path = (FOUNDATION / rel).relative_to(top).as_posix()
        for c in commits:
            text = subprocess.run(["git", "show", f"{c}:{path}"], capture_output=True, text=True, check=True).stdout
            if text != (FOUNDATION / rel).read_text("utf-8"):
                return text
    except (subprocess.CalledProcessError, OSError, ValueError):
        return None
    return None


def test_an_untouched_older_copy_is_brought_up_to_date_and_keeps_the_app_name(tmp_path):
    rel = "src/app/set-password/page.tsx"
    old = _older(rel)
    if old is None:
        pytest.skip("no git history of the page here")
    page = tmp_path / rel
    page.parent.mkdir(parents=True)
    page.write_text(old.replace('const APP_NAME = "__APP_NAME__";', 'const APP_NAME = "Corner Shop";'), "utf-8")
    written = sync_app.refresh_platform_pages(tmp_path)
    assert written[0] == rel and "src/lib/api-path.ts" in written, "the page, and what it imports that the app lacked"
    now = page.read_text("utf-8")
    assert 'const APP_NAME = "Corner Shop";' in now and "<Sentence" in now
    assert sync_app.refresh_platform_pages(tmp_path) == [], "brought up to date once"


def test_a_page_the_app_changed_is_never_written_over(tmp_path):
    rel = "src/app/reset-password/page.tsx"
    page = tmp_path / rel
    page.parent.mkdir(parents=True)
    own = (FOUNDATION / rel).read_text("utf-8").replace("Reset your password", "Forgot your password?")
    page.write_text(own, "utf-8")
    assert sync_app.refresh_platform_pages(tmp_path) == []
    assert page.read_text("utf-8") == own
    assert not (tmp_path / "src/app/offline/page.tsx").exists(), "a page the app does not have is not added"


# -- what travels with the pages --------------------------------------------------

def test_every_sdk_file_a_publish_refreshes_brings_what_it_imports():
    from services.deploy.vercel_provider import _PLATFORM_REFRESH_FOUNDATION_FILES as refreshed
    sdk = [r for r in refreshed if r.startswith("src/sdk/")]
    for rel in sdk:
        for mod in re.findall(r'from "\./([\w-]+)"', (FOUNDATION / rel).read_text("utf-8")):
            assert any(r.startswith(f"src/sdk/{mod}.") for r in refreshed), f"{rel} imports ./{mod}, which a publish does not bring"


def test_the_payment_pages_are_written_with_the_sdk_they_say_their_words_with(tmp_path):
    from services.payments.app_payments import install_runtime
    root = tmp_path / "app"
    (root / "src").mkdir(parents=True)
    (root / "package.json").write_text("{}", "utf-8")
    files = install_runtime(root, {"product": {"locale": "en", "languages": ["ar"]}})
    assert "src/app/pay/stand-in/page.tsx" in files and "src/sdk/words.ts" in files and "src/sdk/i18n.tsx" in files
    assert (root / "src/lib/languages.ts").is_file()


def _oldest(rel: str) -> str | None:
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True,
                             cwd=FOUNDATION).stdout.strip()
        path = (FOUNDATION / rel).relative_to(top).as_posix()
        commits = subprocess.run(["git", "log", "--format=%H", "--", path], capture_output=True, text=True, check=True,
                                 cwd=top).stdout.split()
        return subprocess.run(["git", "show", f"{commits[-1]}:{path}"], capture_output=True, text=True, check=True,
                              cwd=top).stdout if commits else None
    except (subprocess.CalledProcessError, OSError, ValueError):
        return None


@pytest.mark.parametrize("complete", [True, False], ids=["a whole sync", "a refresh that does not complete the tree"])
def test_an_app_built_before_what_the_new_page_imports_ends_with_every_import_there(tmp_path, complete):
    rel = "src/app/set-password/page.tsx"
    old = _oldest(rel)
    if old is None:
        pytest.skip("no git history of the page here")
    root = tmp_path / "app"
    (root / rel).parent.mkdir(parents=True)
    (root / "package.json").write_text("{}", "utf-8")
    (root / rel).write_text(old.replace('const APP_NAME = "__APP_NAME__";', 'const APP_NAME = "Corner Shop";'), "utf-8")
    for gone in ("src/lib/password-rules.ts", "src/lib/api-path.ts", "src/sdk/i18n.tsx"):
        assert not (root / gone).exists()
    sync_app.refresh_engine(root, {"product": {"locale": "en", "languages": ["ar"]}}, complete=complete)
    page = (root / rel).read_text("utf-8")
    assert "<Sentence" in page and 'const APP_NAME = "Corner Shop";' in page
    for mod in re.findall(r'from "(@/[^"]+)"', page):
        base = root / "src" / mod[2:]
        assert any(Path(f"{base}{x}").is_file() for x in (".ts", ".tsx", "/index.ts", "/index.tsx")), f"{mod} is missing"
