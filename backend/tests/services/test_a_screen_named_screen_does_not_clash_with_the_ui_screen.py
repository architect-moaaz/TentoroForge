"""A phone screen draws the UI kit's <Screen> and is itself `export default function Screen()`: two declarations of one name,
which the bundler refuses, and the whole phone app drew a blank page."""
from services.blueprint.native_projection import unclash_screen_name

CLASH = 'import { Screen, Text } from "@/ui";\n\nexport default function Screen() {\n  return <Screen title="x"><Text>y</Text></Screen>;\n}\n'


def test_the_default_function_is_renamed_when_it_clashes():
    out = unclash_screen_name(CLASH)
    assert "export default function ScreenPage(" in out
    assert "<Screen title" in out and 'import { Screen, Text }' in out


def test_a_screen_that_does_not_import_screen_is_left_alone():
    code = 'import { Text } from "@/ui";\nexport default function Screen() { return <Text>y</Text>; }\n'
    assert unclash_screen_name(code) == code


def test_a_second_run_changes_nothing():
    once = unclash_screen_name(CLASH)
    assert unclash_screen_name(once) == once
