"""A model is shown the characters, never their `\\uXXXX` escapes.

Stay's Restaurants page printed "Dinner nightly 6:00pm\\u201310:30pm"
(2026-11-04). The hours had been right — a real en dash — for twenty-three
versions of the Blueprint. Then a build repair asked the data agent to
re-author the Restaurant record type, and its prompt showed the record as
`json.dumps` writes it by default: every non-ASCII character as six ASCII
ones. The agent repeated what it was shown, the value came back holding a
literal backslash-u, and `seed.json` stored it. The page code and the kit were
innocent; `escaped_in_jsx_text` found nothing.
"""
from __future__ import annotations

import json

from services.blueprint import executors
from services.blueprint.component_kit import kit_prompts
from services.blueprint.prompt_json import prompt_json
from services.blueprint.ui_engineer import user_prompt

HOURS = "Dinner nightly 6:00pm–10:30pm"
NAME = "Café Ünter den Linden"


def _doc():
    return {
        "application": {"name": "Stay", "description": "Guests book tables — and talk to the desk."},
        "designSystem": {"colors": {}, "visualPersonality": "warm — like a well-kept house"},
        "composition": {},
        "data": {"entities": [{"id": "ENTITY-004", "name": "Restaurant", "table": "restaurants", "fields": [
            {"name": "id", "type": "uuid", "primaryKey": True},
            {"name": "name", "type": "string", "examples": [NAME]},
            {"name": "hours", "type": "string", "examples": [HOURS]}]}]},
        "pages": [{"id": "PAGE-002", "name": "Restaurants", "route": "/restaurants", "pattern": "list",
                   "purpose": "Every venue — open now or later", "data": {"primaryEntity": "ENTITY-004"}}],
    }


def _clean(text: str) -> None:
    assert "\\u20" not in text and "\\u00" not in text, "a model was shown an escape it may copy back"


def test_prompt_json_keeps_every_character():
    assert prompt_json({"hours": HOURS}) == '{"hours": "Dinner nightly 6:00pm–10:30pm"}'
    assert json.loads(prompt_json({"name": NAME})) == {"name": NAME}


def test_the_data_agent_repairing_a_record_type_sees_the_dash():
    """The prompt that wrote the defect: one record type in full, for repair."""
    _, user = executors._entity_fields_prompt(_doc(), "system", "ENTITY-004", "the rows need a hotel")
    assert HOURS in user and NAME in user
    _clean(user)


def test_the_page_writer_sees_the_brief_as_written():
    doc = _doc()
    text = user_prompt(doc, doc["pages"][0])
    assert "Every venue — open now or later" in text
    _clean(text)


def test_the_kit_engineer_sees_the_design_as_written():
    _, user = kit_prompts(_doc())
    assert "warm — like a well-kept house" in user
    _clean(user)
