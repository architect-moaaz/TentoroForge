"""An application's emails are laid out as its owner designed them.

Every email a generated application sent went out as `<p>${body}</p>` unless
someone wrote code for it (DITANS's own `layoutEmail`, 2026-12-18). The owner
now designs them without code — a theme every email shares, and per kind of
email the blocks it is laid out in — and the words still come from where the
email was sent: a workflow's email step, or the platform's own message.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from services.emails import design as D

_ROOT = Path(__file__).resolve().parents[3]
_RENDER = _ROOT / "backend" / "templates" / "runtime" / "workflows" / "email-design.ts"


def _tsx() -> Path | None:
    tsx = _ROOT / "node_modules" / ".bin" / "tsx"
    return tsx if tsx.exists() and shutil.which("node") else None


def _render(tmp_path: Path, design: dict | None, key: str, vars: dict) -> dict:
    script = tmp_path / "r.ts"
    script.write_text(
        f'import {{ renderEmail, templateFor }} from {json.dumps(str(_RENDER))};\n'
        f"const design: any = {json.dumps(design)};\n"
        f"const tpl = templateFor(design, {json.dumps(key)});\n"
        f"console.log(JSON.stringify(tpl ? renderEmail(design, tpl, {json.dumps(vars)}) : null));\n")
    out = subprocess.run([str(_tsx()), str(script)], capture_output=True, text=True, timeout=60, cwd=_ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


needs_tsx = pytest.mark.skipif(_tsx() is None, reason="tsx is not installed")


@needs_tsx
def test_a_workflow_email_keeps_its_words_inside_the_theme(tmp_path):
    design = {"theme": {"brandColor": "#0f766e", "footer": "Sent by {{app.name}}"}, "templates": []}
    out = _render(tmp_path, design, "workflow", {
        "subject": "Your order shipped", "content": "Order <strong>#42</strong> is on its way.", "appName": "Shop"})
    assert out["subject"] == "Your order shipped"
    html = out["html"]
    assert "Order <strong>#42</strong> is on its way." in html          # the step's words, as written
    assert "#0f766e" in html and "Sent by Shop" in html                # the owner's theme and footer
    assert "<table" in html and "max-width:600px" in html              # laid out for mail clients
    assert "Order #42 is on its way." in out["text"]                   # and a plain-text twin


@needs_tsx
def test_a_sign_in_code_is_drawn_as_a_code_and_never_lost(tmp_path):
    design = {"theme": {}, "templates": [
        {"key": "sign_in_code", "subject": "{{code}} — {{app.name}} sign-in",
         "blocks": [{"id": "h", "type": "heading", "text": "Hello"}, {"id": "c", "type": "content"}]}]}
    out = _render(tmp_path, design, "sign_in_code", {
        "subject": "123456 is your sign-in code", "content": "Enter this code to finish.", "code": "123456", "appName": "Acme"})
    assert out["subject"] == "123456 — Acme sign-in"
    # the owner's blocks never name the code; it is still in the email
    assert "123456" in out["html"] and "letter-spacing:6px" in out["html"]


@needs_tsx
def test_owner_typed_words_are_text_and_links_are_only_safe_ones(tmp_path):
    design = {"theme": {"brandColor": "red;background:url(x)"}, "templates": [
        {"key": "custom_offer", "blocks": [
            {"id": "t", "type": "text", "text": "<script>alert(1)</script> for {{recipient.email}}"},
            {"id": "b", "type": "button", "text": "Go", "href": "javascript:alert(1)"},
            {"id": "b2", "type": "button", "text": "Review", "href": "{{link}}"}]}]}
    out = _render(tmp_path, design, "custom_offer", {
        "subject": "Offer", "content": "", "recipientEmail": "a@b.co", "link": "https://app.example/offer/1"})
    html = out["html"]
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "javascript:" not in html
    assert 'href="https://app.example/offer/1"' in html
    assert "url(x)" not in html                                       # a colour is a colour


@needs_tsx
def test_arabic_is_laid_out_right_to_left(tmp_path):
    out = _render(tmp_path, {"theme": {}}, "workflow", {"subject": "تم قبول طلبك", "content": "مرحبا"})
    assert 'dir="rtl"' in out["html"]


@needs_tsx
def test_a_kind_switched_off_or_a_design_without_theme_all_sends_as_before(tmp_path):
    off = {"theme": {}, "templates": [{"key": "invite", "on": False, "blocks": []}]}
    assert _render(tmp_path, off, "invite", {"subject": "s", "content": "c"}) is None
    assert _render(tmp_path, {"themeAll": False, "theme": {}}, "workflow", {"subject": "s", "content": "c"}) is None
    assert _render(tmp_path, None, "workflow", {"subject": "s", "content": "c"}) is None


@needs_tsx
def test_a_body_written_for_one_paragraph_is_balanced(tmp_path):
    out = _render(tmp_path, {"theme": {}}, "invite", {
        "subject": "Join", "content": 'Welcome</p><p>Choose your password: <a href="https://x.test/s">https://x.test/s</a>',
        "link": "https://x.test/s"})
    assert '<p style="margin:0 0 16px">Welcome</p><p style="margin:0 0 16px">Choose' in out["html"]


# ── the design in the Blueprint ─────────────────────────────────────────

def test_the_design_is_normalised_to_the_contract():
    got = D.normalise({"theme": {"radius": 99, "header": "weird", "nope": 1},
                       "templates": [
                           {"key": "invite", "blocks": [{"id": "A B", "type": "text", "text": "x"},
                                                        {"id": "a_b", "type": "text"}, {"type": "video"}]},
                           {"key": "invite", "blocks": []},                       # a second of one kind
                           {"key": "made_up", "blocks": []}]})
    assert got["theme"]["radius"] == 24 and got["theme"]["header"] == "band" and "nope" not in got["theme"]
    assert [t["key"] for t in got["templates"]] == ["invite"]
    assert [b["type"] for b in got["templates"][0]["blocks"]] == ["text", "text"]
    ids = [b["id"] for b in got["templates"][0]["blocks"]]
    assert len(set(ids)) == 2


def test_the_normalised_design_validates_against_the_blueprint_schema():
    import jsonschema
    schema = json.loads((_ROOT / "backend" / "contracts" / "blueprint.schema.json").read_text())
    emails_schema = schema["properties"]["emails"]
    resolver = jsonschema.RefResolver.from_schema(schema)
    design = D.normalise({"theme": {"brandColor": "#123456"}, "templates": [
        {"key": "custom_welcome", "name": "Welcome", "subject": "Hi {{recipient.email}}",
         "blocks": [{"id": "h", "type": "heading", "text": "Welcome"}, {"id": "c", "type": "content"},
                    {"id": "b", "type": "button", "text": "Start", "href": "{{link}}", "align": "center"}]}]})
    jsonschema.validate(design, emails_schema, resolver=resolver)


def test_the_theme_is_copied_from_the_apps_brand():
    doc = {"application": {"name": "Shop"},
           "designSystem": {"colors": {"primary": "#0f766e"}, "radius": "12px"}}
    theme = D.theme_from_brand(doc)
    assert theme["brandColor"] == "#0f766e"
    assert theme["radius"] == 12


def test_a_workflow_step_chooses_its_design():
    doc = {"workflows": [{"id": "FLOW-001", "name": "Orders", "steps": [
        {"key": "mail", "name": "Tell the customer", "type": "action",
         "config": {"actionType": "send_email", "subject": "Shipped", "body": "On its way"}}]}]}
    assert D.email_steps(doc)[0]["template"] == "workflow"
    chosen = D.choose_template(doc, "FLOW-001", "mail", "custom_shipping")
    assert chosen["workflows"][0]["steps"][0]["config"]["template"] == "custom_shipping"
    assert D.email_steps(chosen)[0]["template"] == "custom_shipping"
    back = D.choose_template(chosen, "FLOW-001", "mail", "workflow")
    assert "template" not in back["workflows"][0]["steps"][0]["config"]
    with pytest.raises(ValueError):
        D.choose_template(doc, "FLOW-001", "mail", "<script>")


def test_the_translator_keeps_a_chosen_design_and_the_words():
    from services.workflow_step_translator import _translate_config
    designed = _translate_config({"actionType": "send_email", "to": "{{record.email}}", "subject": "Shipped",
                                  "body": "On its way", "template": "custom_shipping"})
    assert designed["template"] == "custom_shipping" and designed["body"] == "On its way"
    # the old spelling: `template` WAS the words
    old = _translate_config({"actionType": "send_email", "to": "a@b.co", "template": "Thanks for your order"})
    assert old["body"] == "Thanks for your order" and "template" not in old


def test_the_projection_writes_the_design_and_null_without_one(tmp_path):
    out = D.project_emails({"application": {"name": "Shop"}}, tmp_path)
    text = (tmp_path / D.EMAIL_DESIGN_PATH).read_text()
    assert out["files"] == [D.EMAIL_DESIGN_PATH] and "EMAIL_DESIGN: EmailDesign | null = null" in text
    assert D.project_emails({"application": {"name": "Shop"}}, tmp_path)["files"] == []   # unchanged: not rewritten
    doc = {"application": {"name": "Shop"}, "emails": {"theme": {"brandColor": "#111111"}, "templates": []}}
    D.project_emails(doc, tmp_path)
    text = (tmp_path / D.EMAIL_DESIGN_PATH).read_text()
    assert '"brandColor": "#111111"' in text and '"name": "Shop"' in text


def test_the_scaffold_default_matches_what_the_projection_writes_for_nothing(tmp_path):
    D.project_emails({}, tmp_path)
    projected = (tmp_path / D.EMAIL_DESIGN_PATH).read_text()
    shipped = (_ROOT / "backend" / "templates" / "app-foundation" / D.EMAIL_DESIGN_PATH).read_text()
    assert shipped == projected


def test_the_designer_previews_with_the_very_renderer_the_app_sends_with():
    """What the owner sees is what is sent: Forge's preview draws with a copy
    of the app's renderer, kept byte for byte the same."""
    shipped = _RENDER.read_bytes()
    preview = (_ROOT / "frontend" / "src" / "lib" / "email-design" / "render.ts").read_bytes()
    assert preview == shipped, "copy backend/templates/runtime/workflows/email-design.ts to frontend/src/lib/email-design/render.ts"
