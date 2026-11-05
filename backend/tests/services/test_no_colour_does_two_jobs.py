"""No colour does two jobs.

Claimsdesk's design named `accent` and `warning` both `#E0962A` (2026-11-06):
the one thing to press on every screen would have looked exactly like the
badge on an overdue claim. Nothing checked. Of 111 palettes on disk, 30 had two
signal roles at the same value — accent = warning in 17 of them.
"""
from __future__ import annotations

from services.blueprint.executors import NODE_TASKS
from services.blueprint.projection import triplet_oklab
from services.blueprint.verification import (
    SIGNAL_DISTANCE, check_design_system, check_palette_signals,
)

CLAIMS = {
    "background": "#11161F", "surface": "#1A2130", "textPrimary": "#EDF1F7",
    "textSecondary": "#9BA7BD", "primary": "#3D5A99", "accent": "#E0962A",
    "accentSubtle": "#3A2F1C", "inverse": "#2A3650", "border": "#313C54",
    "inkFaint": "#6B7792", "inkBrand": "#8FB0F5", "hairline": "#262F42",
    "success": "#3FA56D", "danger": "#D9544A", "warning": "#E0962A",
}


def _doc(**colors):
    return {"designSystem": {"colors": {**CLAIMS, **colors}}}


def _ids(doc):
    return {f.artifact_id for f in check_palette_signals(doc)}


def test_the_accent_that_is_also_the_warning_is_named():
    findings = check_palette_signals(_doc())
    assert [f.artifact_id for f in findings] == ["colors.accent~warning"]
    detail = findings[0].detail
    assert "colors.accent (#E0962A)" in detail and "colors.warning (#E0962A)" in detail
    assert "the same colour" in detail and "Move one of them" in detail


def test_it_goes_to_the_design_system_while_it_can_still_change():
    """On the Design↔DesignSystem edge, so the observer sends it back to the
    node that wrote the palette before any page is written against it."""
    hit = [f for f in check_design_system(_doc()) if f.artifact_id == "colors.accent~warning"]
    assert hit and hit[0].section == "designSystem" and hit[0].edge == "Design↔DesignSystem"


def test_a_twin_that_is_not_identical_is_still_a_twin():
    # Two ambers from a real palette, 0.029 apart in OKLab.
    assert _ids(_doc(accent="#B98637", warning="#B57A2F")) == {"colors.accent~warning"}


def test_a_status_named_danger_is_the_destructive_role():
    assert "colors.primary~destructive" in _ids(_doc(warning="#E8C547", danger="#3D5A99"))


def test_a_palette_whose_signals_differ_passes():
    assert _ids(_doc(warning="#E8C547")) == set()          # a yellow beside the amber


def test_moving_to_a_neighbouring_amber_is_not_moving():
    """The first warning this file tried as the fix, #C7A33A, is 0.047 from
    the accent: another amber. The check said so before the author did."""
    assert _ids(_doc(warning="#C7A33A")) == {"colors.accent~warning"}


def test_the_same_hue_far_apart_in_lightness_reads_as_another_thing():
    assert _ids(_doc(warning="#7A4A0E")) == set()


def test_a_drawn_palette_is_the_files_to_answer_for():
    doc = _doc()
    doc["designSystem"]["derivedFromFigma"] = True
    assert check_palette_signals(doc) == []


def test_the_distance_is_how_different_colours_look():
    """OKLab, because HSL distance is not perceptual: black to white is 1.0."""
    black, white = triplet_oklab("0 0% 0%"), triplet_oklab("0 0% 100%")
    assert abs(white[0] - 1.0) < 1e-6 and black == (0.0, 0.0, 0.0)
    assert 0.02 < SIGNAL_DISTANCE <= 0.06


def test_the_design_system_is_told_the_rule_it_is_held_to():
    t = NODE_TASKS["design_system"]
    assert "NO COLOUR DOES TWO JOBS" in t and "move the status colour, not the accent" in t


def test_a_status_the_palette_never_named_is_said_to_be_the_default():
    """A burnt-orange accent with no warning named meets the contract's default
    amber: it renders, so it counts, and the fix is to name a warning."""
    doc = {"designSystem": {"colors": {"primary": "#125E8A", "accent": "#B4541A"}}}
    [f] = check_palette_signals(doc)
    assert f.artifact_id == "colors.accent~warning"
    assert "warning (not named, so the contract's default" in f.detail
