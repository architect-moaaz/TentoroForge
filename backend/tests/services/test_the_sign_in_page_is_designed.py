"""The sign-in page is designed, not framed.

Set beside a hand-designed sign-in (CARES: "Every refund. One clear trail."
at about 110px, an eyebrow, trust marks, a generous form), Forge's were all
the same stock form in a card beside a flat gradient (2026-11-06). Four
reasons, each fixed here:

- two producers: the template read the design's layout, words and logo, and
  the page writer's `/login` replaced it without being told any of them —
  Claimsdesk's "Every claim has a clock on it." never reached a screen;
- the form's look was fixed in the platform (40px inputs, a flat button);
- the sign-in page was left out of picture-first;
- nothing on the scale was larger than a page title, and no true thing about
  the product was offered to say.
"""
from __future__ import annotations

from pathlib import Path

from services.blueprint import page_picture
from services.blueprint.component_kit import kit_prompts
from services.blueprint.look_scale import type_scale_vars
from services.blueprint.page_review import reviewer_system
from services.blueprint.sign_in_page import direction, trust_facts
from services.blueprint.ui_engineer import DESIGN_PRINCIPLES, SDK_GUIDE, _page_brief

ROOT = Path(__file__).resolve().parents[2]
LOGIN = {"id": "PAGE-008", "name": "Sign in", "route": "/login", "pattern": "auth"}


def _doc(**over):
    doc = {
        "application": {"name": "Claimsdesk"},
        "designSystem": {"colors": {}, "shell": {"auth": "top-anchored"},
                         "authCopy": {"headline": "Every claim has a clock on it.",
                                      "subhead": "{app} keeps the queue in one place.",
                                      "title": "Sign in to your queue", "sub": "Use your credentials."}},
        "security": {"audit": {"level": "writes"},
                     "signIn": {"password": False, "sso": [{"id": "entra", "name": "Staff Entra SSO"}]}},
        "roles": [{"id": "R1", "name": "Handler"}, {"id": "R2", "name": "Supervisor"}],
        "integrations": [{"name": "Shipment Lookup", "status": "PROPOSED"}],
        "data": {"entities": []},
        "pages": [LOGIN],
    }
    doc.update(over)
    return doc


# --- one producer -------------------------------------------------------------

def test_the_writer_is_handed_the_designs_own_sign_in():
    signin = _page_brief(_doc(), LOGIN)["signIn"]
    assert signin["layout"]["name"] == "top-anchored" and signin["layout"]["is"]
    assert signin["words"]["headline"] == "Every claim has a clock on it."
    assert signin["words"]["subhead"] == "Claimsdesk keeps the queue in one place."   # {app} filled


def test_only_a_sign_in_page_is_handed_it():
    assert "signIn" not in _page_brief(_doc(), {"id": "PAGE-001", "name": "Queue", "route": "/claims"})


# --- true things only ---------------------------------------------------------

def test_trust_is_what_the_blueprint_states():
    facts = trust_facts(_doc())
    assert "Every change on the record" in facts
    assert "Single sign-on with Staff Entra SSO" in facts
    assert "Access by role" in facts


def test_a_proposed_integration_is_not_a_connection():
    assert not [f for f in trust_facts(_doc()) if "Connected" in f]
    assert "Connected to Shipment Lookup" in trust_facts(
        _doc(integrations=[{"name": "Shipment Lookup", "status": "connected"}]))


def test_nothing_stated_means_nothing_claimed():
    assert trust_facts({"security": {}, "data": {"entities": []}}) == []


def test_a_logo_is_handed_over_only_when_there_is_one():
    assert "mark" not in direction(_doc())


# --- the form's look is the app's ---------------------------------------------

AUTH = (ROOT / "templates" / "app-foundation" / "src" / "sdk" / "auth.tsx").read_text()


def test_every_part_of_the_form_takes_the_apps_look():
    assert "export interface AuthLook" in AUTH and "LookContext.Provider value={look}" in AUTH
    for part in ("look.input ?? inputClass", "look.button ?? buttonClass", "look.label ?? labelClass",
                 'look.field ?? "grid gap-2"'):
        assert part in AUTH, part
    # sign-in, sign-up, and the authenticator's set-up and settings (2026-12-08)
    assert AUTH.count("<LookContext.Provider value={look}>") == 4


def test_the_only_way_in_is_drawn_as_the_action():
    assert "const way = BUTTON_BONES + (m.password ? (look.secondary ?? secondaryButtonClass) : (look.button ?? buttonClass));" in AUTH


def test_a_look_cannot_take_away_what_a_button_is():
    """Stay's kit wrote `button` without `inline-flex items-center`, and the
    arrow fell below the words (2026-11-06)."""
    # sign-in, its code step, sign-up — and the authenticator's (2026-12-08): its code
    # step, its set-up, the backup codes' "saved", turning it on, and the settings' confirm
    assert AUTH.count("className={BUTTON_BONES + (look.button ?? buttonClass)}") == 8
    assert "className={BUTTON_BONES + look.button" not in AUTH and "className={look.button" not in AUTH
    # …and the two-step code's action, which is the same form's second step (2026-12-03)
    assert "className={BUTTON_BONES + (look.button ?? buttonClass)}>{pending && <Spinner />}{submitLabel}</button>" in AUTH
    assert 'const BUTTON_BONES = "inline-flex w-full items-center justify-center gap-2 ";' in AUTH


