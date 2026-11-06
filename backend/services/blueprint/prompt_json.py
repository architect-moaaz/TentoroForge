"""JSON as a model reads it: the characters themselves, never `\\uXXXX`.

`json.dumps` escapes every non-ASCII character by default, so an en dash in
the Blueprint reached the model as the six characters `\\u2013`. A model
repeating a value it was shown repeats what it saw: Stay's data agent,
asked during a build repair to re-author the Restaurant record type, wrote
its opening hours back as `"Dinner nightly 6:00pm\\\\u201310:30pm"` — a literal
backslash-u in the value — and the Restaurants page printed it (2026-11-04).
The examples had been right for twenty-three versions.

Use this wherever Blueprint content is put in front of a model. Files, hashes
and schemas keep `json.dumps`: an escape there is decoded by whatever reads it.
"""
from __future__ import annotations

import json
from typing import Any


def prompt_json(value: Any, **kwargs: Any) -> str:
    """`json.dumps` with every character as itself."""
    kwargs["ensure_ascii"] = False
    return json.dumps(value, **kwargs)
