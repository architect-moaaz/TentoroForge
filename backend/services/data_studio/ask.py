"""Ask: a question in words → a report object, or one question back (spec §3.2, §11).

The model reads the catalogue (names, kinds, choices — never a row of data)
and writes the report object `query.check` accepts. It does not write SQL. When
the question could mean two things it asks one question with choices instead
of guessing. An object the catalogue refuses is sent back once with the
refusal, so a near miss ("revenue" for a field called "total paid") is
corrected rather than shown as a failure.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from typing import Any, Callable

from services.data_studio import query as Q
from services.data_studio.catalogue import Catalogue, for_the_model

SYSTEM = """You turn a person's question about their organisation's data into a report object.

You are given the catalogue: every record type (its key, name, app and meaning) and its fields (name, kind, allowed values, what it points at). Use only names that appear there, exactly as written.

Reply with ONE JSON object and nothing else, in one of three shapes:

1. {"query": REPORT}   — when an earlier question of yours was just answered and their choice defined a word they used ("big", "active", "late"), add "term": {"name": "<their word, as a short name>", "definition": "<one plain sentence>", "uses": "where" or "measure"} so they can keep that meaning for next time; never add it otherwise.
2. {"clarify": {"question": "...", "choices": ["...", "..."]}} — when the question could reasonably mean two or more different things and the answer would differ. Ask one short question with 2–4 choices, in the person's words.
3. {"cannot": "..."} — when nothing in the catalogue can answer it. Say, in one sentence, what is missing.

REPORT is:
{"from": {"record": "<record key>"},
 "measures": [{"key": "<short_name>", "aggregation": "count|sum|avg|median|min|max|distinct", "field": "<field name or calc key, omitted for count>", "as": "share|running_total|moving_average|rank|change|pct_change (optional: share is % of the total; the rest run along the first grouping, in the order shown)", "over": <steps for a moving average, 2-12, optional>}],
 "dimensions": [{"field": "<field name>", "bucket": "day|week|month|quarter|year (dates only)"}]   (at most two; three for a matrix, sankey, sunburst, tree or breakdown),
 "across": {"field": "<field name>", "bucket": "..."}   (optional, a matrix only: the grouping that makes its columns),
 "where": [{"field": "<field name>", "op": "is|is_not|in|gt|gte|lt|lte|between|contains|empty|not_empty", "value": ...}, {"term": "<an agreed term's exact name>"}],
 "period": {"field": "<date field>", "window": "today|yesterday|this_week|last_week|this_month|last_month|last_7_days|last_30_days|last_90_days|this_quarter|last_quarter|this_year|last_year|month_to_date|quarter_to_date|year_to_date|last_12_months|all"},
 "compare": "previous_period|last_year" or {"target": <number>} or {"as_at": "YYYY-MM-DD"}   (optional),
 "as_at": "YYYY-MM-DD"   (optional: the records as they were at the end of that past day),
 "sort": {"by": "<measure key or dimension field>", "order": "asc|desc"},
 "drill_path": [{"field": "<field name>", "bucket": "..."}]   (optional, up to four: where a click on the report goes down to, level by level, widest first),
 "limit": <number>,
 "show": "auto|number|kpi|gauge|ring|bullet|cards|bar|line|area|donut|table|stacked|combo|scatter|funnel|treemap|waterfall|heatmap|map|regions|matrix|histogram|boxplot|sankey|sunburst|tree|breakdown|graph|calendar|gantt|wordcloud",
 "rules": [{"measure": "<measure key>", "op": "gt|gte|lt|lte", "value": <number>, "tone": "good|warn|bad"}]   (optional)}

