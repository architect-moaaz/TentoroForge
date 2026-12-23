"""Data Studio data out (2026-12-22, docs/plans/2026-12-22-data-studio-bi.md part 4): Studio keys, CSV / JSON / OData
feeds an outside tool reads with one, and feeds that send rows out to a database or bucket.

Real sign-ups and the stand-in claims copy (k1 Settled, k2 Settled, k3 Open, k4 Settled; the member may read k1, k2).
The outside database and bucket are stood in at the driver.
"""
from __future__ import annotations

import base64
import datetime as dt
import uuid
from xml.etree import ElementTree as ET

import pytest
from httpx import ASGITransport, AsyncClient

from main import app
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture
from tests.routers.test_data_studio_sources import _upload_source

BY_STATUS = {"query": {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}],
                       "dimensions": [{"field": "status"}]}}


def _tool() -> AsyncClient:
    """An outside tool: no sign-in, no cookie."""
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _report(c, b, name, body=BY_STATUS):
    r = await c.post(f"{b}/items", json={"kind": "report", "name": name, "body": body})
    assert r.status_code == 201, r.text
    return r.json()["id"]


async def _key(c, b, items, **kw):
    r = await c.post(f"{b}/keys", json={"name": "Power BI", "items": items, **kw})
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.asyncio
async def test_a_key_is_made_by_a_data_owner_shown_once_and_reads_only_its_items(studio):
    o, m, b = studio.owner, studio.member, studio.base
    rid = await _report(o, b, "Claims by status")
    other = await _report(o, b, "Not in the key")
    k = await _key(o, b, [rid])
    assert k["key"].startswith("fsk_") and k["last4"] == k["key"][-4:] and k["items"] == [{"id": rid, "name": "Claims by status"}]
    listed = (await o.get(f"{b}/keys")).json()
    assert "key" not in listed[0] and listed[0]["uses"] == 0, "the key itself is never shown again"
    assert (await m.get(f"{b}/keys")).status_code == 403
    assert (await m.post(f"{b}/keys", json={"name": "x", "items": [rid]})).status_code == 403
    feeds = f"/api/studio-feeds/{studio.org}"
    async with _tool() as t:
        assert (await t.get(f"{feeds}/items/{rid}.json")).status_code == 401
        nope = await t.get(f"{feeds}/items/{rid}.json", headers={"Authorization": "Bearer fsk_wrong"})
        assert nope.status_code == 401 and "WWW-Authenticate" in nope.headers
        ok = await t.get(f"{feeds}/items/{rid}.json", headers={"Authorization": f"Bearer {k['key']}"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["columns"] == ["Status", "Number of claim records"] and sorted(ok.json()["rows"]) == [["Open", 1], ["Settled", 3]]
        basic = base64.b64encode(f"anyone:{k['key']}".encode()).decode()
        csv = await t.get(f"{feeds}/items/{rid}.csv", headers={"Authorization": f"Basic {basic}"})
        assert csv.status_code == 200 and csv.text.lstrip("﻿").splitlines()[0] == "Status,Number of claim records"
        assert (await t.get(f"{feeds}/items/{other}.json", headers={"X-Studio-Key": k["key"]})).status_code == 403
        assert (await t.get(f"{feeds}/items/{rid}.json?key={k['key']}")).status_code == 200
    used = (await o.get(f"{b}/keys")).json()[0]
    assert used["uses"] == 4 and used["last_used_at"]


@pytest.mark.asyncio
async def test_a_key_reads_as_its_person_and_stops_when_revoked_or_expired(studio):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Claims by status")
    as_member = await _key(o, b, [rid], acts_as=studio.mid)
    feeds = f"/api/studio-feeds/{studio.org}"
    async with _tool() as t:
        got = (await t.get(f"{feeds}/items/{rid}.json", headers={"X-Studio-Key": as_member["key"]})).json()
        assert got["rows"] == [["Settled", 2]], "the tool sees what the member sees: k1 and k2"
        await o.delete(f"{b}/keys/{as_member['id']}")
        gone = await t.get(f"{feeds}/items/{rid}.json", headers={"X-Studio-Key": as_member["key"]})
        assert gone.status_code == 401 and "revoked" in gone.json()["detail"]
        short = await _key(o, b, [rid], expires_in_days=1)
        from database import async_session
        from models.data_studio import StudioKey
        async with async_session() as db:
            (await db.get(StudioKey, uuid.UUID(short["id"]))).expires_at = dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=1)
            await db.commit()
        late = await t.get(f"{feeds}/items/{rid}.json", headers={"X-Studio-Key": short["key"]})
        assert late.status_code == 401 and "expired" in late.json()["detail"]
    assert (await o.post(f"{b}/keys", json={"name": "x", "items": [rid], "acts_as": str(uuid.uuid4())})).status_code == 422
    from services.data_studio import items as I
    assert {"key_made", "key_revoked"} <= I.AUDITED


@pytest.mark.asyncio
async def test_odata_lists_describes_and_serves_each_report_tile_and_dataset(studio):
    o, b = studio.owner, studio.base
    rid = await _report(o, b, "Claims by status")
    board = {"tiles": [{"id": "t1", "kind": "report", "title": "Paid", "w": 4, "h": 2, "query": {
        "from": {"record": "ab12.claims"}, "measures": [{"key": "paid", "aggregation": "sum", "field": "approvedPayoutAmount"}]}},
        {"id": "t2", "kind": "text", "title": "Note", "text": "x"}]}
    bid = (await o.post(f"{b}/items", json={"kind": "board", "name": "Desk", "body": board})).json()["id"]
    sid, _ = await _upload_source(o, b)
    k = await _key(o, b, [rid, bid, sid])
    root = f"/api/studio-feeds/{studio.org}/odata"
    h = {"X-Studio-Key": k["key"]}
    async with _tool() as t:
        svc = await t.get(root, headers=h)
        assert svc.status_code == 200 and svc.headers["OData-Version"] == "4.0"
        names = [s["name"] for s in svc.json()["value"]]
        assert len(names) == 3 and names[0].startswith("Claims_by_status_") and names[1].startswith("Desk_Paid_") \
            and names[2].startswith("Partner_sales_Sales_"), "a report, the board's one number tile, the dataset's table"
        meta = await t.get(f"{root}/$metadata", headers=h)
        assert meta.status_code == 200 and meta.headers["content-type"].startswith("application/xml")
        doc = ET.fromstring(meta.text)
        ns = {"e": "http://docs.oasis-open.org/odata/ns/edm"}
        types = {et.get("Name"): {p.get("Name"): p.get("Type") for p in et.findall("e:Property", ns)}
                 for et in doc.iter("{http://docs.oasis-open.org/odata/ns/edm}EntityType")}
        assert types[names[0]] == {"Row": "Edm.Int64", "status": "Edm.String", "n": "Edm.Double"}
        assert types[names[2]]["amount"] == "Edm.Double" and "Row" in types[names[2]]
        rows = (await t.get(f"{root}/{names[0]}", headers=h)).json()
        assert rows["@odata.context"].endswith(f"$metadata#{names[0]}")
        assert sorted((r["status"], r["n"]) for r in rows["value"]) == [("Open", 1.0), ("Settled", 3.0)]
        paid = (await t.get(f"{root}/{names[1]}", headers=h)).json()["value"]
        assert paid == [{"Row": 1, "paid": 3900.0}]
        sales = (await t.get(f"{root}/{names[2]}?$select=region", headers=h)).json()["value"]
        assert sorted(r["region"] for r in sales) == ["Jeddah", "Riyadh", "Riyadh"] and set(sales[0]) == {"Row", "region"}
        page = (await t.get(f"{root}/{names[2]}?$top=2", headers=h)).json()
        assert len(page["value"]) == 2 and "@odata.nextLink" not in page, "$top asked for two: no more pages"
        filt = (await t.get(f"{root}/{names[0]}?$filter=status eq 'Open'", headers=h)).json()["value"]
        assert [(r["status"], r["n"]) for r in filt] == [("Open", 1.0)], "Excel's filter, folded into the request"
        riy = (await t.get(f"{root}/{names[2]}?$filter=amount gt 0 and contains(region,'Riy')&$orderby=amount desc", headers=h)).json()
        assert len(riy["value"]) == 2 and all(r["region"] == "Riyadh" for r in riy["value"])
        assert [r["amount"] for r in riy["value"]] == sorted((r["amount"] for r in riy["value"]), reverse=True)
        lower = await t.get(f"{root}/{names[0]}?$filter=tolower(status) eq 'open'", headers=h)
        assert lower.status_code == 501 and "tolower" in lower.json()["error"]["message"], "never ignored: refused in words"
        assert (await t.get(f"{root}/{names[0]}?$filter=nope eq 1", headers=h)).status_code == 400
        assert (await t.get(f"{root}/{names[0]}?$expand=x", headers=h)).status_code == 501
        assert (await t.get(f"{root}/Nothing", headers=h)).status_code == 404
        assert (await t.get(f"{root}/{names[0]}?$select=nope", headers=h)).status_code == 400


@pytest.mark.asyncio
async def test_a_datasets_records_page_with_a_next_link(studio, monkeypatch):
    from services.data_studio import keys as K
    o, b = studio.owner, studio.base
    sid, _ = await _upload_source(o, b)
    k = await _key(o, b, [sid])
    monkeypatch.setattr(K, "PAGE", 2)
    root = f"/api/studio-feeds/{studio.org}/odata"
    async with _tool() as t:
        name = (await t.get(root, headers={"X-Studio-Key": k["key"]})).json()["value"][0]["name"]
        first = (await t.get(f"{root}/{name}", headers={"X-Studio-Key": k["key"]})).json()
        assert len(first["value"]) == 2 and first["@odata.nextLink"].endswith(f"/{name}?$skip=2")
        nxt = first["@odata.nextLink"].split("http://test", 1)[1]
        second = (await t.get(nxt, headers={"X-Studio-Key": k["key"]})).json()
        assert len(second["value"]) == 1 and "@odata.nextLink" not in second
        assert [r["Row"] for r in first["value"] + second["value"]] == [1, 2, 3]
        whole = await t.get(f"/api/studio-feeds/{studio.org}/items/{sid}.csv", headers={"X-Studio-Key": k["key"]})
        assert whole.text.lstrip("﻿").splitlines()[1:] and len(whole.text.strip().splitlines()) == 4


async def _outside_source(org: str, kind: str, owner_id: str) -> str:
    from database import async_session
    from models.data_studio import StudioItem
    from services.data_studio import sealed
    async with async_session() as db:
        it = StudioItem(org_id=uuid.UUID(org), kind="source", name="Warehouse", owner_id=uuid.UUID(owner_id),
                        body={"kind": kind, "settings": {"host": "db.example.com", "database": "bi", "user": "studio",
                                                         "bucket": "lake", "prefix": "forge"}},
                        sealed=sealed.seal({"password": "x", "access_key_id": "a", "secret_access_key": "s"}))
        db.add(it)
        await db.commit()
        return str(it.id)


@pytest.mark.asyncio
async def test_a_feed_sends_its_rows_out_to_a_database_only_into_a_table_studio_made(studio, monkeypatch):
    from services.data_studio import sources
    o, m, b = studio.owner, studio.member, studio.base
    me = (await o.get("/api/auth/me")).json()["id"]
    sid, _ = await _upload_source(o, b)
    key = next(a for a in (await o.get(b)).json()["apps"] if a["kind"] == "source")["records"][0]["key"]
    wh = await _outside_source(studio.org, "postgres", me)
    wrote = []

    def fake_write(self, cfg, table, arrow):
        wrote.append((cfg["host"], cfg["password"], table, arrow.num_rows))
        return arrow.num_rows
    monkeypatch.setattr(sources.Postgres, "write", fake_write)
    body = {"from": {"record": key}, "steps": [], "to": {"kind": "outside", "source": wh, "table": "Studio Sales"}}
    f = await o.post(f"{b}/feeds", json={"name": "Sales to the warehouse", "body": body})
    assert f.status_code == 201, f.text
    tried = (await o.post(f"{b}/feeds/{f.json()['id']}/run", json={"dry_run": True})).json()
    assert tried["message"] == "Would replace studio_sales in Warehouse with 3 rows." and wrote == []
    ran = (await o.post(f"{b}/feeds/{f.json()['id']}/run", json={"dry_run": False})).json()
    assert ran["status"] == "done" and ran["message"] == "3 rows written to studio_sales in Warehouse."
    assert wrote == [("db.example.com", "x", "studio_sales", 3)], "written with the source's own sealed login"
    # only data owners send rows out; a source that can't receive is said
    await o.put(f"{b}/settings", json={"creators": "everyone"})
    assert (await m.post(f"{b}/feeds", json={"name": "x", "body": body})).status_code == 403
    sheet = await _outside_source(studio.org, "google_sheets", me)
    bad = await o.post(f"{b}/feeds", json={"name": "x", "body": {**body, "to": {"kind": "outside", "source": sheet, "table": "t"}}})
    assert bad.status_code == 422 and "can't receive" in bad.json()["detail"]
    assert (await o.post(f"{b}/feeds", json={"name": "x", "body": {**body, "to": {**body["to"], "table": "1x"}}})).status_code == 422


def test_postgres_replaces_only_a_table_it_made(monkeypatch):
    import psycopg2
    import pyarrow as pa
    import psycopg2.extras as X
    from services.data_studio import sources

    ran, inserted = [], []

    class Cur:
        def __init__(self, found):
            self.found = found
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, st, params=None): ran.append((repr(st), params))
        def fetchone(self): return self.found

    class Con:
        def __init__(self, found): self.found, self.done = found, None
        def cursor(self): return Cur(self.found)
        def commit(self): self.done = "commit"
        def rollback(self): self.done = "rollback"
        def close(self): pass

    monkeypatch.setattr(sources, "guard_host", lambda h: h)
    monkeypatch.setattr(sources, "pinned", lambda h: "203.0.113.7")      # the checked address (no lookup in a test)
    monkeypatch.setattr(X, "execute_values", lambda cur, st, rows, page_size=0: inserted.extend(rows))
    arrow = pa.table({"region": ["Riyadh", "Jeddah"], "amount": [100.0, 250.0], "closed": [True, False]})
    cfg = {"host": "db.example.com", "database": "bi", "user": "u", "password": "p"}
    con = Con(None)
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: con)
    assert sources.Postgres().write(cfg, "studio_sales", arrow) == 2 and con.done == "commit"
    assert "DROP TABLE IF EXISTS" in ran[1][0] and "Identifier('studio_sales')" in ran[1][0]
    assert "DOUBLE PRECISION" in ran[2][0] and "BOOLEAN" in ran[2][0]
    assert ran[3][1] == (sources.WRITTEN_BY,) and inserted == [("Riyadh", 100.0, True), ("Jeddah", 250.0, False)]
    ran.clear()
    theirs = Con(("Payroll — do not touch",))
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: theirs)
    with pytest.raises(sources.SourceProblem, match="did not make it"):
        sources.Postgres().write(cfg, "studio_sales", arrow)
    assert theirs.done == "rollback" and not any("DROP" in r[0] for r in ran)


