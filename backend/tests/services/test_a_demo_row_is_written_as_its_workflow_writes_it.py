"""Made-up rows agree with what their workflows write together.

Claimsdesk's archive said "Decided 6" over a list that said nothing had been
decided (2026-11-06). Both were right about the rows they read: six sample
Decisions pointed at claims still `Open`, `Under Review` and `Overdue`, one
claim held an approval AND a rejection, and the one `Approved` claim had no
decision at all. The seed the app boots with had the same fault. Rows were
invented one record type at a time, and nothing read the workflow that says
recording a decision marks its claim decided.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from services.blueprint.projection import seed_rows
from services.blueprint.workflow_effects import effects, settle

ROOT = Path(__file__).resolve().parents[2]


def _decide(name, outcome, *, guard, extra=None):
    steps = []
    if guard:
        steps += [
            {"key": "q", "type": "action", "entity": "ENTITY-002",
             "config": {"actionType": "db_query", "table": "decisions", "where": {"claimId": "{{claim.id}}"}}},
            {"key": "none_yet", "type": "condition",
             "config": {"expression": "count({{q.output}}) = 0"}},
        ]
    steps += [
        {"key": "ins", "type": "action", "entity": "ENTITY-002",
         "config": {"actionType": "db_insert", "table": "decisions",
                    "values": {"claimId": "{{claim.id}}", "outcome": outcome, "decidedAt": "$now",
                               **(extra or {})}}},
        {"key": "upd", "type": "action", "entity": "ENTITY-001",
         "config": {"actionType": "db_update", "table": "claims",
                    "values": {"status": outcome}, "where": {"id": "{{claim.id}}"}}},
        {"key": "hist", "type": "action", "entity": "ENTITY-003",
         "config": {"actionType": "db_insert", "table": "history",
                    "values": {"claimId": "{{claim.id}}", "eventType": "DecisionRecorded"}}},
    ]
    return {"name": name, "steps": steps}


def _doc():
    return {
        "data": {"entities": [
            {"id": "ENTITY-001", "name": "Claim", "table": "claims", "fields": [
                {"name": "id", "type": "uuid", "primaryKey": True},
                {"name": "status", "type": "enum",
                 "enumValues": ["Open", "Under Review", "Overdue", "Approved", "Rejected"],
                 "examples": ["Open", "Under Review", "Overdue", "Approved", "Rejected", "Open", "Under Review"]},
                {"name": "reference", "type": "string",
                 "examples": ["C-1", "C-2", "C-3", "C-4", "C-5", "C-6", "C-7"]}]},
            {"id": "ENTITY-002", "name": "Decision", "table": "decisions", "fields": [
                {"name": "id", "type": "uuid", "primaryKey": True},
                {"name": "claimId", "type": "uuid", "references": "ENTITY-001"},
                {"name": "outcome", "type": "string",
                 "examples": ["Approved", "Rejected", "Rejected", "Approved", "Rejected", "Rejected"]},
                {"name": "payoutAmount", "type": "money"},
                {"name": "note", "type": "string", "examples": ["a", "b", "c", "d", "e", "f"]}]},
            {"id": "ENTITY-003", "name": "History", "table": "history", "fields": [
                {"name": "id", "type": "uuid", "primaryKey": True},
                {"name": "claimId", "type": "uuid", "references": "ENTITY-001"},
                {"name": "eventType", "type": "string"}]},
        ]},
        "workflows": [
            _decide("Approve Claim", "Approved", guard=True),
            _decide("Reject Claim", "Rejected", guard=False, extra={"payoutAmount": 0}),
        ],
    }


def test_the_workflow_says_which_writes_go_together():
    found = {e["workflow"]: e for e in effects(_doc()) if e["child"] == "Decision"}
    assert found["Approve Claim"]["match"] == {"outcome": "Approved"}
    assert found["Approve Claim"]["set"] == {"status": "Approved"}
    assert found["Approve Claim"]["parent"] == "Claim" and found["Approve Claim"]["fk"] == "claimId"


def test_a_child_is_told_apart_by_what_the_siblings_fix_differently():
    rej = next(e for e in effects(_doc()) if e["workflow"] == "Reject Claim" and e["child"] == "Decision")
    assert rej["match"] == {"outcome": "Rejected"}       # not payoutAmount, which Approve leaves open
    assert rej["also"] == {"payoutAmount": 0}             # a rejection pays nothing


def test_a_child_both_workflows_write_alike_says_nothing():
    """Both write the same `DecisionRecorded` history entry; it cannot say
    which status the claim was left in, so it is not used."""
    assert not [e for e in effects(_doc()) if e["child"] == "History"]


def test_one_per_parent_is_the_relations():
    """Approve refuses while ANY decision exists for the claim; Reject forgot
    to. A claim with two decisions is one no approval could follow."""
    assert all(e["onePerParent"] for e in effects(_doc()) if e["child"] == "Decision")


def test_nothing_is_derived_that_no_workflow_writes():
    doc = _doc()
    doc["workflows"] = [{"name": "Note", "steps": [
        {"key": "ins", "type": "action", "entity": "ENTITY-002",
         "config": {"actionType": "db_insert", "table": "decisions",
                    "values": {"claimId": "{{claim.id}}", "outcome": "Approved"}}}]}]
    assert effects(doc) == []                              # an insert with no update beside it


def _consistent(claims, decisions, parent_index):
    held = [parent_index(d["claimId"]) for d in decisions]
    assert len(held) == len(set(held)), "a claim with two decisions"
    for d in decisions:
        assert claims[parent_index(d["claimId"])]["status"] == d["outcome"]
        if d["outcome"] == "Rejected":
            assert d.get("payoutAmount") == 0


def test_the_seed_the_app_boots_with_agrees_with_itself():
    seed = seed_rows(_doc())
    idx = lambda ref: int(ref.split("[")[1].rstrip("]"))  # noqa: E731
    _consistent(seed["claims"], seed["decisions"], idx)
    decided = [c for c in seed["claims"] if c["status"] in ("Approved", "Rejected")]
    assert len(decided) == len(seed["decisions"])        # "Decided N" is the list's N


def test_settling_prefers_the_parent_already_in_that_state():
    rows = {"Claim": [{"status": "Open"}, {"status": "Approved"}],
            "Decision": [{"claimId": 0, "outcome": "Approved"}]}
    eff = [{"child": "Decision", "fk": "claimId", "match": {"outcome": "Approved"}, "also": {},
            "parent": "Claim", "set": {"status": "Approved"}, "onePerParent": True}]
    settle(rows, eff, parent_of=lambda p, v: v, point_at=lambda p, i: i)
    assert rows["Decision"][0]["claimId"] == 1 and rows["Claim"][0]["status"] == "Open"


@pytest.mark.skipif(not shutil.which("node"), reason="the preview's sample data is JavaScript")
def test_the_preview_samples_keep_the_same_rule(tmp_path):
    """The page is JUDGED on these rows while it is written; a contradiction
    in them is a page marked down for a fault no running app can show."""
    doc = _doc()
    script = tmp_path / "s.mjs"
    script.write_text(
        f'import {{ sampleRow, described, settleSamples }} from "{ROOT / "static" / "jit-samples.mjs"}";\n'
        "const [ents, effs] = JSON.parse(process.argv[2]);\n"
        "const rows = {};\n"
        "for (const e of ents) rows[e.name] = Array.from({ length: described(e) }, (_, i) => sampleRow(e, i, ents));\n"
        "settleSamples(rows, effs);\n"
        "console.log(JSON.stringify(rows));\n")
    out = subprocess.run(["node", str(script), json.dumps([doc["data"]["entities"], effects(doc)])],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    rows = json.loads(out.stdout)
    ids = [c["id"] for c in rows["Claim"]]
    _consistent(rows["Claim"], rows["Decision"], ids.index)


def test_the_parents_spread_is_kept_and_surplus_children_go():
    """Converting free parents decided six of seven claims and emptied the
    queue (2026-11-06). The claims' states are the data model's spread."""
    seed = seed_rows(_doc())
    statuses = [c["status"] for c in seed["claims"]]
    assert statuses.count("Open") == 2 and statuses.count("Under Review") == 2
    assert len(seed["decisions"]) == 2                    # one per decided claim, the rest dropped


def test_a_dropped_row_is_renumbered_out_of_every_ref():
    from services.blueprint.projection import _drop_seed_rows
    seed = {"decisions": [{"n": 0}, {"n": 1}, {"n": 2}],
            "notes": [{"decisionId": "ref:decisions[2]"}, {"decisionId": "ref:decisions[1]"},
                      {"tags": ["ref:decisions[0]", "ref:decisions[1]"]}]}
    _drop_seed_rows(seed, "decisions", {1})
    assert [r["n"] for r in seed["decisions"]] == [0, 2]
    assert seed["notes"][0]["decisionId"] == "ref:decisions[1]"
    assert seed["notes"][1]["decisionId"] is None
    assert seed["notes"][2]["tags"] == ["ref:decisions[0]"]


def test_with_no_parent_in_that_state_one_is_made_so():
    rows = {"Claim": [{"status": "Open"}, {"status": "Open"}, {"status": "Open"}],
            "Decision": [{"claimId": 0, "outcome": "Approved"}, {"claimId": 1, "outcome": "Approved"}]}
    eff = [{"child": "Decision", "fk": "claimId", "match": {"outcome": "Approved"}, "also": {},
            "parent": "Claim", "set": {"status": "Approved"}, "onePerParent": True}]
    dropped = settle(rows, eff, parent_of=lambda p, v: v, point_at=lambda p, i: i)
    assert [c["status"] for c in rows["Claim"]] == ["Approved", "Open", "Open"]
    assert dropped == {"Decision": {1}}