def test_the_form_never_offers_what_the_platform_does_not_run():
    # The platform runs a password reset and a two-step code with "trust this
    # browser" (smithv5, 2026-11); the form carries both, so the page adds neither.
    assert 'apiPath("/reset-password")' in AUTH and "Trust this browser" in AUTH
    assert "control the platform does not run (the form already offers the reset and two-step it has)" in AUTH
    principles = " ".join(DESIGN_PRINCIPLES.split())
    assert "never one the form already carries" in principles and "no reset link of your own" in principles


def test_the_writer_and_the_kit_are_told_how_to_style_it():
    assert "look? submitIcon? words? beforeSubmit?" in SDK_GUIDE
    assert "THE FORM'S LOOK IS YOURS" in DESIGN_PRINCIPLES
    _, user = kit_prompts(_doc())
    assert "export const authLook: AuthLook" in user and "`BrandSurface`" in user
    _, user = kit_prompts(_doc(pages=[]))
    assert "authLook" not in user


def test_the_reviewer_scores_a_stock_form_as_a_design_problem():
    assert "EXCEPT HOW THE SIGN-IN AND SIGN-UP FORMS LOOK" in reviewer_system(_doc())


# --- a size for the brand's statement ------------------------------------------

def _rem(vars_, name):
    line = next(v for v in vars_ if v.strip().startswith(f"--text-{name}:"))
    return float(line.split(":")[1].strip(" ;rem"))


def test_hero_sits_above_display_and_reaches_poster_size_only_when_the_register_does():
    tight, editorial = type_scale_vars({"scaleMode": "tight"}), type_scale_vars({"scaleMode": "editorial"})
    assert _rem(tight, "hero") >= _rem(tight, "display") * 1.3
    assert _rem(editorial, "hero") == 7.0                     # 112px, the cap
    assert _rem(tight, "hero") < 4                            # a dense console's stays modest


def test_both_configs_carry_the_hero_step():
    for cfg in ("templates/standalone-app/tailwind.config.ts", "templates/app-foundation/src/theme/tailwind-tokens.ts"):
        src = (ROOT / cfg).read_text()
        assert 'hero: ["var(--text-hero' in src and 'hero: "var(--tracking-hero' in src, cfg


def test_the_sign_in_headline_is_set_in_it():
    assert "`text-hero`" in DESIGN_PRINCIPLES


# --- and it is drawn first ----------------------------------------------------

def test_the_picture_places_the_real_form():
    assert page_picture.wanted(LOGIN, reference=None, brief="", current=None,
                               critic=type("C", (), {"accepts_images": True})())
    assert "places the real `<SignInForm />`" in page_picture.ASK


# --- the kit's colours include the design's ------------------------------------

def test_the_kits_c_carries_the_designs_roles():
    """Claimsdesk's kit wrote `C.primary`, `C.gradientStart`, `C.inkFaint`, and
    eight of fourteen parts — the sign-in's among them — did not compile: `C`
    held only the kit's own four colours (2026-11-06)."""
    from services.blueprint.component_kit import _palette_module
    doc = {"designSystem": {"colors": {"primary": "#1F5A7A", "background": "#F4F7F8", "surface": "#FFFFFF",
                                       "inkFaint": "#8599A1", "gradientStart": "#17344A"}},
           "componentKit": {"palette": {"rowHover": "#EEF3F5"}}}
    module = _palette_module(doc)
    assert 'primary: "hsl(var(--primary))"' in module          # not --ring, which also reads it
    assert 'surface: "hsl(var(--card))"' in module             # not --background, which falls back to it
    assert 'inkFaint: "var(--ink-faint)"' in module            # a role the contract does not claim
    assert 'rowHover: "var(--kit-row-hover)"' in module        # and the kit's own
    assert 'primary: "#1F5A7A"' in module                      # in HEX too


def test_the_kits_own_colour_wins_a_clash():
    from services.blueprint.component_kit import _palette_module
    doc = {"designSystem": {"colors": {"primary": "#1F5A7A"}},
           "componentKit": {"palette": {"primary": "#000000"}}}
    assert 'primary: "var(--kit-primary)"' in _palette_module(doc)


def test_a_brand_surface_never_decides_the_width_of_what_it_holds():
    """Stay's kit wrapped `children` in `max-w-sm`; the sign-in headline stacked
    six lines high and five rounds of being told could not widen it (2026-11-06)."""
    _, user = kit_prompts(_doc())
    assert "NEVER decides the width of what it holds" in " ".join(user.split())
    from services.blueprint import page_look
    assert "build this section from the tokens instead of it" in page_look._MEASURE_JS
