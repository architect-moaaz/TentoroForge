"""The frame is this product's — decided, and drawn beyond where the menu sits.

Of 95 apps on disk (2026-12-31) the shell's chrome, tone and sign-in varied,
and still every app read as one product: each kept one lockup (its initial on
an accent tile), one way of drawing a destination (a rounded pill), one group
heading (small spaced capitals) and one edge (a hairline). The design agent now
states four more parts of `shell` — `mark`, `item`, `groups`, `edge` — and a
`why`; a design that leaves one out goes back to it; a Blueprint that states
none gets them read off its register and personality; the layout draws each.
"""
import json
import re
from pathlib import Path

from services.blueprint.executors import NODE_TASKS
from services.blueprint.projection import (
    FRAME_EDGES, GROUP_HEADS, MARKS, NAV_ITEMS, SHELL_CHOICES, SHELL_IDENTITY_PATH, derive_shell,
    project_shell_identity,
)
from services.blueprint.verification import check_design_system, check_shell

ROOT = Path(__file__).resolve().parents[2]
LAYOUT = ROOT / "templates/app-foundation/src/app/(dashboard)/layout.tsx"
FULL = {"chrome": "wide-rail", "auth": "top-anchored", "tone": "light", "mark": "glyph",
        "markGlyph": "truck", "item": "bar", "groups": "caps", "edge": "hairline",
        "why": "a claims handler works the queue all day at a desk"}


def _doc(**design):
    pages = [{"id": f"PAGE-{i:03d}", "route": f"/p{i}"} for i in range(1, 7)]
    return {"designSystem": {"colors": {"primary": "#123456"}, **design}, "navigation": {}, "pages": pages}


def _look(**design):
    s = derive_shell(_doc(**design))
    return (s["mark"], s["item"], s["groups"], s["edge"])


def test_a_stated_frame_is_drawn_as_stated():
    s = derive_shell(_doc(shell=FULL))
    assert {k: s[k] for k in FULL} == FULL


def test_products_that_describe_themselves_differently_get_different_frames():
    tool = _look(register="utility", visualPersonality="a dense operations console", informationDensity="compact")
    magazine = _look(register="editorial", visualPersonality="a calm editorial reading app",
                     elevation={"scheme": "layered"})
    family = _look(register="warm", visualPersonality="a warm, friendly app for families")
    assert len({tool, magazine, family}) == 3
    assert tool[:3] == ("outlined", "bar", "caps") and magazine[:2] == ("wordmark", "ink")
    assert family[:2] == ("monogram", "pill")
    # The editorial product floats its rail, which is raised already: no second edge.
    assert derive_shell(_doc(register="editorial", visualPersonality="a calm editorial reading app"))["chrome"] \
        == "floating-rail" and magazine[3] == "seamless"
    assert _look(elevation={"scheme": "layered"})[3] == "shadow" and _look()[3] == "hairline"
    assert _look(shell={"tone": "dark"})[3] == "seamless"


def test_a_glyph_needs_the_symbol_only_the_designer_can_name():
    s = derive_shell(_doc(shell={**FULL, "markGlyph": ""}))
    assert s["mark"] != "glyph" and "markGlyph" not in s


def test_every_derived_part_is_one_the_frame_draws():
    for design in ({}, {"register": "luxe"}, {"informationDensity": "compact"},
                   {"navigationApproach": "a narrow icon rail"}, {"visualPersonality": "bold and vivid"},
                   {"shell": {"chrome": "dock", "item": "nonsense", "edge": "glow"}}):
        s = derive_shell(_doc(**design))
        for part, choices in SHELL_CHOICES.items():
            assert s[part] in choices, (design, part, s[part])
    assert derive_shell(_doc(navigationApproach="a narrow icon rail"))["groups"] == "rules"


def test_the_frame_look_is_written_where_the_layout_reads_it(tmp_path):
    project_shell_identity(_doc(shell=FULL), tmp_path)
    layout = json.loads((tmp_path / SHELL_IDENTITY_PATH).read_text())["layout"]
    assert {k: layout[k] for k in ("mark", "markGlyph", "item", "groups", "edge")} == {
        "mark": "glyph", "markGlyph": "truck", "item": "bar", "groups": "caps", "edge": "hairline"}