Rules:
- One record type per report. Group "by" a field that points at another record type to show that record's names.
- sum and avg only on money or number fields. Dates group with a bucket.
- For a choice field, a value in "where" must be one of its allowed values.
- "Most", "top", "highest" mean sort descending with a sensible limit; "over time" or "by month" means a date dimension with a bucket.
- When the question uses an agreed term (listed under "Terms"), write {"term": "<its name>"} in "where" instead of copying its conditions; for a term that is a measure, write {"key": "<k>", "term": "<its name>"} as a measure. A term works only on the record type it names.
- Never use a field marked sensitive.
- "compared with last month", "vs last year", "how are we doing against the previous period" mean "compare": "previous_period" or "last_year", and the report must have a "period". A "target" is for one value and at most one dimension. Never invent a target the person did not give.
- "as at 30 November", "how many were open on 1 December", "what did it look like at the end of last month" mean "as_at" with that past day: the records as they were then, not the ones dated then. "compared with how it was on 30 November", "since 1 December" (for how many there are, not how many were made) mean "compare": {"as_at": that day}. Work the day out from today's date; never a day that has not passed.
- Leave "show" as "auto" unless the person names a way of drawing it. What each one needs: number and kpi, no dimensions (kpi is a number against its target); bar, donut (2 to 6 rows), funnel, treemap and waterfall, one dimension and one measure; line and area, a date dimension (a second dimension makes a line or band each); stacked and heatmap, two dimensions and one measure; combo, one dimension and two measures; scatter, two or more measures; map, a latitude and a longitude field (drawn as dots), or exactly one dimension that is a place field such as a country, with one measure (drawn as bubbles per country); matrix, one to three dimensions as nested rows, optionally one "across" for its columns, any number of plain measures, with subtotals and a grand total; gauge (a dial), no dimensions and one measure; ring (a progress ring), one measure against a target or a percent; bullet, a measure against its "target", with at most one dimension; cards, no dimensions and two or more measures; histogram, no dimensions and one sum/avg of a number field (it counts how many records fall in each band of that field); boxplot, at most one dimension and one sum/avg of a number field (it shows how that field is spread in each group); regions, one place dimension such as a country, with one measure (each country filled in); sankey, sunburst, tree and breakdown, one to three dimensions and one measure (flows, rings within rings, a tree, a tree to click through); graph, two dimensions whose values link up, like from and to, and one measure (a network); calendar, a date dimension by day and one measure; gantt, a start and an end date (two "min"/"max" measures of dates by one dimension, or two date "columns" in a list); wordcloud, one text or choice dimension and one measure. A way that doesn't fit is drawn as the nearest that does, and said.
- "So far this year", "year to date" and the like are the window year_to_date (quarter_to_date, month_to_date); "the last twelve months" is last_12_months. "Running total", "moving average", "rank" and "change on the month before" are a measure's "as", with a date or other dimension to run along.
- "analyse": {"trend": true, "forecast": <periods ahead, up to 12>} (optional) draws a trend line and a forecast on a report over time; only when the person asks for a trend, a forecast or a prediction.
- "drill_path" is for when the person says how a click should go deeper ("click a group to see …, then …"), or when the record has groupings that sit one inside another and the report is grouped by the widest of them; list them from the widest to the narrowest, the report's own grouping first. Leave it out otherwise: a click on a date already goes to its finer steps, and the person can pick any grouping on the screen.
- "rules" colour a value, only when the person asks ("show anything under 1000 in red" means {"op": "lt", "value": 1000, "tone": "bad"}).
- Prefer the simplest report that answers the question.
- A report on screen may carry "calcs" (calculations: {"key", "label", "expression"}) and "columns" (a list of records instead of totals). Keep them exactly as they are unless asked to change them; a calc's key can be used wherever a field name can.
"""

_JSON = re.compile(r"\{.*\}", re.S)


def _model() -> str | None:
    return os.environ.get("FORGE_STUDIO_MODEL") or None


def _parse(text: str) -> dict[str, Any]:
    m = _JSON.search(text or "")
    if not m:
        raise ValueError("no JSON in the reply")
    return json.loads(m.group(0))


def terms_text(terms: list[dict[str, Any]] | None) -> str:
    """The organisation's agreed terms, as the model reads them (spec §5)."""
    lines = []
    for t in terms or []:
        body = t.get("body") or {}
        bits = [f"record {body.get('record')}"] if body.get("record") else []
        if body.get("where"):
            bits.append("conditions " + json.dumps(body["where"]))
        if body.get("measure"):
            bits.append("measure " + json.dumps(body["measure"]))
        lines.append(f"- {t.get('name')}: {body.get('definition') or ''}" + (f" ({'; '.join(bits)})" if bits else ""))
    return "\n".join(lines)


