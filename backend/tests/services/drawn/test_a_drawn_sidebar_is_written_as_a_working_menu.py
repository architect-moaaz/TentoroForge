"""A drawn sidebar is written as a menu that works (services/drawn/rail.py): the
designer's look with its words, icons and links as data, and none of the
drawing's example people shown to everyone.
"""
from __future__ import annotations

from pathlib import Path

from types import SimpleNamespace

import pytest

from services.drawn import project, rail
from services.drawn import rail_parts as R
from services.drawn.tsx import Assets, Emitter


def _box(w=215, h=40):
    return {"x": 0, "y": 0, "width": w, "height": h}


def text(s, w=100):
    return {"type": "TEXT", "name": "Label", "characters": s, "absoluteBoundingBox": _box(w, 20)}


def icon(node_id="i"):
    return {"type": "INSTANCE", "id": node_id, "name": "Icon", "absoluteBoundingBox": _box(18, 18),
            "children": [{"type": "VECTOR", "name": "Vector", "absoluteBoundingBox": _box(10, 10)}]}


def guide():
    return {"type": "RECTANGLE", "name": "Guide", "absoluteBoundingBox": _box(2, 32)}


def strip(name, kids, h=40):
    return {"type": "INSTANCE", "name": name, "layoutMode": "HORIZONTAL", "absoluteBoundingBox": _box(215, h),
            "children": kids}


def column(name, kids, **more):
    return {"type": "FRAME", "name": name, "layoutMode": "VERTICAL", "absoluteBoundingBox": _box(215, 400),
            "children": kids, **more}


def sidebar():
    return column("Side", [
        {"type": "FRAME", "name": "Logo", "absoluteBoundingBox": _box(100, 40), "children": [text("Brand")]},
        {"type": "FRAME", "name": "Person", "absoluteBoundingBox": _box(100, 40),
         "children": [text("Sara Ahmed"), text("Staff Nurse")]},
        column("Menu", [
            strip("a", [icon("1"), text("Home")]),
            strip("b", [text("MY CAREER")], h=24),
            strip("c", [icon("2"), text("Jobs"), icon("3")]),
            column("Sub", [strip("d", [guide(), text("Find")], h=32), strip("e", [guide(), text("Saved")], h=32)]),
            strip("f", [icon("4"), text("Messages"), {"type": "FRAME", "name": "Count", "layoutMode": "HORIZONTAL",
                                                   "absoluteBoundingBox": _box(24, 20), "children": [text("2", 8)]}]),
        ]),
        column("Footer", [text("Plan note")]),
    ])


def built():
    side = sidebar()
    return rail.build(R.cut(side), Emitter(assets=Assets()), side)


ROUTES = {"Home": "/home", "Find": "/jobs", "Messages": "/messages"}


def test_each_look_is_drawn_once_with_its_words_left_open():
    b = built()
    assert set(b.templates) == {"Heading", "Row", "RowCount", "Group", "Child"}
    for name, source in b.templates.items():
        assert "{props.label}" in source, name
    assert "{props.count}" in b.templates["RowCount"]
    assert "src={props.icon}" in b.templates["Row"]
    # The arrow is the drawing's own, not an icon of the entry.
    assert "src={props.icon}" in b.templates["Group"] and b.templates["Group"].count("<img") == 2


def test_the_example_person_is_not_drawn_for_everyone():
    b = built()
    assert b.left_out == ["Person", "Footer"]
    out = rail.source(b, ROUTES.get)
    assert "Sara Ahmed" not in out and "Plan note" not in out
    assert "Brand" in out


def test_the_menu_is_data_in_drawn_order_and_headings_and_groups_are_not_links():
    import json

    out = rail.source(built(), lambda label: ROUTES.get(label, ""))
    data = json.loads(out.split("const RAIL: Item[] = ", 1)[1].split(";\n", 1)[0])
    assert [(i["kind"], i["label"]) for i in data] == [
        ("row", "Home"), ("heading", "MY CAREER"), ("group", "Jobs"), ("row", "Messages")]
    assert [(c["label"], c["href"]) for c in data[2]["children"]] == [("Find", "/jobs"), ("Saved", "")]
    assert [i["href"] for i in data] == ["/home", "", "", "/messages"]
    assert data[3]["count"] == "2"


def test_an_entry_with_no_page_is_drawn_but_is_not_a_link():
    out = rail.source(built(), lambda label: "")
    assert 'data-nav-soon=""' in out
    assert '"href": "/' not in out


def test_each_link_is_a_nav_item_so_the_page_you_are_on_is_lit():
    out = rail.source(built(), ROUTES.get)
    assert '<a href={props.href} data-nav-item=""' in out


