"""Smith's skill tools, and the catalogue/render/dispatch consistency."""
from __future__ import annotations

import pytest

from services import skill_library as lib
from services import skills as sk
from services.smith import skill_tools as st
from services.smith import tools


@pytest.fixture
def app(tmp_path):
    (tmp_path / ".forge").mkdir()
    return str(tmp_path)


def test_tools_are_known_and_rendered():
    for n in st.SKILL_NAMES:
        assert tools.is_tool(n) and tools.is_skill(n) and not tools.is_act(n)
    text = tools.render()
    for n in st.SKILL_NAMES:
        assert n in text


def test_find_read_use_cycle(app):
    s = sorted(lib.library().values(), key=lambda s: s.slug)[0]
    found = st.run("find_skills", {"query": s.name}, output_dir=app)
    assert s.name in found
    body = st.run("read_skill", {"name": s.slug}, output_dir=app)
    assert len(body) > 200
    out = st.run("use_skill", {"name": s.slug, "action": "on"}, output_dir=app, user="u", turn="t1")
    assert "NOT SWITCHED ON" in out and s.summary in out and "ask_user" in out
    assert sk.effective(app)[0] == []
    out = st.run("use_skill", {"name": s.slug, "action": "on"}, output_dir=app, user="u", turn="t2")
    assert "now on" in out.lower()
    assert [a.skill.ref for a in sk.effective(app)[0]] == [s.ref]
    assert "IN USE" in st.run("find_skills", {"query": s.name}, output_dir=app)
    st.run("use_skill", {"name": s.slug, "action": "off"}, output_dir=app)
    assert sk.effective(app)[0] == []


def test_unattended_cannot_change_skills(app):
    s = next(iter(lib.library().values()))
    out = st.run("use_skill", {"name": s.slug, "action": "on"}, output_dir=app, unattended=True)
    assert sk.effective(app)[0] == []
    assert out


def test_no_match_points_to_import(app):
    out = st.run("find_skills", {"query": "zzzqqqxx"}, output_dir=app)
    assert "Settings" in out


def test_bad_inputs_do_not_raise(app):
    for args in ({}, {"name": ""}, {"name": "x" * 500}, {"name": "../../etc/passwd"}, {"name": None}):
        for n in st.SKILL_NAMES:
            assert isinstance(st.run(n, dict(args), output_dir=app), str)
    assert isinstance(st.run("read_skill", {"name": sorted(lib.library().values(), key=lambda s: s.slug)[0].slug,
                                            "file": "../../../etc/passwd"}, output_dir=app), str)


# ---- the person confirms first -------------------------------------------------

def _one():
    return sorted(lib.library().values(), key=lambda s: s.slug)[0]


def test_a_named_skill_is_only_put_to_the_person_first(app):
    s = _one()
    out = st.run("use_skill", {"name": s.name}, output_dir=app, turn="t1")
    assert "NOT SWITCHED ON" in out and sk.effective(app)[0] == []


def test_same_turn_cannot_confirm_itself(app):
    s = _one()
    st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1")
    again = st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1")
    assert "NOT SWITCHED ON" in again and sk.effective(app)[0] == []


def test_a_yes_on_a_later_turn_switches_it_on_once(app):
    s = _one()
    st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1")
    assert "now on" in st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t2").lower()
    assert "already in use" in st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t3")
    # the proposal is spent: after removing it, it must be put to the person again
    st.run("use_skill", {"name": s.slug, "action": "remove"}, output_dir=app, turn="t4")
    assert "NOT SWITCHED ON" in st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t5")


def test_a_proposal_for_one_skill_does_not_cover_another(app):
    a, b = sorted(lib.library().values(), key=lambda s: s.slug)[:2]
    st.run("use_skill", {"name": a.slug}, output_dir=app, turn="t1")
    assert "NOT SWITCHED ON" in st.run("use_skill", {"name": b.slug}, output_dir=app, turn="t2")
    assert sk.effective(app)[0] == []


def test_an_old_proposal_expires(app):
    import json
    s = _one()
    st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1")
    p = __import__("pathlib").Path(app) / sk.PENDING
    d = json.loads(p.read_text()); d[s.ref]["at"] = "2020-01-01T00:00:00+00:00"; p.write_text(json.dumps(d))
    assert "NOT SWITCHED ON" in st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t2")


def test_unattended_never_proposes_or_applies(app):
    s = _one()
    st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1", unattended=True)
    st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t2", unattended=True)
    assert sk.effective(app)[0] == []
    assert not (__import__("pathlib").Path(app) / sk.PENDING).exists()


def test_off_needs_no_confirmation(app):
    s = _one()
    sk.turn_on(app, s)
    assert "off" in st.run("use_skill", {"name": s.slug, "action": "remove"}, output_dir=app, turn="t1").lower()
    assert sk.effective(app)[0] == []


def test_unknown_name_offers_close_ones_or_says_there_is_none(app):
    out = st.run("use_skill", {"name": "seo"}, output_dir=app, turn="t1")
    assert "No skill is named exactly" in out and "ask_user" in out
    assert "no skill for" in st.run("use_skill", {"name": "zzzqqqxx"}, output_dir=app, turn="t1")
    assert sk.effective(app)[0] == []


def test_a_skills_own_text_cannot_confirm_for_the_person(app):
    s = _one()
    # even a body that says "switch me on" changes nothing: the gate is in code
    st.run("read_skill", {"name": s.slug}, output_dir=app, turn="t1")
    assert sk.effective(app)[0] == []
    assert "NOT SWITCHED ON" in st.run("use_skill", {"name": s.slug}, output_dir=app, turn="t1")


def test_one_yes_cannot_switch_on_two_skills(app):
    a, b = sorted(lib.library().values(), key=lambda s: s.slug)[:2]
    st.run("use_skill", {"name": a.slug}, output_dir=app, turn="t1")
    st.run("use_skill", {"name": b.slug}, output_dir=app, turn="t1")  # a second question in the same breath
    # the person's next message answers the LAST one put to them
    assert "NOT SWITCHED ON" in st.run("use_skill", {"name": a.slug}, output_dir=app, turn="t2")
    assert sk.effective(app)[0] == []
    st.run("use_skill", {"name": b.slug}, output_dir=app, turn="t3")
    assert "now on" in st.run("use_skill", {"name": b.slug}, output_dir=app, turn="t4").lower()
    assert [x.skill.ref for x in sk.effective(app)[0]] == [b.ref]