def test_a_bucket_gets_one_parquet_file_and_keeps_files_it_did_not_write(monkeypatch):
    import io

    import pyarrow as pa
    import pyarrow.parquet as pq
    from services.data_studio import sources

    class NotThere(Exception):
        response = {"Error": {"Code": "404"}}

    put = {}

    class S3:
        def __init__(self, head): self.head = head
        def head_object(self, Bucket, Key):
            if self.head is None:
                raise NotThere()
            return self.head
        def put_object(self, **k): put.update(k)

    arrow = pa.table({"region": ["Riyadh"], "amount": [100.0]})
    cfg = {"bucket": "lake", "prefix": "/forge/", "access_key_id": "a", "secret_access_key": "s"}
    monkeypatch.setattr(sources.Bucket, "_s3", lambda self, c: S3(None))
    assert sources.Bucket().write(cfg, "Studio Sales", arrow) == 1
    assert put["Key"] == "forge/studio_sales/data.parquet" and put["Metadata"] == {"written-by": "forge-data-studio"}
    assert pq.read_table(io.BytesIO(put["Body"])).to_pylist() == [{"region": "Riyadh", "amount": 100.0}]
    monkeypatch.setattr(sources.Bucket, "_s3", lambda self, c: S3({"Metadata": {}}))
    with pytest.raises(sources.SourceProblem, match="did not write it"):
        sources.Bucket().write(cfg, "studio_sales", arrow)
    monkeypatch.setattr(sources.Bucket, "_s3", lambda self, c: S3({"Metadata": {"written-by": "forge-data-studio"}}))
    assert sources.Bucket().write(cfg, "studio_sales", arrow) == 1, "its own file is replaced"
