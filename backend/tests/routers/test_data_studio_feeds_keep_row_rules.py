"""A feed reads what a report would show its reader (missing-features list, 2026-12-23): trying a feed shows only
the rows the person may see, of the source and of every dataset a lookup or an append reads; a run reads as the
feed's owner the same way, so a dataset it fills holds nothing they could not see; and a feed whose owner sees only
some rows never removes rows "missing" from what they see."""
from __future__ import annotations

import pytest

from services.data_studio import feeds as F
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture
from tests.test_data_studio_answers_from_the_apps_data import CARRIERS, CLAIMS

TO_DATASET = {"kind": "dataset", "name": "Claims copy"}


@pytest.mark.asyncio
async def test_trying_a_feed_shows_only_the_rows_the_person_may_see(studio):
    o, m, b = studio.owner, studio.member, studio.base
    body = {"from": {"record": "ab12.claims"}, "steps": [], "to": TO_DATASET}
    mine = (await m.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    assert mine["rows_in"] == 2 and {r["id"] for r in mine["source_sample"]} <= {"k1", "k2"}
    everyone = (await o.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    assert everyone["rows_in"] == len(CLAIMS)


@pytest.mark.asyncio
async def test_a_step_that_reads_another_dataset_reads_only_its_allowed_rows(studio):
    o, m, b = studio.owner, studio.member, studio.base
    body = {"from": {"record": "ab12.carriers"}, "steps": [{"kind": "append", "dataset": "ab12.claims"}], "to": TO_DATASET}
    mine = (await m.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    assert mine["rows_out"] == len(CARRIERS) + 2, mine
    everyone = (await o.post(f"{b}/feeds/preview", json={"body": body, "suggest": False})).json()
    assert everyone["rows_out"] == len(CARRIERS) + len(CLAIMS)


@pytest.mark.asyncio
async def test_a_run_reads_as_its_owner_and_never_removes_what_they_cannot_see(studio):
    o, m, b = studio.owner, studio.member, studio.base
    await o.put(f"{b}/settings", json={"creators": "everyone", "writers": "everyone"})
    made = await m.post(f"{b}/feeds", json={"name": "Mine", "body": {"from": {"record": "ab12.claims"}, "steps": [], "to": TO_DATASET}})
    assert made.status_code == 201, made.text
    fid = made.json()["id"]
    tried = (await m.post(f"{b}/feeds/{fid}/run", json={"dry_run": True})).json()
    assert "2 rows" in tried["message"], tried
    remove = {"from": {"record": "ab12.claims"}, "steps": [],
              "to": {"kind": "app", "record": "ab12.carriers", "side": "test", "remove_missing": True, "match_on": "name"},
              "mapping": {"name": "claimNumber"}}
    made2 = await m.post(f"{b}/feeds", json={"name": "Removes", "body": remove})
    assert made2.status_code == 201, made2.text
    got = (await m.post(f"{b}/feeds/{made2.json()['id']}/run", json={"dry_run": True})).json()
    assert got["status"] == "failed" and "only some rows" in got["message"]


def test_a_person_never_sees_the_current_values_of_a_record_they_may_not_read():
    from types import SimpleNamespace
    dest = SimpleNamespace(field=lambda name: None)
    p = {"rows": [{"action": "update", "id": "x1", "before": {"n": 1}, "data": {"n": 2}},
                  {"action": "update", "id": "x2", "before": {"n": "secret"}, "data": {"n": 3}},
                  {"action": "create", "data": {"n": 4}}]}
    shown = F.sample_changes(dest, p, may_read=frozenset({"x1"}))["changes"]
    assert [c["action"] for c in shown] == ["update", "create"]
    assert all(f.get("before") != "secret" for c in shown for f in c["fields"])


def test_a_table_without_ids_is_not_read_by_someone_with_row_rules():
    import pyarrow as pa
    t = pa.table({"name": ["a", "b"]})
    assert F.only_allowed(t, None) is t
    with pytest.raises(F.FeedProblem, match="no id column"):
        F.only_allowed(t, frozenset({"1"}))
    assert F.only_allowed(pa.table({"id": [1, 2, 3]}), frozenset({"2"}))["id"].to_pylist() == [2]
