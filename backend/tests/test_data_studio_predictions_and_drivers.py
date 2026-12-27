"""Data Studio says what goes with an outcome, which records are likely to have it, and forecasts with the seasons
(plan 2026-12-27, parts 4 and 6).

What matters: the fields that truly go with an outcome are found and said in numbers the rows back, and a field
that does not is not; the groups where it is most common name their records; predictions are learned only from
decided records, tried on records held back and said honestly, score the undecided ones with reasons, and leave out
a field that gives the answer away; only the person's rows are read and no sensitive field is used; a forecast
follows a yearly pattern when there is one and not when there isn't.
"""
from __future__ import annotations

import datetime as dt
import math
import random
import uuid

import pyarrow as pa
import pytest

from services.data_studio import analysis as AN
from services.data_studio import catalogue as C
from services.data_studio import predict as P
from services.data_studio import slices, store

ORG = uuid.UUID("00000000-0000-0000-0000-0000000000cc")
TODAY = dt.date(2026, 12, 27)


def _doc() -> dict:
    return {"data": {
        "entities": [
            {"id": "E1", "name": "Order", "table": "orders", "labelField": "ref", "fields": [
                {"name": "id", "type": "uuid"},
                {"name": "ref", "type": "string"},
                {"name": "status", "type": "enum", "enumValues": ["Open", "Delivered", "Cancelled"]},
                {"name": "channel", "type": "enum", "enumValues": ["Web", "Phone", "Shop"]},
                {"name": "customerId", "type": "uuid"},
                {"name": "amount", "type": "money"},
                {"name": "placed", "type": "date"},
                {"name": "cancelledOn", "type": "date"},
                {"name": "paidLate", "type": "boolean"},
                {"name": "cardNumber", "type": "string", "sensitive": True}]},
            {"id": "E2", "name": "Customer", "table": "customers", "labelField": "name", "fields": [
                {"name": "id", "type": "uuid"}, {"name": "name", "type": "string"},
                {"name": "region", "type": "enum", "enumValues": ["North", "South"]}]},
        ],
        "relationships": [{"from": "E2", "fromField": "id", "kind": "one_to_many", "to": "E1", "toField": "customerId"}],
    }}


def _orders(n: int = 600) -> list[dict]:
    """Phone orders and large ones are cancelled far more often; a date is filled in only once cancelled; the last
    fifty are still open."""
    rnd = random.Random(11)
    out = []
    for i in range(n):
        channel = rnd.choice(["Web", "Web", "Phone", "Shop"])
        amount = round(rnd.uniform(20, 900), 2)
        p = 0.06 + (0.45 if channel == "Phone" else 0) + (0.25 if amount > 600 else 0)
        status = "Open" if i >= n - 50 else ("Cancelled" if rnd.random() < p else "Delivered")
        placed = TODAY - dt.timedelta(days=rnd.randint(5, 400))
        out.append({"id": f"o{i:03d}", "ref": f"ORD-{i:03d}", "status": status, "channel": channel,
                    "customerId": f"c{i % 40:02d}", "amount": amount, "placed": placed,
                    "cancelledOn": placed + dt.timedelta(days=2) if status == "Cancelled" else None,
                    "paidLate": rnd.random() < 0.2, "cardNumber": "4111"})
    return out


