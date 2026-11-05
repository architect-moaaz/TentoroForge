"""A page is told what the kit's parts take and return, not only their names.

Claimsdesk's queue page read `.tone` off a `DeadlineStatus` whose fields are
`label`, `urgent` and `overdue`, and spent five compile rounds being told so
(2026-11-06). It had been handed `import { DeadlineStatus, getDeadlineStatus }`
and a purpose line; the name sat beside `ChipTone` and `claimStatusTone`, the
guess was reasonable, and the page writer cannot open the kit to check. The
same blindness wrote `upcoming | in_house | departed` two days earlier.
"""
from __future__ import annotations

from services.blueprint.component_kit import declarations, kit_declarations
from services.blueprint.ui_engineer import system_prompt

FORMAT = '''"use client";
export type ChipTone = 'neutral' | 'overdue' | 'closed';
export interface DeadlineStatus {
  label: string;
  urgent: boolean;
  overdue: boolean;
}
type Internal = { secret: string };
type Hidden = { never: true };
export function getDeadlineStatus(deadlineIso: string, now: Date = new Date()): DeadlineStatus {
  const diff = new Date(deadlineIso).getTime() - now.getTime();
  return { label: "x", urgent: diff < 0, overdue: diff < 0 };
}
export function shape(): { a: string; b: number } {
  return { a: "{", b: 1 };
}
export function onPick(cb: (value: string) => void, opts: Internal): void {
  cb("}");
}
export const LIMIT: number = 3;
'''


def test_an_interface_is_handed_over_whole():
    d = declarations(FORMAT)
    assert "export interface DeadlineStatus {\n  label: string;\n  urgent: boolean;\n  overdue: boolean;\n}" in d
    assert "export type ChipTone = 'neutral' | 'overdue' | 'closed';" in d


def test_a_function_is_its_signature_without_its_body():
    d = declarations(FORMAT)
    assert "export function getDeadlineStatus(deadlineIso: string, now: Date = new Date()): DeadlineStatus;" in d
    assert "getTime" not in d


def test_a_return_type_in_braces_is_not_mistaken_for_the_body():
    """Brace-matching alone takes the return type's `{` for the body — the
    same trap `_falls_through` fell in."""
    assert "export function shape(): { a: string; b: number };" in declarations(FORMAT)


def test_an_arrow_in_a_parameter_type_does_not_end_the_signature():
    assert "export function onPick(cb: (value: string) => void, opts: Internal): void;" in declarations(FORMAT)


def test_an_unexported_type_comes_along_only_when_a_signature_names_it():
    d = declarations(FORMAT)
    assert "type Internal = { secret: string };" in d
    assert "Hidden" not in d


def test_an_annotated_const_says_its_type():
    assert "export const LIMIT: number;" in declarations(FORMAT)


def _doc():
    return {"application": {"name": "x"}, "designSystem": {"colors": {}}, "composition": {},
            "pages": [], "data": {"entities": []},
            "componentKit": {"parts": [{"file": "format.ts", "code": FORMAT,
                                        "exports": ["DeadlineStatus", "getDeadlineStatus"]}]}}


def test_the_page_writer_reads_the_shapes():
    prompt = system_prompt(_doc())
    assert "Their shapes" in prompt and "A field that is not" in prompt
    assert "overdue: boolean;" in prompt
    assert '// "@/components/app/format"' in kit_declarations(_doc())


def test_a_kit_too_large_is_cut_at_a_file_boundary():
    from services.blueprint import component_kit
    big = {"componentKit": {"parts": [
        {"file": f"P{i}.ts", "code": f"export interface P{i} {{\n" + "  f: string;\n" * 80 + "}\n"}
        for i in range(20)]}}
    text = kit_declarations(big)
    assert len(text) <= component_kit.DECLARATIONS_CAP + 60
    assert text.endswith("// … the rest are in their files")
    assert text.count("export interface") == text.count("\n}"), "no interface is cut in half"
