"""A phone screen wrote `<Empty action={{ label, onPress }} />` and the whole board screen crashed with "Objects are not valid
as a React child (found: object with keys {label, onPress})" (Tasklane, 2026-11-26): the kit's `Empty` only took a ready-made
button. It takes both now."""
from pathlib import Path

STATES = Path(__file__).resolve().parents[2] / "templates" / "native" / "src" / "ui" / "States.tsx"


def test_an_action_written_as_label_and_onpress_is_drawn_as_a_button():
    src = STATES.read_text(encoding="utf-8")
    assert "isActionObject(action)" in src
    assert "<Button variant=\"outline\" onPress={action.onPress}>{action.label}</Button>" in src
    assert "!React.isValidElement(a)" in src                       # a real element is still drawn as it always was


def test_the_type_allows_both_so_neither_is_flagged_by_the_compiler():
    src = STATES.read_text(encoding="utf-8")
    assert "export type EmptyAction = React.ReactNode | { label: string; onPress: () => void };" in src
    assert "action?: EmptyAction" in src


def test_the_taskmate_phone_app_copy_is_the_template():
    mine = Path(r"C:\tentoroProjects\TentoroForge\output\5cehmzej\native\src\ui\States.tsx")
    if mine.exists():
        assert mine.read_text(encoding="utf-8") == STATES.read_text(encoding="utf-8")