def test_the_rail_is_a_desktop_rail_and_holds_the_apps_own_controls_in_its_foot():
    b = built()
    out = rail.source(b, ROUTES.get)
    assert "hidden md:flex" in out
    assert "{props.footer}" in out
    assert "export const DRAWN_RAIL = true;" in out


def test_a_menu_with_no_headings_still_writes():
    side = column("Side", [column("Menu", [strip(n, [icon(str(i)), text(n)]) for i, n in enumerate("abc")])])
    b = rail.build(R.cut(side), Emitter(assets=Assets()), side)
    out = rail.source(b, lambda label: "/x")
    assert "function Row(" in out and "function Heading(" not in out


class _Prepared:
    def __init__(self, rails, shells=None):
        self.rails = rails
        self.shells = shells or {}


def _app(tmp_path):
    root = tmp_path / "app"
    (root / "src" / "components").mkdir(parents=True)
    return root


def test_a_design_of_one_product_gets_its_rail_written(tmp_path, monkeypatch):
    root = _app(tmp_path)
    monkeypatch.setattr("services.drawn.convert.prepare", lambda doc, out: _Prepared({"shell": built()}))
    monkeypatch.setattr(project, "label_resolver", lambda doc, shell, out=None: ROUTES.get)
    got = project.project_rail({}, tmp_path, root, [{"key": "shell"}])
    assert got["rail"] is True and got["left_out"] == ["Person", "Footer"]
    assert "export const DRAWN_RAIL = true;" in (root / project.RAIL).read_text(encoding="utf-8")


def test_an_app_whose_frame_is_forges_own_still_gets_the_drawn_rail(tmp_path, monkeypatch):
    # No "shell" view (Ditans): the frame the drawing was read in stands in for it.
    root = _app(tmp_path)
    seen = {}
    monkeypatch.setattr("services.drawn.convert.prepare", lambda doc, out: _Prepared(
        {"shell": built()}, {"shell": {"frame": "FIGMA-001/2:2180", "portal": ""}}))

    def resolver(doc, shell, out=None):
        seen.update(shell)
        return ROUTES.get
    monkeypatch.setattr(project, "label_resolver", resolver)
    assert project.project_rail({}, tmp_path, root, [])["rail"] is True
    assert seen == {"key": "shell", "frame": "FIGMA-001/2:2180", "portal": ""}


def test_no_drawing_and_no_shell_view_keeps_the_stub(tmp_path, monkeypatch):
    root = _app(tmp_path)
    monkeypatch.setattr("services.drawn.convert.prepare", lambda doc, out: _Prepared({}))
    assert project.project_rail({}, tmp_path, root, []) == {"rail": False}
    assert "DRAWN_RAIL = false" in (root / project.RAIL).read_text(encoding="utf-8")


def test_a_design_of_several_products_keeps_the_stub(tmp_path):
    root = _app(tmp_path)
    (root / project.RAIL).write_text("export const DRAWN_RAIL = true;", encoding="utf-8")   # a stale one
    assert project.project_rail({}, tmp_path, root, [{"key": "a"}, {"key": "b"}]) == {"rail": False}
    assert "DRAWN_RAIL = false" in (root / project.RAIL).read_text(encoding="utf-8")


def test_a_design_with_no_menu_in_its_sidebar_keeps_the_stub(tmp_path, monkeypatch):
    root = _app(tmp_path)
    monkeypatch.setattr("services.drawn.convert.prepare", lambda doc, out: _Prepared({}))
    assert project.project_rail({}, tmp_path, root, [{"key": "shell"}]) == {"rail": False}
    assert "DRAWN_RAIL = false" in (root / project.RAIL).read_text(encoding="utf-8")


def test_a_rail_that_cannot_be_written_leaves_the_apps_own_frame(tmp_path, monkeypatch):
    root = _app(tmp_path)

    def boom(doc, out):
        raise RuntimeError("no stored frames")

    monkeypatch.setattr("services.drawn.convert.prepare", boom)
    got = project.project_rail({}, tmp_path, root, [{"key": "shell"}])
    assert got["rail"] is False and "no stored frames" in got["why"]
    assert "DRAWN_RAIL = false" in (root / project.RAIL).read_text(encoding="utf-8")


FIGMA = Path(__file__).resolve().parents[3] / "data" / "figma-test" / "ditans" / "node_2-2179.json"


