"""Data Studio phase 4 (2026-12-09): outside sources become datasets.

An uploaded file's tables are copied and join the map; rows with problems are
set aside, not dropped; the same file is not taken twice; a column that was not
there before waits to be added; a dataset is seen by the people its source is
shared with, narrowed by row rules; secrets are sealed and never sent back.
"""
from __future__ import annotations

import uuid

import pytest

from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture

CSV = b"region,amount,closed\nRiyadh,100,yes\nJeddah,250,no\nRiyadh,75,yes\nbroken line\n"


async def _upload_source(c, b, content=CSV, name="sales.csv"):
    s = await c.post(f"{b}/sources", json={"name": "Partner sales", "kind": "file"})
    assert s.status_code == 201, s.text
    sid = s.json()["id"]
    up = await c.post(f"{b}/sources/{sid}/upload", files={"file": (name, content, "text/csv")})
    assert up.status_code == 200, up.text
    return sid, up.json()


@pytest.mark.asyncio
async def test_an_uploaded_file_becomes_a_dataset_on_the_map(studio):
    o, b = studio.owner, studio.base
    sid, up = await _upload_source(o, b)
    assert up["run"]["set_aside"] == 1 and up["tables"][0]["rows"] == 3          # "broken line" set aside
    pile = (await o.get(f"{b}/runs/{up['run']['id']}/set-aside")).json()
    assert pile[0]["row"] == {"region": "broken line"} and "1 values" in pile[0]["reason"]
    m = (await o.get(b)).json()
    src = next(a for a in m["apps"] if a["kind"] == "source")
    rec = src["records"][0]
    assert src["name"] == "Partner sales" and rec["name"] == "Sales" and rec["rows"] == 3
    q = {"from": {"record": rec["key"]}, "measures": [{"key": "t", "aggregation": "sum", "field": "amount"}],
         "dimensions": [{"field": "region"}]}
    got = (await o.post(f"{b}/query", json={"query": q})).json()
    assert dict(got["rows"]) == {"Riyadh": 175.0, "Jeddah": 250.0}
    again = (await o.post(f"{b}/sources/{sid}/upload", files={"file": ("sales.csv", CSV, "text/csv")})).json()
    assert "uploaded before" in again["note"]


@pytest.mark.asyncio
async def test_a_dataset_is_seen_by_whom_its_source_is_shared_with_narrowed_by_row_rules(studio):
    o, m, b = studio.owner, studio.member, studio.base
    sid, _ = await _upload_source(o, b)
    key = next(a for a in (await o.get(b)).json()["apps"] if a["kind"] == "source")["records"][0]["key"]
    q = {"from": {"record": key}, "measures": [{"key": "n", "aggregation": "count"}]}
    assert (await m.post(f"{b}/query", json={"query": q})).json()["rows"] == [[0]]           # not shared: nothing
    await o.put(f"{b}/items/{sid}/shares", json={"shares": [{"principal_kind": "user", "principal_id": studio.mid, "level": "viewer"}]})
    assert (await m.post(f"{b}/query", json={"query": q})).json()["rows"] == [[3]]
    await o.put(f"{b}/sources/{sid}/tables/sales/rules", json={"rules": [
        {"principal_kind": "user", "principal_id": studio.mid, "where": [{"field": "region", "op": "is", "value": "Riyadh"}]}]})
    assert (await m.post(f"{b}/query", json={"query": q})).json()["rows"] == [[2]]           # the rule's rows only
    assert (await o.post(f"{b}/query", json={"query": q})).json()["rows"] == [[3]]           # owners see all


@pytest.mark.asyncio
async def test_a_new_column_waits_to_be_added(studio, tmp_path):
    from services.data_studio import datasets, sources

    o, b = studio.owner, studio.base
    sid, _ = await _upload_source(o, b)
    # this week's file has a column the dataset did not have
    newer = b"region,amount,closed,channel\nDammam,10,no,web\n"
    up = (await o.post(f"{b}/sources/{sid}/upload", files={"file": ("sales.csv", newer, "text/csv")})).json()
    assert up["run"]["pending"] == {"sales": ["channel"]}
    t = next(t for t in up["tables"] if t["slug"] == "sales")
    assert t["pending"] == ["channel"] and "channel" not in [f["name"] for f in t["fields"]]
    added = (await o.post(f"{b}/sources/{sid}/columns", json={"table": "sales", "add": ["channel"]})).json()
    t = next(t for t in added["tables"] if t["slug"] == "sales")
    assert "channel" in [f["name"] for f in t["fields"]] and t["pending"] == []


