"""This week in your data (plan 2026-12-27, part 5).

What matters: a week far from the usual is said, with the numbers the rows give and the groups that made it; a
steady week is not; a mix that moved is said; what changed since a week ago is said where a copy was kept; each
insight opens as a report that gives the same number; only the person's rows are read.
"""
from __future__ import annotations

import datetime as dt
import random

import pyarrow as pa
import pytest

from services.data_studio import catalogue as C
from services.data_studio import insights as I
from services.data_studio import query as Q
from services.data_studio import slices, store
from services.data_studio.sync import digest_of
from tests.test_data_studio_predictions_and_drivers import ORG, _doc

TODAY = dt.date.today()


def _orders() -> list[dict]:
    """Eight steady weeks of about 20 orders, mostly on the web; then a week of 50, most by phone."""
    rnd = random.Random(3)
    rows, n = [], 0
    for back in range(7 * I.WEEKS):
        day = TODAY - dt.timedelta(days=back)
        last_week = back < 7
        for _ in range(7 if last_week else 3):
            phone = rnd.random() < (0.7 if last_week else 0.15)
            rows.append({"id": f"o{n}", "ref": f"ORD-{n}", "status": "Delivered", "channel": "Phone" if phone else "Web",
                         "customerId": f"c{n % 4}", "amount": 100.0, "placed": day, "cancelledOn": None,
                         "paidLate": False, "cardNumber": "4111"})
            n += 1
    return rows


def _customers() -> list[dict]:
    """A steady trickle: nothing to say."""
    return [{"id": f"c{i}", "name": f"Customer {i}", "region": "North", "joined": TODAY - dt.timedelta(days=i)}
            for i in range(60)]


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    doc = _doc()
    doc["data"]["entities"][1]["fields"].append({"name": "joined", "type": "date"})
    cat = C.build([("ab12", "Shop", "/x", doc)])
    rows = _orders()
    week_ago = pa.Table.from_pylist([r for r in rows if r["placed"] <= TODAY - dt.timedelta(days=7)])
    store.write_table(ORG, "ab12", "orders", week_ago)
    store.keep_history(ORG, "ab12", "orders", week_ago, digest_of(week_ago), today=TODAY - dt.timedelta(days=7))
    now = pa.Table.from_pylist(rows)
    store.write_table(ORG, "ab12", "orders", now)
    store.write_table(ORG, "ab12", "customers", pa.Table.from_pylist(_customers()))
    return cat


def test_a_busy_week_is_said_with_its_numbers_and_why(shop):
    got = I.week(ORG, shop, today=TODAY)
    count = next(x for x in got["insights"] if x["kind"] == "count" and x["record"] == "ab12.orders")
    assert count["numbers"]["now"] == 49 and count["numbers"]["before"] == 21
    assert count["said"].startswith("49 new order records in the last 7 days: 133% more than the 7 days before (21)")
    assert "the most in nine weeks" in count["said"] and count["up"]
    assert "Channel" in count.get("why", "")                       # most of the rise came from phone orders
    # the report it opens gives the same number
    ans = Q.run(ORG, shop, count["query"])
    assert ans["rows"][0][0] == 49


def test_a_mix_that_moved_is_said(shop):
    got = I.week(ORG, shop, today=TODAY)
    mix = next(x for x in got["insights"] if x["kind"] == "mix" and x["field"] == "channel")
    assert mix["value"] == "Phone" and mix["up"]
    assert mix["said"].startswith("Phone was ") and mix["said"].endswith("in the eight weeks before.")


def test_what_changed_since_the_copy_a_week_ago_is_said(shop):
    got = I.week(ORG, shop, today=TODAY)
    assert not any(x["kind"] == "changes" for x in got["insights"])       # only new ones: the count says it
    rows = _orders()
    for r in rows[-31:-1]:
        r["status"] = "Cancelled"                                        # 30 older orders changed since
    store.write_table(ORG, "ab12", "orders", pa.Table.from_pylist(rows[:-1]))  # and the oldest removed
    ch = next(x for x in I.week(ORG, shop, today=TODAY)["insights"] if x["kind"] == "changes")
    assert ch["numbers"] == {"added": 49, "removed": 1, "changed": 30}
    assert ch["said"].startswith("Since ") and "Status" in ch["said"]


def test_an_amount_that_moved_with_the_count_is_not_said_twice(shop):
    got = I.week(ORG, shop, today=TODAY)
    assert not any(x["kind"] == "amount" for x in got["insights"])


def test_a_steady_record_says_nothing(shop):
    got = I.week(ORG, shop, today=TODAY)
    assert not any(x["record"] == "ab12.customers" for x in got["insights"])
    assert "Customer" in got["quiet"]
    assert got["looked"] == 2 and got["said"].startswith("The 7 days from ")


def test_only_the_persons_rows_are_read(shop):
    allowed = slices.Slice({"ab12.orders": frozenset({"o0", "o1"}), "ab12.customers": None})
    got = I.week(ORG, shop, allowed=allowed, today=TODAY)
    assert not any(x["record"] == "ab12.orders" and x["kind"] == "count" for x in got["insights"])


def test_the_date_that_says_when_it_happened():
    cat = C.build([("ab12", "Shop", "/x", _doc())])
    assert I.when_field(cat.record("ab12.orders")).name == "placed"
    assert I.when_field(cat.record("ab12.customers")) is None
