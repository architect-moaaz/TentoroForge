"""What goes with an outcome and which records are likely to, through the routes (plan 2026-12-27, parts 4 and 6):
only the person's rows, and what can't be worked out said in words."""
from __future__ import annotations

import datetime as dt
import random
import uuid

import pyarrow as pa
import pytest

from services.data_studio import store
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture


def _claims(n: int = 120) -> pa.Table:
    """Ocean carriers' claims settle far less often; the last twenty are still open."""
    rnd = random.Random(5)
    rows = []
    for i in range(n):
        carrier = f"c{i % 3 + 1}"                    # c1 is Ocean, c2 and c3 Road in the stand-in app
        settled = rnd.random() < (0.2 if carrier == "c1" else 0.8)
        rows.append({"id": f"k{i}", "claimNumber": f"CL-{i:03d}", "carrierId": carrier,
                     "status": "Open" if i >= n - 20 else ("Settled" if settled else "Rejected"),
                     "approvedPayoutAmount": float(rnd.randint(100, 900)),
                     "dateFiled": dt.date(2026, 1, 1) + dt.timedelta(days=i)})
    return pa.Table.from_pylist(rows)


@pytest.mark.asyncio
async def test_understand_and_predict_answer_and_say_what_they_cannot(studio):
    o, b = studio.owner, studio.base
    store.write_table(uuid.UUID(studio.org), "ab12", "claims", _claims())
    settled = {"field": "status", "is": "Settled", "open": ["Open"]}
    got = await o.post(f"{b}/understand", json={"record": "ab12.claims", "outcome": settled})
    assert got.status_code == 200, got.text
    d = got.json()
    assert d["records"] == 100 and any(x["field"] == "carrierId" for x in d["drivers"])
    pr = await o.post(f"{b}/predict", json={"record": "ab12.claims", "outcome": settled})
    assert pr.status_code == 200, pr.text
    assert pr.json()["scored"] == 20 and pr.json()["quality"]["said"]
    bad = await o.post(f"{b}/understand", json={"record": "ab12.claims", "outcome": {"field": "claimantBankAccount", "is": "x"}})
    assert bad.status_code == 422 and "Pick a field" in bad.json()["detail"]
    # a member reads only the two claims the app lets them: too few to learn from, and said
    few = await studio.member.post(f"{b}/predict", json={"record": "ab12.claims", "outcome": settled})
    assert few.status_code == 422 and "it takes 30" in few.json()["detail"]


@pytest.mark.asyncio
async def test_this_week_answers_over_the_persons_rows(studio):
    o, b = studio.owner, studio.base
    today = dt.date.today()
    rows = [{"id": f"k{i}", "claimNumber": f"CL-{i:03d}", "carrierId": "c1", "status": "Open", "approvedPayoutAmount": 10.0,
             "dateFiled": today - dt.timedelta(days=i // (6 if i < 42 else 2))} for i in range(150)]
    store.write_table(uuid.UUID(studio.org), "ab12", "claims", pa.Table.from_pylist(rows))
    got = (await o.get(f"{b}/insights")).json()
    assert got["looked"] >= 1 and got["said"].startswith("The 7 days from ")
    assert any(x["record"] == "ab12.claims" and x["kind"] == "count" for x in got["insights"])
    mine = (await studio.member.get(f"{b}/insights")).json()       # two claims only: nothing to say about them
    assert not any(x["record"] == "ab12.claims" and x["kind"] == "count" for x in mine["insights"])
