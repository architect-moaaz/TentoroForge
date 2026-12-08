"""Two skills about the same thing must be told apart from two that merely sit near each other."""
import json
from pathlib import Path

from services import skill_library as lib
from services import skill_overlap as ov

FIXTURE = Path(__file__).parent.parent / "fixtures" / "skill_overlaps.json"


def _sk(slug, name, summary="", tags=(), category="content"):
    return lib.Skill(ref=f"org:{slug}", slug=slug, source="org", name=name, description=summary, summary=summary,
                     category=category, tags=tuple(tags))


def _pairs():
    return sorted([sorted([a.slug, b.slug]) for a, b, _ in ov.pairs(list(lib.library().values()))])


def test_the_reviewed_overlaps_of_the_library_are_the_ones_found():
    """A change to the scorer or to a skill's wording shows up here as a diff to review, never silently."""
    found = _pairs()
    if not FIXTURE.exists():  # first run writes it for review
        FIXTURE.write_text(json.dumps(found, indent=1) + "\n")
    assert found == json.loads(FIXTURE.read_text())


def test_obvious_twins_clash_and_neighbours_do_not():
    L = lib.library()
    assert ov.compare(L["stripe-integration"], L["stripe-best-practices"]) is not None
    assert ov.compare(L["stripe-best-practices"], L["stripe-integration"]) is not None  # symmetric
    assert ov.compare(L["seo-audit"], L["copywriting"]) is None
    assert ov.compare(L["seo-audit"], L["seo-audit"]) is None  # never itself


def test_a_pair_is_symmetric_across_the_whole_library():
    L = list(lib.library().values())
    for a, b, _ in ov.pairs(L):
        assert ov.compare(b, a) is not None


def test_same_name_always_clashes_even_with_nothing_else_alike():
    a = _sk("one", "Our Tone", "alpha beta gamma")
    b = _sk("two", "our  tone!", "zebra yak xylophone")
    c = ov.compare(a, b)
    assert c is not None and c.score == 1.0


def test_one_shared_word_is_a_coincidence_not_a_clash():
    a = _sk("a", "Checkout copy", "Words for the checkout button and receipts.")
    b = _sk("b", "Checkout speed", "Make the checkout page load fast with caching.")
    assert ov.compare(a, b) is None


def test_a_written_skill_overlapping_a_library_skill_is_found():
    mine = _sk("our-stripe", "Our Stripe payments", "How we integrate Stripe payment webhooks and checkout.", tags=("stripe", "payments"))
    names = [c.name for c in ov.clashes_with(mine, lib.library().values())]
    assert any("tripe" in n for n in names)


def test_keep_first_holds_the_later_of_two_and_keeps_the_rest():
    L = lib.library()
    kept, held = ov.keep_first([L["stripe-integration"], L["copywriting"], L["stripe-best-practices"]])
    assert [s.slug for s in kept] == ["stripe-integration", "copywriting"]
    assert [(h.slug, b.slug) for h, b in held] == [("stripe-best-practices", "stripe-integration")]


def test_message_names_every_clash_in_plain_words():
    t = ov.message("New", [ov.Clash("a", "A", .6, ("x",)), ov.Clash("b", "B", .6, ("x",))])
    assert "“A” and “B”" in t and "remove" in t
    assert "“A”" in ov.message("New", [ov.Clash("a", "A", .6, ("x",))])
