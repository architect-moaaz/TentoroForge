"""Data Studio's lists draw each card from a glance — a report's kind of chart,
a board's tile layout, a feed's route — taken from the item's shape, never from
the data it shows (2026-12-09, the Studio redesign)."""
from __future__ import annotations

import json

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture


@pytest.mark.asyncio
async def test_list_cards_carry_a_glance_of_shapes_only(studio):
    o, b = studio.owner, studio.base
    by = {"from": {"record": "ab12.claims"}, "measures": [{"key": "m1", "aggregation": "count"}], "dimensions": [{"field": "status"}]}
    over_time = {**by, "dimensions": [{"field": "dateFiled", "bucket": "month"}]}
    one = {**by, "dimensions": []}
    for name, q in (("By status", by), ("Each month", over_time), ("How many", one)):
        assert (await o.post(f"{b}/items", json={"kind": "report", "name": name, "body": {"query": q}})).status_code == 201
    board = {"tiles": [{"id": "a", "kind": "report", "w": 1, "h": 1}, {"id": "b", "kind": "text", "text": "secret words", "w": 3, "h": 2}]}
    assert (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": board})).status_code == 201

    reports = {i["name"]: i["glance"] for i in (await o.get(f"{b}/items?kind=report")).json()}
    assert reports["By status"] == {"chart": "bar", "record": "ab12.claims"}
    assert reports["Each month"]["chart"] == "line" and reports["How many"]["chart"] == "number"
    boards = (await o.get(f"{b}/items?kind=board")).json()
    assert boards[0]["glance"] == {"tiles": [[1, 1, "report"], [3, 2, "text"]]}
    assert "secret words" not in json.dumps(boards)          # a note's words stay inside the board
