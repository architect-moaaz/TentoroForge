"""The page writer gets three moves it never had, and a person gets to look.

Everything about a page's own design was decided upstream by agents that see
no pixels, and the one agent that sees the page as a page could only
implement what it was handed. It could not say "not here", it could not take
anything out, and it had nowhere to put a colour the palette lacked. The
reviewer, meanwhile, judged a page it had never watched anyone try to use,
and nobody saw a screen until eleven of them existed.

Measured on two builds of 2026-11-04 (Claimsdesk and Stay): a median page
score of 5.0 and 6.5 with fifteen of eighteen pages still `revise`.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services.blueprint import component_kit, orchestrator, page_look, ui_engineer
from services.blueprint.ui_engineer import (
    DESIGN_PRINCIPLES, PAGE_CODE_SCHEMA, PAGE_EDIT_SCHEMA,
    _dropped_controls, _judgement, _page_kit_colours, edit_schema,
)

ROOT = Path(__file__).resolve().parents[2]


# --- the page may say where it departed -------------------------------------

def test_both_reply_shapes_let_a_page_answer_back():
    for schema in (PAGE_CODE_SCHEMA, PAGE_EDIT_SCHEMA, edit_schema(["hdr"])):
        for field in ("departures", "removed", "needsColours"):
            assert field in schema["properties"], field


def test_the_contract_keeps_what_the_page_said():
    s = json.loads((ROOT / "contracts" / "blueprint.schema.json").read_text())
    page = s["properties"]["pageCode"]["items"]["properties"]
    assert set(page["departures"]["items"]["required"]) == {"from", "why"}
    assert set(page["removed"]["items"]["required"]) == {"what", "why"}
    assert set(page["needsColours"]["items"]["required"]) == {"name", "value", "why"}


def test_a_reason_is_required_and_a_colour_must_be_one():
    """Half an answer is no answer: a departure with no why cannot be argued
    with, and `red` is not a value the projector can write."""
    got = _judgement({
        "departures": [{"from": "lists:table", "why": "two rows"}, {"from": "x", "why": ""}],
        "removed": [{"what": "Export", "why": "nothing to export yet"}, {"what": "", "why": "y"}],
        "needsColours": [{"name": "stripe", "value": "#f7f1fc", "why": "row wash"},
                         {"name": "bad", "value": "red", "why": "w"}],
    })
    assert got["departures"] == [{"from": "lists:table", "why": "two rows"}]
    assert got["removed"] == [{"what": "Export", "why": "nothing to export yet"}]
    assert [c["name"] for c in got["needsColours"]] == ["stripe"]


def test_a_page_that_said_nothing_says_nothing():
    assert _judgement({}) == {"departures": [], "removed": [], "needsColours": []}


# --- and may take something out ---------------------------------------------

BEFORE = '<Button onClick={a}>Export CSV</Button><Button onClick={b}>Delete claim</Button>'
AFTER = '<Button onClick={b}>Delete claim</Button>'


def test_a_removal_the_page_declared_is_a_decision_not_a_loss():
    """`_dropped_controls` let a control vanish only when the USER's ask named
    it, so removal was something to be requested and never something a
    designer could propose — and cutting is the commonest way to make a
    crowded screen readable."""
    assert _dropped_controls(BEFORE, AFTER, "") == ["Export CSV"]
    assert _dropped_controls(BEFORE, AFTER, "",
                             [{"what": "Export CSV", "why": "nothing to export yet"}]) == []


def test_declaring_a_different_removal_does_not_excuse_this_one():
    assert _dropped_controls(BEFORE, AFTER, "", [{"what": "Filter", "why": "x"}]) == ["Export CSV"]


def test_the_writer_is_told_what_it_may_never_remove():
    assert "take things out" in DESIGN_PRINCIPLES.lower()
    assert "never remove" in DESIGN_PRINCIPLES.lower()


# --- and may ask for a colour ------------------------------------------------

def _doc_with(asked):
    return {"componentKit": {"palette": {"row": "#fbf1e4"}},
            "pageCode": [{"page": "PAGE-001", "needsColours": asked}]}


def test_a_page_may_ask_for_a_colour_the_palette_lacks():
    doc = _doc_with([{"name": "tableStripe", "value": "#F7F1FC", "why": "row wash"}])
    assert component_kit.palette_of(doc)["tableStripe"] == "#F7F1FC"
    assert "  --kit-table-stripe: #F7F1FC;" in component_kit.palette_vars(doc)


def test_the_kit_wins_a_clash_because_it_is_the_app_wide_decision():
    doc = _doc_with([{"name": "row", "value": "#000000", "why": "clash"}])
    assert component_kit.palette_of(doc)["row"] == "#fbf1e4"


def test_a_page_still_may_not_write_a_hex():
    from services.blueprint.ui_engineer import _static_findings
    said = _static_findings("", '"use client";\nconst c = "bg-[#f7f1fc]";')
    assert any("hex colour" in f for f in said), said


def test_a_token_that_resolves_to_nothing_is_caught():
    """The property is written under the KEBAB of the declared name, so asking
    for `tableStripe` and writing `--kit-tableStripe` drops the whole
    declaration at computed time."""
    doc = _doc_with([])
    ask = [{"name": "tableStripe", "value": "#f7f1fc", "why": "w"}]
    assert _page_kit_colours(' bg-[var(--kit-table-stripe)]', doc, ask) == []
    assert _page_kit_colours(' bg-[var(--kit-row)]', doc, ask) == []
    wrong = _page_kit_colours(' bg-[var(--kit-tableStripe)]', doc, ask)
    assert len(wrong) == 1 and "--kit-table-stripe" in wrong[0], wrong
    assert "nothing declares" in _page_kit_colours(' bg-[var(--kit-nope)]', doc, ask)[0]


# --- the reviewer reads it as someone arriving cold --------------------------

def test_the_reviewer_asks_the_three_questions():
    from services.blueprint.page_review import reviewer_system
    t = reviewer_system({"composition": {}, "designSystem": {"colors": {}}})
    for q in ("WHAT IS THIS", "WHERE AM I", "WHAT CAN I DO"):
        assert q in t, q


def test_the_reviewer_is_asked_what_should_go():
    from services.blueprint.page_review import reviewer_system
    t = reviewer_system({"composition": {}, "designSystem": {"colors": {}}})
    assert "SAY WHAT SHOULD GO" in t
    assert "subtraction" in t


def test_convention_governs_behaviour_and_character_governs_surface():
    """The one real conflict in this work: a product must be unmistakable to
    look at and unsurprising to use, and those pull opposite ways unless the
    line is drawn."""
    from services.blueprint.page_review import reviewer_system
    t = reviewer_system({"composition": {}, "designSystem": {"colors": {}}})
    assert "CONVENTION FOR BEHAVIOUR, CHARACTER FOR SURFACE" in t
    assert "CONVENTION FOR BEHAVIOUR, CHARACTER FOR SURFACE" in DESIGN_PRINCIPLES


# --- the wheel is a calculator, not a vocabulary -----------------------------

def test_every_harmony_on_the_wheel_is_offered():
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    for harmony in ("complementary", "split-complementary", "analogous",
                    "triadic", "tetradic", "monochromatic"):
        assert harmony in t, harmony


def test_the_harmony_is_stated_in_degrees_so_it_can_be_wrong():
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    assert "SAY IT IN DEGREES" in t
    for deg in ("180°", "150°", "120°", "90°", "60°"):
        assert deg in t, deg


def test_shade_tint_and_tone_are_told_apart():
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    for word in ("a SHADE is", "a TINT is", "a TONE is"):
        assert word in t, word


# --- and a person sees the first page ----------------------------------------

def test_the_gate_is_off_unless_asked():
    import inspect
    assert inspect.signature(orchestrator.run).parameters["show_first_page"].default is False


def test_only_the_page_writer_is_gated():
    """Seeing one page contract tells you nothing about the ten behind it."""
    assert set(orchestrator.SHOWN_FIRST) == {"page_code"}


def test_the_pause_carries_the_picture(tmp_path):
    """`.forge` sits BESIDE the app tree — app_root is <output>/app — so the
    obvious glob finds nothing.

    It read a real build in /tmp once, and failed the release suite
    (2026-11-09) when that build's look folders had been emptied: a test of a
    path rule builds the path it is about."""
    for n in (1, 2, 10):
        look = tmp_path / ".forge/look/PAGE-001" / f"look-{n}"
        look.mkdir(parents=True)
        (look / "desktop.png").write_bytes(b"")
    (tmp_path / "app").mkdir()
    # The newest round, counted: as text, look-10 sorts before look-2.
    assert orchestrator._shot_of(str(tmp_path / "app"), "PAGE-001") == \
        str(tmp_path / ".forge/look/PAGE-001/look-10/desktop.png")
    assert orchestrator._shot_of(str(tmp_path / "app"), "PAGE-002") == ""
    assert orchestrator._shot_of(None, "PAGE-001") == ""


def test_the_palette_is_chosen_to_say_something_and_at_a_temperature():
    """A palette is the first thing anyone reads. The prompt asked which
    harmony and which hue, never what the colour should SAY or which way its
    temperature runs."""
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    assert "SAY WHAT THE COLOUR IS FOR" in t
    assert "ITS TEMPERATURE IS A DECISION" in t
    assert "held back for the accent" in t


def test_a_stored_design_is_the_authority_on_colour():
    """A palette read off a Figma file or a reference is not re-invented, and
    is not held to the role table — the file decides."""
    from services.blueprint.verification import check_palette_roles
    from services.blueprint.references import READ_FOR
    doc = {"designSystem": {"derivedFromFigma": True, "colors": {"primary": "#123456"}}}
    assert check_palette_roles(doc) == []
    assert "Name the colours you read as hex" in READ_FOR["design_system"]
    from services.blueprint.executors import NODE_TASKS
    assert "If the description names colours, use those" in NODE_TASKS["design_system"]


# --- a rule that refuses must say what passes -------------------------------

def test_the_pretend_write_rule_names_the_shape_that_satisfies_it():
    """Claimsdesk's Claim Intake took 30.3 MINUTES — three whole node attempts
    and about twelve model calls — while eight other pages finished in 6.6,
    oscillating between two rules: `Remove Attached Photo` must have a control
    that runs its workflow, and a handler may not filter rows out of state
    without one. Both are satisfied at once by running the workflow and
    dropping the row only when it succeeded, and nothing said so. The page it
    finally shipped does exactly that — and by then it had spent every compile
    round, so it got ONE look and shipped at 4/10 (2026-11-05).
    """
    from services.blueprint.ui_engineer import _simulated_writes
    pretend = ('async function h(u){ await new Promise((r) => setTimeout(r, 300)); '
               'setRows((c) => c.filter((p) => p.id !== u)); }')
    said = _simulated_writes(pretend)
    assert said, "a handler that only pretends is still refused"
    assert "if (ok)" in said[0] and "run(" in said[0], said[0]


def test_the_shape_the_page_finally_found_is_accepted_first_time():
    from services.blueprint.ui_engineer import _simulated_writes
    real = ('async function handleRemovePhoto(photoUrl) { setRemovingUrl(photoUrl); '
            'const { ok } = await removePhotoWorkflow.run({ photo: photoUrl }); '
            'if (ok) { setPhotos((current) => current.filter((p) => p.url !== photoUrl)); } }')
    assert _simulated_writes(real) == []


# --- the industry's palette is a decision, not a background fact ------------

def test_the_design_names_what_its_own_field_wears_before_choosing():
    """The prompt said "the hue a domain reaches for first (teal for health,
    blue for money, green for nature) ... find the colour that makes this one
    recognisable" — three hard-coded examples and no way to know the herd for
    any other domain. It already names two to four real products OF THAT FIELD
    in `references`; what they wear is the answer, free."""
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    assert "SAY WHAT COLOUR EACH OF THEM WEARS" in t
    assert "`references`" in t


def test_joining_the_cluster_is_as_valid_as_leaving_it():
    """Departing is not always right: in some categories looking unlike the
    category reads as untrustworthy. The agent chooses and says which."""
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    assert "JOIN the" in t and "DEPART" in t
    assert "Say which you did and why" in t


def test_hue_meaning_is_offered_as_a_tiebreak_not_a_rule():
    """Colour psychology is real, weak and cultural. As a rule it produces the
    category default — which is the thing this is trying to avoid."""
    from services.blueprint.executors import NODE_TASKS
    t = NODE_TASKS["design_system"]
    assert "decides between" in t and "near-equals" in t
    for pair in ("red urgency", "blue trust", "green growth"):
        assert pair in t, pair
    assert "says least of all when" in t


# --- how a page is perceived, not only what it contains ---------------------
#
# `page_layouts` is a SERVICE node — "one tree per page from its contract, no
# model call" — and what it writes is a deterministic fallback for pages whose
# code never compiles (4 rows for an 11-page app). The layout is designed by
# the page writer, in markup, and its rulebook knew `hierarchy`, `grid`,
# `column`, `leading` and `scan` — nothing of proximity, grouping, alignment,
# focal point, whitespace or line length, and no Gestalt at all.

def test_the_layout_is_the_page_writers_and_not_a_template():
    from services.blueprint.orchestrator import DAG
    assert DAG["page_layouts"].kind == "service", \
        "if this becomes an agent, the perceptual rules belong to it too"


def test_space_is_taught_as_grouping():
    from services.blueprint.ui_engineer import DESIGN_PRINCIPLES as d
    assert "closer than things that do not" in d
    assert "GROUP A THING ONCE" in d, "a card inside a panel under a divider says it three times"


def test_similarity_alignment_focus_and_measure_are_taught():
    from services.blueprint.ui_engineer import DESIGN_PRINCIPLES as d
    assert "SAME JOB, SAME SHAPE" in d
    flat = " ".join(d.split())
    assert "FEW ALIGNMENT LINES" in flat and "left aligned" in flat
    assert "ONE THING IS LARGEST" in d
    assert "WHITESPACE IS STRUCTURE" in d and "50-75 characters" in d


def test_the_reviewer_judges_what_only_a_screenshot_shows():
    from services.blueprint.page_review import reviewer_system
    t = reviewer_system({"composition": {}, "designSystem": {"colors": {}}})
    assert "JUDGE THE GROUPING" in t
    assert "How many left edges" in t
    assert "invisible in the markup" in t