def test_a_frame_left_undecided_goes_back_to_the_design_agent():
    assert check_shell(_doc(shell=FULL)) == []
    named = {f.artifact_id for f in check_shell(_doc(shell={"chrome": "topbar", "auth": "brand-wash"}))}
    assert named == {"shell.tone", "shell.mark", "shell.item", "shell.groups", "shell.edge", "shell.why"}
    [f] = check_shell(_doc(shell={**FULL, "item": "tabs"}))
    assert f.artifact_id == "shell.item" and "'tabs'" in f.detail and "pill, bar, block, ink" in f.detail
    [f] = check_shell(_doc(shell={**FULL, "markGlyph": " "}))
    assert f.artifact_id == "shell.markGlyph"
    # On the edge the observer sends back to the node that wrote the design.
    hit = [f for f in check_design_system(_doc()) if f.artifact_id == "shell.mark"]
    assert hit and hit[0].section == "designSystem" and hit[0].edge == "Design↔DesignSystem"


def test_a_design_read_off_figma_draws_its_own_frame():
    assert check_shell(_doc(derivedFromFigma=True)) == []


def test_the_design_agent_is_asked_for_each_part_and_why():
    t = NODE_TASKS["design_system"]
    for part in ("shell.mark", "shell.markGlyph", "shell.item", "shell.groups", "shell.edge", "shell.why"):
        assert f"`{part}`" in t, part
    for value in (*MARKS, *NAV_ITEMS, *GROUP_HEADS, *FRAME_EDGES):
        assert f"`{value}`" in t, value
    assert "comes back to you" in t


def test_the_contract_carries_the_same_choices():
    schema = json.dumps(json.loads((ROOT / "contracts/blueprint.schema.json").read_text()))
    for part, choices in (("mark", MARKS), ("item", NAV_ITEMS), ("groups", GROUP_HEADS), ("edge", FRAME_EDGES)):
        assert json.dumps({"type": "string", "enum": list(choices)})[1:-1] in schema, part
    src = (ROOT.parent / "packages/schema/src/blueprint/blueprint.ts").read_text()
    assert "markGlyph: z.string().optional()" in src and "why: z.string().optional()" in src


def test_the_layout_draws_every_choice():
    layout = LAYOUT.read_text()
    assert '["groupHeads", "groups"]' in layout and '["markGlyph", "markGlyph"]' in layout
    css = layout[layout.index("const SHELL_LOOK_CSS"):layout.index('].join("")')]
    for attr, values in (("mark", ("outlined", "wordmark", "glyph")), ("item", ("bar", "block", "ink")),
                         ("groups", ("quiet", "rules")), ("edge", ("shadow", "seamless"))):
        for v in values:
            assert f'[data-shell-{attr}="{v}"]' in css, (attr, v)
    # The unstated case is the frame apps already had: no attribute, no rule.
    assert '"data-shell-mark": id.mark' in layout
    # Every frame's outer element carries the look; every lockup is the one monogram.
    assert layout.count("{...shellLook(identity)}") == 3
    assert "appName.slice(0, 1)}</span>" not in layout
    assert layout.count("<ShellMonogram ") == 4
    # The rails and the top bar can be told apart by the edge rules.
    assert layout.count('data-shell-rail=""') == 2 and 'data-shell-bar=""' in layout
    assert re.search(r'data-nav-heading="" data-first=\{gi === 0', layout)


def test_the_library_sidebar_follows_the_same_mark():
    side = (ROOT.parent / "packages/library/src/components/SideNav/SideNav.tsx").read_text()
    assert 'data-shell-monogram=""' in side and 'data-shell-name=""' in side
    assert ".tf-sidenav [data-shell-monogram]" in LAYOUT.read_text()


def test_smith_knows_every_part_it_can_change():
    from services.smith import loop
    src = Path(loop.__file__).read_text()
    for word in ("`mark`", "`item`", "`groups`", "`edge`", "`why`", "markGlyph"):
        assert word in src, word


def test_the_top_bar_wears_the_tone_the_rails_do():
    """The top bar read only the old pipeline's design-spec paint, so every
    top-bar app drew one dark bar with a scaffold blue dot, whatever its tone."""
    layout = LAYOUT.read_text()
    assert "id={{ ...identity, ...(navProps.bg ? { bg: navProps.bg, text: navProps.text" in layout
    top = layout[layout.index("function TopNav("):layout.index("function PersonaPillsNav(")]
    assert '"#2563eb"' not in top and 'hsl(var(--primary))' in top
    assert '<header data-shell-bar=""' in top and '<span data-shell-name="">{appName}</span>' in top