def ask(cat: Catalogue, question: str, *, complete: Callable[..., str] | None = None,
        history: list[dict[str, str]] | None = None, current: dict[str, Any] | None = None,
        terms: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """`{"query": checked object}` | `{"clarify": {...}}` | `{"cannot": "..."}`.

    `history` carries an earlier clarifying question and its answer, as
    `[{"question": ..., "answer": ...}]`, so the person's choice is heard.
    `current` is a report already on screen: the words then say how to change
    it ("make it weekly", "only ocean carriers"), and the reply is the whole
    changed object. `terms` are the organisation's agreed definitions; when the
    question uses one, its conditions are the ones to use."""
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    question = (question or "").strip()[:600]
    if not question:
        return {"cannot": "Ask a question about your data."}
    if not cat.records():
        return {"cannot": "There is no data yet — build an app, then refresh Data Studio."}
    said = "\n".join(f"Earlier I asked: {h.get('question')}\nThey answered: {h.get('answer')}" for h in history or [])
    agreed = terms_text(terms)
    user = (f"# Today\n{dt.date.today().isoformat()}\n\n"
            f"# The catalogue\n{for_the_model(cat)}\n\n"
            + (f"# Terms this organisation agreed (use these definitions when the words appear)\n{agreed}\n\n" if agreed else "")
            + (f"# The report on screen now — change it as asked and reply with the whole changed report\n"
               f"{json.dumps(current)}\n\n# What to change\n{question}" if current else f"# The question\n{question}")
            + (f"\n\n{said}" if said else ""))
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
                    from services.data_studio import terms as T
                    # an answer that copied an agreed term's conditions out is stored as the term, so it follows it
                    checked = Q.check(cat, T.follow_terms(cat, Q.check(cat, reply["query"]).q))
                except Q.QueryProblem as exc:
                    last_problem = str(exc)
                else:
                    out: dict[str, Any] = {"query": checked.q}
                    kept = proposal(cat, checked.q, reply.get("term"), terms) if history else None
                    if kept:
                        out["term"] = kept
                    return out
            else:
                last_problem = "The reply had none of query, clarify or cannot."
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": f"That cannot run: {last_problem} Reply again with one JSON object."}]
    return {"cannot": f"I could not turn that into a report: {last_problem}"}


def proposal(cat: Catalogue, query: dict[str, Any], said: Any, terms: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """A term the person may keep after a clarifying question: its name and sentence are the model's, but what it
    does is taken from the report that ran, by code. Nothing here is ever saved; a proposal that would not be a valid
    term, or whose name is taken, is simply not offered."""
    from fastapi import HTTPException

    from services.data_studio import items as I

    if not isinstance(said, dict):
        return None
    name = re.sub(r"\s+", " ", str(said.get("name") or "")).strip()[:80]
    sentence = str(said.get("definition") or "").strip()[:300]
    if not name or not sentence or any(str(t.get("name") or "").strip().lower() == name.lower() for t in terms or []):
        return None
    record = (query.get("from") or {}).get("record")
    where = [w for w in query.get("where") or [] if isinstance(w, dict) and w.get("field")]
    measure = None
    if said.get("uses") == "measure":
        m = next((m for m in query.get("measures") or [] if m.get("aggregation") != "count" or m.get("field")), None)
        if not m:
            return None
        measure = {"aggregation": m["aggregation"], "field": m.get("field")}
        where = []
    elif not where:
        return None
    body = {"definition": sentence, "record": record, "where": where, "measure": measure}
    try:
        body = I.clean("term", body, cat)
    except HTTPException:
        return None
    return {"name": name, **body}


DRAFT_SYSTEM = """You draft a board — a page of reports — for one kind of person in an organisation.

You are given the catalogue (record types and fields, names exact) and who the board is for. Pick 4 to 8 reports that person would look at every week, using only names in the catalogue. Reply with ONE JSON object and nothing else:

{"name": "<board name>", "description": "<one sentence>",
 "tiles": [{"title": "<what the tile shows, in plain words>", "w": 1-4, "query": REPORT}, ...]}

REPORT has the shape described below. Start with one or two single numbers (no dimensions, w 1), then trends over time (a date dimension with a bucket, w 2), then breakdowns (w 2), and at most one table (w 4).

REPORT: {"from": {"record": "<record key>"}, "measures": [{"key": "<k>", "aggregation": "count|sum|avg|min|max|distinct", "field": "<field>"}], "dimensions": [{"field": "<field>", "bucket": "day|week|month|quarter|year"}], "where": [{"field": "<field>", "op": "is|in|gt|lt|empty|not_empty", "value": ...}], "period": {"field": "<date field>", "window": "last_30_days|this_month|this_year|..."}, "limit": <n>, "drill_path": [{"field": "<field>", "bucket": "..."}] (optional)}
sum and avg only on money or number fields; never a field marked sensitive. Give a breakdown a "drill_path" only when its record has groupings that sit one inside another, widest first, starting with the tile's own grouping."""


def draft_board(cat: Catalogue, for_whom: str, *, complete: Callable[..., str] | None = None,
                terms: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """A board body for a role or a person's description, every tile checked.
    Tiles the catalogue refuses are left out rather than shown broken."""
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    agreed = terms_text(terms)
    user = (f"# The catalogue\n{for_the_model(cat)}\n\n" + (f"# Terms\n{agreed}\n\n" if agreed else "")
            + f"# The board is for\n{(for_whom or '').strip()[:300]}")
    text = complete(system=DRAFT_SYSTEM, messages=[{"role": "user", "content": user}], model=_model(), max_tokens=4000)
    try:
        reply = _parse(text)
    except (ValueError, json.JSONDecodeError):
        return {"cannot": "I could not draft a board just now — try again."}
    tiles, dropped = [], 0
    for i, t in enumerate(reply.get("tiles") or []):
        try:
            from services.data_studio import terms as T
            q = Q.check(cat, T.follow_terms(cat, Q.check(cat, (t or {}).get("query") or {}).q)).q
        except Q.QueryProblem:
            dropped += 1
            continue
        tiles.append({"id": f"t{i + 1}", "kind": "report", "title": str(t.get("title") or "")[:160],
                      "query": q, "w": max(1, min(int(t.get("w") or 2), 4)), "h": 1})
    if not tiles:
        return {"cannot": "None of the drafted reports fitted your data — try describing the person differently."}
    return {"name": str(reply.get("name") or f"Board for {for_whom}")[:200],
            "body": {"tiles": tiles, "filters": [], "period": None, "rows": "own",
                     "description": str(reply.get("description") or "")[:500]},
            "dropped": dropped}


# ── a calculation in words ─────────────────────────────────────────────────

FORMULA_SYSTEM = """You write one calculation for a report, in Data Studio's formula language, from what a person asks for.

The language: field names in square brackets exactly as listed, like [Payout]; text in double quotes; numbers as digits; + - * / for numbers; & to join text; = <> < > <= >= to compare. Only these functions exist:
{functions}

Reply with ONE JSON object and nothing else:
{{"label": "<a short name for the new column, in the person's words>", "expression": "<the formula>"}}
or, when the fields listed cannot give what they ask for:
{{"cannot": "<one sentence saying what is missing>"}}
"""


def formula_from_words(cat: Catalogue, record_key: str, words: str, *, calcs: list[dict[str, Any]] | None = None,
                       complete: Callable[..., str] | None = None) -> dict[str, Any]:
    """`{"label", "expression"}` that `query.check_calcs` accepts, or `{"cannot": ...}`.
    The model sees field names and kinds, never a row; what it writes is read by
    `formula` like anything a person types, and sent back once when it does not read."""
    from services.data_studio import formula as FX

    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    record = cat.record(record_key)
    if record is None:
        return {"cannot": "Pick what the report looks at first."}
    words = (words or "").strip()[:400]
    if not words:
        return {"cannot": "Say what the new column should work out."}
    fns = "\n".join(f"- {f['usage']}: {f['about']} e.g. {f['example']}" for f in FX.catalogue()["functions"])
    fields = "\n".join(f"- [{f.label}] ({f.kind}{'; choices: ' + ', '.join(f.choices[:12]) if f.choices else ''})"
                       for f in record.fields if not f.sensitive and f.kind not in ("id", "file"))
    earlier = "\n".join(f"- [{c['label']}] ({c['kind']}) = {c['expression']}" for c in calcs or [])
    user = (f"# Fields of {record.label}\n{fields}\n"
            + (f"\n# Calculations already in the report (usable by name)\n{earlier}\n" if earlier else "")
            + f"\n# What they want\n{words}")
    messages = [{"role": "user", "content": user}]
    problem = ""
    for _ in range(2):
        text = complete(system=FORMULA_SYSTEM.format(functions=fns), messages=messages, model=_model(), max_tokens=400)
        try:
            reply = _parse(text)
        except (ValueError, json.JSONDecodeError):
            problem = "That was not one JSON object."
        else:
            if reply.get("cannot"):
                return {"cannot": str(reply["cannot"])[:300]}
            label, expression = str(reply.get("label") or "").strip()[:60], str(reply.get("expression") or "").strip()
            try:
                done = Q.check_calcs(record, [*(calcs or []), {"label": label or "New column", "expression": expression}])
                return {"label": done[-1]["label"], "expression": done[-1]["expression"], "kind": done[-1]["kind"]}
            except Q.QueryProblem as exc:
                problem = str(exc)
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": f"That does not read: {problem} Reply again with one JSON object."}]
    return {"cannot": f"I could not write that as a calculation: {problem}"}
