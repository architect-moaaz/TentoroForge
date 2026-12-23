"""Terms, end to end through the routes (2026-12-16): written by an admin, used by a saved report and by every
member's question, followed when changed, refused in words when gone."""
from __future__ import annotations

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

TERM = {"definition": "A claim still being worked", "record": "ab12.claims",
        "where": [{"field": "status", "op": "is", "value": "Open"}]}
REPORT = {"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                    "where": [{"term": "Open claim"}]}}


@pytest.mark.asyncio
async def test_a_term_is_written_used_changed_and_gone(studio):
    o, b = studio.owner, studio.base
    made = await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": TERM})
    assert made.status_code == 201, made.text
    tid = made.json()["id"]

    saved = await o.post(f"{b}/items", json={"kind": "report", "name": "Open claims", "body": REPORT})
    assert saved.status_code == 201, saved.text
    assert saved.json()["body"]["query"]["where"] == [{"term": "Open claim"}]       # the name is kept, not copied

    first = (await o.post(f"{b}/query", json={"query": REPORT["query"]})).json()
    assert first["rows"] == [[1]] and "Open claim" in first["how"]

    # a change waits beside the agreed meaning (2026-12-22): the number moves only when a data owner accepts it
    await o.put(f"{b}/items/{tid}", json={"body": {**TERM, "where": [{"field": "status", "op": "is", "value": "Settled"}]}})
    assert (await o.post(f"{b}/query", json={"query": REPORT["query"]})).json()["rows"] == [[1]]
    assert (await o.post(f"{b}/terms/{tid}/accept")).status_code == 200
    assert (await o.post(f"{b}/query", json={"query": REPORT["query"]})).json()["rows"] == [[3]]

    assert (await o.delete(f"{b}/items/{tid}")).status_code == 204
    gone = await o.post(f"{b}/query", json={"query": REPORT["query"]})
    assert gone.status_code == 422 and "no agreed term" in gone.json()["detail"]
    # the saved report is not damaged by that: it reads again when the term comes back
    assert (await o.get(f"{b}/items/{saved.json()['id']}")).status_code == 200


@pytest.mark.asyncio
async def test_a_term_is_checked_when_it_is_saved(studio):
    o, b = studio.owner, studio.base
    wrong_field = await o.post(f"{b}/items", json={"kind": "term", "name": "x", "body": {**TERM, "where": [{"field": "nope", "op": "is", "value": 1}]}})
    assert wrong_field.status_code == 422 and "no field" in wrong_field.json()["detail"]
    nested = await o.post(f"{b}/items", json={"kind": "term", "name": "y", "body": {**TERM, "where": [{"term": "Open claim"}]}})
    assert nested.status_code == 422 and "another term" in nested.json()["detail"]
    nowhere = await o.post(f"{b}/items", json={"kind": "term", "name": "z", "body": {"definition": "d", "where": [{"field": "status", "op": "is", "value": "Open"}]}})
    assert nowhere.status_code == 422 and "which kind of record" in nowhere.json()["detail"]
    ok = await o.post(f"{b}/items", json={"kind": "term", "name": "Plain words", "body": {"definition": "Just a definition"}})
    assert ok.status_code == 201                      # a definition with no conditions is allowed: the AI reads it
    empty = await o.post(f"{b}/items", json={"kind": "term", "name": "Nothing", "body": {"definition": "  "}})
    assert empty.status_code == 422 and "what the term means" in empty.json()["detail"]
    # words only is a glossary entry: a report that tries to apply it is told so, never quietly unfiltered
    used = await o.post(f"{b}/query", json={"query": {**REPORT["query"], "where": [{"term": "Plain words"}]}})
    assert used.status_code == 422 and "words for people and the AI" in used.json()["detail"]


@pytest.mark.asyncio
async def test_only_admins_write_terms_but_everyone_questions_use_them(studio):
    o, m, b = studio.owner, studio.member, studio.base
    # creating in Studio is for admins here (the default), so a member can't even propose one
    assert (await m.post(f"{b}/items", json={"kind": "term", "name": "Mine", "body": TERM})).status_code == 403
    await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": TERM})
    await o.put(f"{b}/items/" + (await o.post(f"{b}/items", json={"kind": "report", "name": "r", "body": REPORT})).json()["id"] + "/shares",
                json={"shares": [{"principal_kind": "member_role", "principal_id": "member", "level": "viewer"}]})
    mine = await m.post(f"{b}/query", json={"query": REPORT["query"]})
    assert mine.status_code == 200, mine.text
    assert mine.json()["rows"] == [[0]]          # the member's own slice (k1, k2 are Settled): the term works within it


@pytest.mark.asyncio
async def test_two_terms_cannot_share_a_name_and_a_deleted_name_is_free_again(studio):
    """Found by using the screen twice: the second "Big settled claim" was accepted, so a report would have quietly
    used whichever the lookup met last. One meaning per name, whatever the capitals or spaces."""
    o, b = studio.owner, studio.base
    first = await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": TERM})
    assert first.status_code == 201
    for again in ("Open claim", "  open CLAIM ", "OPEN claim"):
        r = await o.post(f"{b}/items", json={"kind": "term", "name": again, "body": TERM})
        assert r.status_code == 409 and "already a term called" in r.json()["detail"], again

    other = await o.post(f"{b}/items", json={"kind": "term", "name": "Settled claim", "body": TERM})
    assert other.status_code == 201
    # renaming onto an existing name is refused; renaming to its own name (different capitals) is fine
    clash = await o.put(f"{b}/items/{other.json()['id']}", json={"name": "open claim"})
    assert clash.status_code == 409
    own = await o.put(f"{b}/items/{first.json()['id']}", json={"name": "OPEN CLAIM"})
    assert own.status_code == 200 and own.json()["body"]["proposal"]["name"] == "OPEN CLAIM"
    agreed = await o.post(f"{b}/terms/{first.json()['id']}/accept")
    assert agreed.status_code == 200 and agreed.json()["name"] == "OPEN CLAIM"

    # a report or board with the same name as a term is none of the term's business
    assert (await o.post(f"{b}/items", json={"kind": "report", "name": "Open claim", "body": REPORT})).status_code == 201
    # a deleted term gives its name back
    assert (await o.delete(f"{b}/items/{first.json()['id']}")).status_code == 204
    assert (await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": TERM})).status_code == 201


@pytest.mark.asyncio
async def test_a_term_shared_for_editing_is_still_changed_only_by_admins(studio):
    """2026-12-19 review: only admins could create a term, but anyone it was shared with as an editor could change
    or restore it — and a term reaches row rules, so that member would decide what other people see."""
    o, m, b = studio.owner, studio.member, studio.base
    tid = (await o.post(f"{b}/items", json={"kind": "term", "name": "Open claim", "body": TERM})).json()["id"]
    shared = await o.put(f"{b}/items/{tid}/shares", json={"shares": [{"principal_kind": "member_role", "principal_id": "member", "level": "editor"}]})
    assert shared.status_code in (200, 204), shared.text
    wider = {**TERM, "where": [{"field": "status", "op": "is", "value": "Settled"}]}
    changed = await m.put(f"{b}/items/{tid}", json={"body": wider})
    assert changed.status_code == 403 and "admins" in changed.json()["detail"]
    assert (await m.post(f"{b}/items/{tid}/restore", json={"version": 1})).status_code == 403
    assert (await m.post(f"{b}/terms/{tid}/accept")).status_code == 403
    assert (await o.put(f"{b}/items/{tid}", json={"body": wider})).status_code == 200      # the owner still can (as a proposal)