@pytest.mark.skipif(not FIGMA.exists(), reason="the Ditans design is a local file, not kept in the repository")
def test_the_ditans_sidebar_is_written_without_its_example_person():
    from services.drawn import shell
    from services.figma_pipeline import find_frame, load_figma_json

    doc = find_frame(load_figma_json(FIGMA), "2:2180")
    b = rail.build(R.cut(shell.read_screen(doc).sidebar), Emitter(assets=Assets()), doc)
    out = rail.source(b, {"Home": "/home", "Find jobs": "/jobs", "My applications": "/applications"}.get)
    assert "Sara Ahmed" not in out and "Premium trial" not in out and "Ditans Health" in out
    assert b.left_out == ["Candidate context", "Footer"]
    for label in ("MY CAREER", "My Jobs", "Find jobs", "My applications", "Offers", "Messages", "Settings"):
        assert f'"label": "{label}"' in out
    assert '"href": "/applications"' in out


def test_a_group_opens_and_closes_and_its_arrow_is_marked_to_turn():
    b = built()
    out = rail.source(b, ROUTES.get)
    assert 'data-arrow=""' in b.templates["Group"]
    assert "function Section(" in out and "aria-expanded={open}" in out
    # A hook is called once per component, never inside a loop's callback.
    assert out.count("usePathname()") == 2
    assert "rotate(-90deg)" in out


def test_the_page_you_are_on_is_lit_as_the_drawing_lights_one():
    b = built()
    out = rail.source(b, ROUTES.get)
    assert 'aria-current={on ? "page" : undefined}' in out
    # The layout's own paint for the current page is put back, so the drawn look shows.
    assert 'data-nav-item][data-active=\\"true\\"]{background:none!important' in out


@pytest.mark.skipif(not FIGMA.exists(), reason="the Ditans design is a local file, not kept in the repository")
def test_the_ditans_lit_entry_becomes_the_look_of_the_page_you_are_on():
    from services.drawn import shell
    from services.figma_pipeline import find_frame, load_figma_json

    doc = find_frame(load_figma_json(FIGMA), "2:2180")
    b = rail.build(R.cut(shell.read_screen(doc).sidebar), Emitter(assets=Assets()), doc)
    assert "ChildLit" in b.templates and "{props.label}" in b.templates["ChildLit"]
    # Rows and groups were not drawn lit: they borrow the fill of the one that was.
    assert "RowLit" not in b.templates and b.lit_fill
    out = rail.source(b, {"Find jobs": "/jobs"}.get)
    assert "lit={<ChildLit label={c.label} />}" in out


def test_an_entry_a_screen_lights_leads_to_that_screens_page(monkeypatch):
    from services.drawn import rail_parts, shell as _shell
    from services.figma import store
    doc = {"designSources": [{"id": "F", "treatAs": "specification",
                              "frames": [{"nodeId": "1:1"}, {"nodeId": "1:2"}]}],
           "pages": [{"id": "P1", "name": "Jobs", "route": "/jobs", "figmaFrame": "1:1"},
                     {"id": "P2", "name": "Job details", "route": "/jobs/[id]", "figmaFrame": "1:2"}]}
    monkeypatch.setattr(store, "load_screen", lambda sid, nid, out: SimpleNamespace(structure={"document": {"id": nid}}))
    monkeypatch.setattr(_shell, "read_screen", lambda d: SimpleNamespace(sidebar={"id": d["id"]}))
    lit = {"1:1": "Find jobs", "1:2": "Find jobs"}
    monkeypatch.setattr(rail_parts, "cut", lambda side: SimpleNamespace(entries=[
        SimpleNamespace(label=lit[side["id"]], lit=True), SimpleNamespace(label="Saved jobs", lit=False)]))
    resolve = project.label_resolver(doc, {"key": "shell", "frame": "F/1:1"}, "out")
    assert resolve("Find jobs") == "/jobs"            # never the page that needs a record
    assert resolve("Saved jobs") == ""                # not lit anywhere, named like no page
    # Without the screens (no output_dir), the finder is as it was.
    assert project.label_resolver(doc, {"key": "shell", "frame": "F/1:1"})("Find jobs") == ""


def test_each_entry_carries_who_may_open_its_page():
    b = built()
    out = rail.source(b, ROUTES.get, roles_of={"/messages": ["Recruiter"]}.get)
    assert '"href": "/messages",\n    "roles": [\n      "Recruiter"\n    ]' in out
    assert '"href": "/home",\n    "roles": []' in out           # everyone signed in
    assert 'forRole(RAIL, props.role ?? "")' in out and "role?: string" in out


def test_without_roles_every_entry_is_everyones():
    out = rail.source(built(), ROUTES.get)
    assert '"roles": [\n      "' not in out
