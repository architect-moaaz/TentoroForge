"""Milestone 3, step 2: React is written from the IR alone, the same every time."""
import copy

from services.figma_pipeline.ir import figma_json_to_ir
from services.figma_pipeline.ir_to_react import ir_assets, ir_to_react
from tests.services.figma_pipeline.test_a_figma_frame_becomes_a_clean_ir import _frame


def _code(**kw) -> str:
    return ir_to_react(figma_json_to_ir(_frame()), **kw)


def _line(code: str, node_id: str) -> str:
    return next(line for line in code.splitlines() if f'data-node="{node_id}"' in line)


def test_the_same_ir_gives_the_same_code():
    assert _code() == ir_to_react(figma_json_to_ir(copy.deepcopy(_frame())))


def test_the_page_is_a_component_named_after_the_frame():
    assert _code().startswith("export default function JobDetailsView() {")


def test_text_is_a_p_with_every_drawn_value():
    line = _line(_code(), "1:2")
    assert line.strip().startswith("<p ") and ">Nurse, ICU</p>" in line
    for cls in ("font-['Inter']", "text-[24px]", "font-[600]", "leading-[29.05px]", "text-[#000000]", "self-stretch"):
        assert cls in line


def test_the_button_is_flex_with_its_gradient_radius_and_shadow():
    line = _line(_code(), "1:3")
    for cls in ("flex flex-row", "justify-center items-center", "gap-x-[8px]", "rounded-[12px]",
                "shadow-[0px_4px_12px_0px_rgba(0,0,0,0.2)]"):
        assert cls in line
    assert '"backgroundImage": "linear-gradient(90deg, #0443fa 0%, #0a74cf 100%)"' in line


def test_icons_and_photos_point_at_the_exported_files():
    code = _code()
    assert 'src="/drawn/1-4.svg"' in _line(code, "1:4")
    assert "url(/drawn/1-6.png)" in _line(code, "1:6")
    assert ir_assets(figma_json_to_ir(_frame())) == {"1-4.svg": ("1:4", "svg"), "1-6.png": ("1:6", "png")}


def test_a_page_height_box_grows_but_exactly_as_drawn_still_clips():
    assert "overflow-hidden" not in _line(_code(), "1:1")
    assert "overflow-hidden" in _line(_code(scrolls=False), "1:1")


def test_a_shell_keeps_its_slot_and_shows_the_page_inside_it():
    code = ir_to_react(figma_json_to_ir(_frame()), name="Shell", slot="1:3")
    assert code.startswith('import type { ReactNode } from "react";')
    assert ("export default function Shell({ children }: { children?: ReactNode; nav?: unknown; "
            "controls?: ReactNode })") in code
    assert "{children}" in code and "Apply now" not in code      # the slot's drawn content is replaced
    assert "Nurse, ICU" in code                                   # the rest of the frame stays


def test_a_part_fills_its_place_instead_of_the_screen():
    button = figma_json_to_ir(_frame())["children"][1]
    code = ir_to_react(button, name="ApplyButton", part=True)
    first = _line(code, "1:3")
    assert "w-full" in first and "min-h-screen" not in first
    assert "Apply now" in code


def test_the_hidden_layer_is_not_written():
    assert 'data-node="1:7"' not in _code()
