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
    out = st.run("use_skill", {"name": s.slug, "action": "on"}, output_dir=app, user="u")
    assert "on" in out.lower()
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