@pytest.mark.asyncio
async def test_secrets_are_sealed_and_never_sent_back(studio, monkeypatch):
    o, b = studio.owner, studio.base
    s = await o.post(f"{b}/sources", json={"name": "ERP", "kind": "postgres",
                                           "settings": {"host": "db.example", "database": "erp", "user": "reader"},
                                           "secrets": {"password": "hunter2"}})
    assert s.status_code == 201, s.text
    body = s.json()
    assert body["secrets_set"] == ["password"] and "hunter2" not in s.text
    got = await o.get(f"{b}/sources/{body['id']}")
    assert "hunter2" not in got.text and got.json()["settings"]["host"] == "db.example"
    from database import async_session
    from models.data_studio import StudioItem
    async with async_session() as db:
        item = await db.get(StudioItem, uuid.UUID(body["id"]))
        assert "hunter2" not in (item.sealed or "") and "hunter2" not in str(item.body)
    # a test with the password left blank uses the sealed one; failures come back in words
    seen = {}

    def fake_test(self, cfg):
        seen.update(cfg)
        from services.data_studio.sources import SourceProblem
        raise SourceProblem("The Postgres database at db.example does not accept connections from Forge.")
    monkeypatch.setattr("services.data_studio.sources.Postgres.test", fake_test)
    t = (await o.post(f"{b}/sources/test", json={"kind": "postgres", "source_id": body["id"],
                                                 "settings": {"host": "db.example", "database": "erp", "user": "reader"}})).json()
    assert t["ok"] is False and "accept connections" in t["message"] and seen["password"] == "hunter2"


@pytest.mark.asyncio
async def test_a_member_cannot_connect_unless_the_organisation_says_so(studio):
    o, m, b = studio.owner, studio.member, studio.base
    assert (await m.post(f"{b}/sources", json={"name": "x", "kind": "file"})).status_code == 403
    await o.put(f"{b}/settings", json={"connectors": "everyone"})
    assert (await m.post(f"{b}/sources", json={"name": "x", "kind": "file"})).status_code == 201


def test_every_kind_has_a_form_and_the_unready_ones_say_why():
    from services.data_studio import sources as S
    kinds = {k["kind"]: k for k in S.catalogue_of_kinds()}
    assert {"file", "sftp", "postgres", "mysql", "mongodb", "s3", "gcs", "snowflake", "bigquery", "google_sheets", "web_api"} <= set(kinds)
    assert kinds["snowflake"]["ready"] is False and kinds["postgres"]["ready"] is True and kinds["postgres"]["live"] is True
    with pytest.raises(S.SourceProblem, match="needs its connector"):
        S.adapter("snowflake").test({})
    tables, aside = S.parse_file("x.csv", b"a;b\n1;2\n3;4\n")
    assert tables["x"].num_rows == 2 and tables["x"].column("a").to_pylist() == [1.0, 3.0]


@pytest.mark.asyncio
async def test_a_damaged_upload_is_refused_in_words_and_leaves_nothing_behind(studio):
    o, b = studio.owner, studio.base
    s = await o.post(f"{b}/sources", json={"name": "Damaged", "kind": "file"})
    sid = s.json()["id"]
    for name, data in (("report.xlsx", b"not a zip at all"), ("rows.parquet", b"PAR1 junk"), ("x.json", b"{oops"), ("a.exe", b"MZ")):
        r = await o.post(f"{b}/sources/{sid}/upload", files={"file": (name, data, "application/octet-stream")})
        assert r.status_code == 422, (name, r.status_code, r.text[:120])
        assert "Traceback" not in r.text and ("could not be read" in r.text or "reads CSV" in r.text)
    shown = (await o.get(f"{b}/sources/{sid}")).json()
    assert not shown.get("tables")                                  # nothing half-made from the failures
    # and a good file still goes in afterwards
    ok = await o.post(f"{b}/sources/{sid}/upload", files={"file": ("sales.csv", b"region,amount\nRiyadh,100\nRiyadh,50\n", "text/csv")})
    assert ok.status_code == 200 and ok.json()["tables"][0]["rows"] == 2


@pytest.mark.asyncio
async def test_a_repeated_column_in_an_uploaded_file_keeps_all_its_data(studio):
    o, b = studio.owner, studio.base
    sid = (await o.post(f"{b}/sources", json={"name": "Twice", "kind": "file"})).json()["id"]
    up = await o.post(f"{b}/sources/{sid}/upload", files={"file": ("t.csv", b"amount,amount\n1,2\n3,4\n", "text/csv")})
    assert up.status_code == 200, up.text
    names = [f["name"] for f in up.json()["tables"][0]["fields"]]
    assert len(names) == 2 and len({n.lower() for n in names}) == 2
