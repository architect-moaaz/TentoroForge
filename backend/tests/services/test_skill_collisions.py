"""Two skills on one subject are never both followed by an app, and the person decides which goes."""
from __future__ import annotations

import concurrent.futures as cf

import pytest

from services import skill_library as lib
from services import skill_overlap as ov
from services import skills as sk

L = lib.library()


@pytest.fixture
def app(tmp_path):
    (tmp_path / ".forge").mkdir()
    return tmp_path


def refs(app):
    return [a.skill.ref for a in sk.effective(app)[0]]


def test_an_overlapping_skill_is_refused_and_nothing_changes(app):
    sk.turn_on(app, L["stripe-integration"])
    with pytest.raises(sk.SkillClash) as e:
        sk.turn_on(app, L["stripe-best-practices"])
    assert [c.ref for c in e.value.clashes] == [L["stripe-integration"].ref]
    assert "Stripe" in str(e.value) and "remove" in str(e.value)
    assert refs(app) == [L["stripe-integration"].ref]


def test_replacing_swaps_them_in_one_step(app):
    sk.turn_on(app, L["stripe-integration"])
    changed, note = sk.turn_on(app, L["stripe-best-practices"], replace=[L["stripe-integration"].ref])
    assert changed and L["stripe-integration"].name in note
    assert refs(app) == [L["stripe-best-practices"].ref]


def test_every_clash_must_be_named_or_nothing_is_changed(app):
    a, b, new = _triangle()
    sk.turn_on(app, a); sk.turn_on(app, b)
    with pytest.raises(sk.SkillClash) as e:
        sk.turn_on(app, new, replace=[a.ref])
    assert [c.ref for c in e.value.clashes] == [b.ref]
    assert set(refs(app)) == {a.ref, b.ref}
    sk.turn_on(app, new, replace=[a.ref, b.ref])
    assert refs(app) == [new.ref]


def _triangle():
    """Two skills that do not overlap each other and a third that overlaps both."""
    for c in L.values():
        near = [s for s in L.values() if ov.compare(c, s) is not None]
        for i, a in enumerate(near):
            for b in near[i + 1:]:
                if ov.compare(a, b) is None:
                    return a, b, c
    pytest.skip("no skill in the library overlaps two unrelated ones")


def test_naming_an_unrelated_skill_to_replace_does_not_remove_it(app):
    sk.turn_on(app, L["stripe-integration"]); sk.turn_on(app, L["copywriting"])
    sk.turn_on(app, L["stripe-best-practices"], replace=[L["stripe-integration"].ref, L["copywriting"].ref])
    assert set(refs(app)) == {L["stripe-best-practices"].ref, L["copywriting"].ref}


def test_unrelated_skills_sit_together(app):
    sk.turn_on(app, L["seo-audit"]); sk.turn_on(app, L["copywriting"])
    assert len(refs(app)) == 2


def test_replacing_an_organisation_wide_skill_turns_it_off_for_this_app_only(app):
    sk.write_org_snapshot(app, [L["stripe-integration"].ref], [])
    sk.turn_on(app, L["stripe-best-practices"], replace=[L["stripe-integration"].ref])
    assert refs(app) == [L["stripe-best-practices"].ref]
    assert L["stripe-integration"].ref in sk.read_org(app)["uses"]          # the organisation's choice stands
    assert L["stripe-integration"].ref in sk.read_app(app)["off"]


def test_a_full_app_can_still_swap_one_for_one(app):
    from services.skill_overlap import keep_first
    base = keep_first(sorted((s for s in L.values() if ov.compare(s, L["stripe-integration"]) is None and
                              ov.compare(s, L["stripe-best-practices"]) is None), key=lambda s: s.ref))[0]
    for s in base[: sk.MAX_IN_USE - 1]:
        sk.turn_on(app, s)
    sk.turn_on(app, L["stripe-integration"])
    assert len(refs(app)) == sk.MAX_IN_USE
    sk.turn_on(app, L["stripe-best-practices"], replace=[L["stripe-integration"].ref])
    assert len(refs(app)) == sk.MAX_IN_USE


def test_a_skill_the_organisation_adds_later_never_sits_beside_one_the_app_chose(app):
    sk.turn_on(app, L["stripe-integration"])
    sk.write_org_snapshot(app, [L["stripe-best-practices"].ref], [])
    assert refs(app) == [L["stripe-integration"].ref]                      # the app's own choice has priority
    (held, because), = sk.held_back(app)
    assert held.skill.ref == L["stripe-best-practices"].ref and because.ref == L["stripe-integration"].ref


def test_the_held_skill_never_reaches_an_agent(app):
    sk.turn_on(app, L["stripe-integration"])
    sk.write_org_snapshot(app, [L["stripe-best-practices"].ref], [])
    text = " ".join(sk.block_for(a, app) for a in sk.AGENTS) + sk.smith_section(app)
    assert L["stripe-integration"].name in text
    assert lib.body_of(L["stripe-best-practices"])[:120] not in text


def test_removing_the_one_that_wins_lets_the_held_one_in(app):
    sk.turn_on(app, L["stripe-integration"])
    sk.write_org_snapshot(app, [L["stripe-best-practices"].ref], [])
    sk.turn_off(app, L["stripe-integration"])
    assert refs(app) == [L["stripe-best-practices"].ref] and sk.held_back(app) == []


def test_two_overlapping_skills_added_at_once_leave_exactly_one(app):
    a, b = L["stripe-integration"], L["stripe-best-practices"]

    def go(s):
        try:
            sk.turn_on(app, s); return "ok"
        except sk.SkillClash:
            return "clash"
    for _ in range(5):
        for r in sk.effective(app)[0]:
            sk.turn_off(app, r.skill)
        with cf.ThreadPoolExecutor(2) as pool:
            res = sorted(pool.map(go, [a, b]))
        assert res == ["clash", "ok"] and len(refs(app)) == 1


def test_a_written_skill_overlapping_a_library_one_is_caught(app):
    mine = lib.Skill(ref="org:our-stripe", slug="our-stripe", source="org", name="Our Stripe payments",
                     description="How we integrate Stripe payment webhooks and checkout.",
                     summary="How we integrate Stripe payment webhooks and checkout.", category="integrations",
                     tags=("stripe", "payments"))
    sk.turn_on(app, L["stripe-integration"])
    with pytest.raises(sk.SkillClash):
        sk.turn_on(app, mine)


def test_choosing_the_held_skill_over_the_one_that_wins_swaps_them_without_duplicates(app):
    sk.turn_on(app, L["stripe-integration"])
    sk.write_org_snapshot(app, [L["stripe-best-practices"].ref], [])
    assert [h.skill.ref for h, _ in sk.held_back(app)] == [L["stripe-best-practices"].ref]
    sk.turn_on(app, L["stripe-best-practices"], replace=[L["stripe-integration"].ref])
    assert refs(app) == [L["stripe-best-practices"].ref] and sk.held_back(app) == []
    uses = [u["ref"] for u in sk.read_app(app)["uses"]]
    assert len(uses) == len(set(uses))
