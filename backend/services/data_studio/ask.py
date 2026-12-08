"""Ask: a question in words → a report object, or one question back (spec §3.2, §11).

The model reads the catalogue (names, kinds, choices — never a row of data)
and writes the report object `query.check` accepts. It does not write SQL. When
the question could mean two things it asks one question with choices instead
of guessing. An object the catalogue refuses is sent back once with the
refusal, so a near miss ("revenue" for a field called "total paid") is
corrected rather than shown as a failure.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable

from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue, for_the_model

SYSTEM = """You turn a person's question about their organisation's data into a report object.

You are given the catalogue: every record type (its key, name, app and meaning) and its fields (name, kind, allowed values, what it points at). Use only names that appear there, exactly as written.

Reply with ONE JSON object and nothing else, in one of three shapes:

1. {"query": REPORT}
2. {"clarify": {"question": "...", "choices": ["...", "..."]}} — when the question could reasonably mean two or more different things and the answer would differ. Ask one short question with 2–4 choices, in the person's words.
3. {"cannot": "..."} — when nothing in the catalogue can answer it. Say, in one sentence, what is missing.

REPORT is:
{"from": {"record": "<record key>"},
 "measures": [{"key": "<short_name>", "aggregation": "count|sum|avg|min|max|distinct", "field": "<field name, omitted for count>"}],
 "dimensions": [{"field": "<field name>", "bucket": "day|week|month|quarter|year (dates only)"}],
 "where": [{"field": "<field name>", "op": "is|is_not|in|gt|gte|lt|lte|between|contains|empty|not_empty", "value": ...}],
 "period": {"field": "<date field>", "window": "today|yesterday|this_week|last_week|this_month|last_month|last_7_days|last_30_days|last_90_days|this_quarter|this_year|last_year|all"},
 "sort": {"by": "<measure key or dimension field>", "order": "asc|desc"},
 "limit": <number>,
 "show": "auto|number|bar|line|table"}

Rules:
- One record type per report. Group "by" a field that points at another record type to show that record's names.
- sum and avg only on money or number fields. Dates group with a bucket.
- For a choice field, a value in "where" must be one of its allowed values.
- "Most", "top", "highest" mean sort descending with a sensible limit; "over time" or "by month" means a date dimension with a bucket.
- Never use a field marked sensitive.
- Prefer the simplest report that answers the question.
"""

_JSON = re.compile(r"\{.*\}", re.S)


def _model() -> str | None:
    return os.environ.get("FORGE_STUDIO_MODEL") or None


def _parse(text: str) -> dict[str, Any]:
    m = _JSON.search(text or "")
    if not m:
        raise ValueError("no JSON in the reply")
    return json.loads(m.group(0))


def ask(cat: Catalogue, question: str, *, complete: Callable[..., str] | None = None,
        history: list[dict[str, str]] | None = None) -> dict[str, Any]:
    """`{"query": checked object}` | `{"clarify": {...}}` | `{"cannot": "..."}`.

    `history` carries an earlier clarifying question and its answer, as
    `[{"question": ..., "answer": ...}]`, so the person's choice is heard."""
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    question = (question or "").strip()[:600]
    if not question:
        return {"cannot": "Ask a question about your data."}
    if not cat.records():
        return {"cannot": "There is no data yet — build an app, then refresh Data Studio."}
    said = "\n".join(f"Earlier I asked: {h.get('question')}\nThey answered: {h.get('answer')}" for h in history or [])
    user = f"# The catalogue\n{for_the_model(cat)}\n\n# The question\n{question}" + (f"\n\n{said}" if said else "")
    messages = [{"role": "user", "content": user}]
    last_problem = ""
    for attempt in range(2):
        text = complete(system=SYSTEM, messages=messages, model=_model(), max_tokens=1200)
        try:
            reply = _parse(text)
        except (ValueError, json.JSONDecodeError):
            last_problem = "That was not one JSON object."
        else:
            if isinstance(reply.get("clarify"), dict):
                c = reply["clarify"]
                choices = [str(x)[:120] for x in (c.get("choices") or []) if str(x).strip()][:4]
                if c.get("question") and len(choices) >= 2:
                    return {"clarify": {"question": str(c["question"])[:300], "choices": choices}}
                last_problem = "A clarifying question needs a question and at least two choices."
            elif reply.get("cannot"):
                return {"cannot": str(reply["cannot"])[:300]}
            elif isinstance(reply.get("query"), dict):
                try:
                    return {"query": Q.check(cat, reply["query"]).q}
                except Q.QueryProblem as exc:
                    last_problem = str(exc)
            else:
                last_problem = "The reply had none of query, clarify or cannot."
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": f"That cannot run: {last_problem} Reply again with one JSON object."}]
    return {"cannot": f"I could not turn that into a report: {last_problem}"}