@pytest.fixture
def shop(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    cat = C.build([("ab12", "Shop", "/x", _doc())])
    store.write_table(ORG, "ab12", "orders", pa.Table.from_pylist(_orders()))
    store.write_table(ORG, "ab12", "customers", pa.Table.from_pylist(
        [{"id": f"c{i:02d}", "name": f"Customer {i}", "region": "North" if i % 2 else "South"} for i in range(40)]))
    return cat


CANCELLED = {"field": "status", "is": "Cancelled", "open": ["Open"]}


# ── part 6: what goes with it ─────────────────────────────────────────────

def test_drivers_find_the_fields_that_go_with_it_and_not_the_ones_that_dont(shop):
    got = P.drivers(ORG, shop, "ab12.orders", CANCELLED, today=TODAY)
    assert got["records"] == 550                                   # the open ones are not decided: left out
    assert got["usual_said"].startswith("Of 550 order records, ") and "have status Cancelled" in got["usual_said"]
    top = got["drivers"][0]
    assert top["field"] in ("channel", "amount") and top["count"] >= 5
    phone = next(d for d in got["drivers"] if d["when"] == "Channel is Phone")
    assert phone["value"] > 2 * got["usual"] and phone["said"].startswith("When Channel is Phone, ")
    assert "× the usual" in phone["said"]
    named = {d["field"] for d in got["drivers"]}
    assert "paidLate" not in named and "customerId" not in named   # no more than chance
    assert "cardNumber" not in named                                # never a sensitive field
    assert "cancelledOn" not in named and any("Cancelled on" in s for s in got["left_out"])
    rows = {r["id"]: r for r in _orders()}
    assert all(rows[i]["channel"] == "Phone" for i in phone["ids"])  # the records it names are the ones it says
    assert sum(rows[i]["status"] == "Cancelled" for i in phone["ids"]) / len(phone["ids"]) == pytest.approx(phone["value"])


def test_the_groups_where_it_is_most_common_are_said_as_conditions(shop):
    got = P.drivers(ORG, shop, "ab12.orders", CANCELLED, today=TODAY)
    seg = got["segments"][0]
    assert seg["value"] > got["usual"] * 1.3 and seg["said"].startswith("When ")
    assert any("Channel is Phone" in c or "Amount is over" in c for c in seg["when"])


def test_a_number_outcome_says_where_it_is_higher(shop):
    got = P.drivers(ORG, shop, "ab12.orders", {"field": "amount"}, today=TODAY)
    assert got["outcome"]["kind"] == "number" and "on average" in got["usual_said"]


def test_only_the_persons_rows_are_read(shop):
    mine = {f"o{i:03d}" for i in range(0, 300)}
    allowed = slices.Slice({"ab12.orders": mine})
    got = P.drivers(ORG, shop, "ab12.orders", CANCELLED, allowed=allowed, today=TODAY)
    assert got["records"] == 300
    assert all(i in mine for d in got["drivers"] for i in d["ids"])


def test_an_outcome_it_cannot_understand_is_said(shop):
    with pytest.raises(P.PredictProblem, match="“Lost” is not a status"):
        P.drivers(ORG, shop, "ab12.orders", {"field": "status", "is": "Lost"})
    with pytest.raises(P.PredictProblem, match="Say which status"):
        P.drivers(ORG, shop, "ab12.orders", {"field": "status"})
    with pytest.raises(P.PredictProblem, match="Pick a field"):
        P.drivers(ORG, shop, "ab12.orders", {"field": "cardNumber", "is": "x"})
    few = {"field": "status", "is": "Cancelled"}
    with pytest.raises(P.PredictProblem, match="it takes 30"):
        P.drivers(ORG, shop, "ab12.orders", few, where=[{"field": "ref", "op": "is", "value": "ORD-001"}])


# ── part 4: which records are likely to ──────────────────────────────────

def test_predictions_learn_from_decided_records_and_score_the_open_ones(shop):
    got = P.predict(ORG, shop, "ab12.orders", CANCELLED, today=TODAY)
    assert got["learned_from"] == 550 and got["scored"] == 50
    assert got["quality"]["grade"] in ("good", "fair") and got["quality"]["auc"] >= 0.7
    assert got["quality"]["said"].startswith("Tried on ") and "records it did not learn from" in got["quality"]["said"]
    rows = {r["id"]: r for r in _orders()}
    assert all(rows[r["id"]]["status"] == "Open" for r in got["rows"])
    scores = [r["score"] for r in got["rows"]]
    assert scores == sorted(scores, reverse=True) and all(0 <= s <= 1 for s in scores)
    phone = [r["score"] for r in got["rows"] if rows[r["id"]]["channel"] == "Phone"]
    web = [r["score"] for r in got["rows"] if rows[r["id"]]["channel"] == "Web" and rows[r["id"]]["amount"] < 500]
    assert sum(phone) / len(phone) > sum(web) / len(web)
    first = got["rows"][0]
    assert first["name"].startswith("ORD-") and first["why"] and all(w["up"] for w in first["why"])
    assert any(w["said"] in ("Channel is Phone",) or w["said"].startswith("Amount is ") for w in first["why"])
    assert got["said"].endswith("are more likely than not to end with status Cancelled.")


def test_a_field_that_gives_the_answer_away_is_left_out_and_said(shop):
    got = P.predict(ORG, shop, "ab12.orders", CANCELLED, today=TODAY)
    assert any("Cancelled on" in s and "only once the outcome has happened" in s for s in got["left_out"])
    assert all(w["field"] != "cancelledOn" for w in got["weights"])
    assert all(w["field"] != "cardNumber" for w in got["weights"])
    # only the fields that help on records it did not learn from: the date placed and paying late tell nothing
    assert {w["field"] for w in got["weights"]} <= {"channel", "amount"}


def test_a_groups_conditions_say_each_field_once(shop):
    got = P.drivers(ORG, shop, "ab12.orders", CANCELLED, today=TODAY)
    for seg in got["segments"]:
        names = [c.split(" is ")[0].split(" at most")[0].split(" more than")[0] for c in seg["when"]]
        assert len(names) == len(set(names)), seg["when"]


def test_a_number_is_estimated_with_how_far_off_it_was(shop):
    got = P.predict(ORG, shop, "ab12.orders", {"field": "amount"},
                    predict_for=[{"field": "status", "op": "is", "value": "Open"}], today=TODAY)
    assert got["scored"] == 50 and "off on average" in got["quality"]["said"]


def test_too_few_of_either_side_is_said(shop):
    with pytest.raises(P.PredictProblem, match="with and"):
        P.predict(ORG, shop, "ab12.orders", {"field": "status", "is": "Cancelled", "open": ["Open"]},
                  learn_from=[{"field": "channel", "op": "is", "value": "Web"}, {"field": "amount", "op": "lt", "value": 150}])


# ── part 4: forecasts follow the seasons ─────────────────────────────────

def test_a_forecast_follows_a_yearly_pattern_when_there_is_one():
    ys = [100 + 40 * math.sin(2 * math.pi * i / 12) + i for i in range(36)]
    f = AN.forecast(ys, 12, season=12)
    want = [100 + 40 * math.sin(2 * math.pi * i / 12) + i for i in range(36, 48)]
    assert f[0]["seasonal"] and max(abs(a["value"] - b) for a, b in zip(f, want)) < 15
    plain = AN.forecast(ys, 12)
    assert max(abs(a["value"] - b) for a, b in zip(plain, want)) > 25


def test_no_pattern_no_seasons():
    steady = [100 + 2 * i + (i % 3) for i in range(30)]
    assert not AN.forecast(steady, 3, season=12)[0].get("seasonal")
    assert not AN.forecast(steady[:20], 3, season=12)[0].get("seasonal")   # under two whole years: not tried


def test_an_answer_by_month_says_it_follows_the_year():
    months = [f"{2023 + i // 12}-{i % 12 + 1:02d}" for i in range(36)]
    rows = [[m, round(100 + 40 * math.sin(2 * math.pi * i / 12) + i)] for i, m in enumerate(months)]
    cols = [{"key": "m", "role": "dimension", "bucket": "month"}, {"key": "n", "label": "Orders", "role": "measure"}]
    q = {"measures": [{"key": "n", "aggregation": "sum"}]}
    got = AN.analyse(q, cols, rows, today=dt.date(2026, 6, 1), steps=6)
    assert got["seasonal"] == "year" and any("pattern of each year" in s for s in got["said"])
