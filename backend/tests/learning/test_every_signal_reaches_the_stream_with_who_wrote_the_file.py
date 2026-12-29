"""Every account Forge already keeps is mirrored into the learning stream, once,
and a runtime error carries the node and release that wrote its file."""
import os
import time
import uuid
from types import SimpleNamespace

import pytest

from services.learning import adapters, events, provenance


@pytest.fixture(autouse=True)
def _sync(monkeypatch):
    monkeypatch.setattr(adapters, "_SYNC_STAMP", True)


def _kinds():
    return [e["kind"] for e in events.spooled()]


def test_a_build_run_pins_a_release_and_says_its_steps(tmp_path):
    from services.blueprint.run_ledger import RunLedger

    events.set_current_release(3)
    app = tmp_path / "app1"
    ledger = RunLedger(app, "20261228-100000-abcdef", phase="build")
    ledger.node_start("page_code")
    page = app / "app" / "orders" / "page.tsx"
    page.parent.mkdir(parents=True)
    page.write_text("export default function P() {}")
    ledger.repair("page_code", "Orders", 1, 2, "the list read a field the model does not have")
    ledger.node_done("page_code", 1)
    ledger.heartbeat()
    ledger.finish(SimpleNamespace(completed=["page_code"], failed=[], blocked=[]))

    assert events.pinned_release(app) == 3
    assert _kinds() == ["build.run", "build.repair", "build.node", "build.run"]
    repair = events.spooled()[1]
    assert repair["component"] == "pages" and repair["release_id"] == 3 and repair["signature"]
    wrote = provenance.of_file(app, "app/orders/page.tsx")
    assert wrote["node"] == "page_code" and wrote["component"] == "pages" and wrote["release"] == 3


def test_a_smith_turn_ledger_is_a_job_not_a_build(tmp_path):
    from services.blueprint.run_ledger import TurnLedger

    events.set_current_release(5)
    turn = TurnLedger(tmp_path / "app2", phase="smith")
    turn.end()
    [start, end] = events.spooled()
    assert start["payload"]["job"] == "smith-turn"
    assert events.pinned_release(tmp_path / "app2") is None  # only builds pin


def test_the_same_fault_on_two_apps_has_one_signature():
    a = adapters.signature("page_code", "Field 'total' missing on Order 123")
    b = adapters.signature("page_code", "Field 'amount' missing on Order 9")
    assert a == b
    assert a != adapters.signature("data_model", "Field 'total' missing on Order 123")


def test_a_runtime_error_says_which_node_wrote_its_file(tmp_path):
    app = tmp_path / "app3"
    (app / ".forge").mkdir(parents=True)
    provenance_doc = {"files": {"app/orders/page.tsx": {"node": "page_code", "component": "pages", "release": 2}}}
    import json
    (app / ".forge" / "provenance.json").write_text(json.dumps(provenance_doc))
    row = SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), kind=SimpleNamespace(value="page_render"),
                          message="Cannot read properties of undefined (reading 'total')",
                          stack="at Orders (app/orders/page.tsx:12:5)", source_file="app/orders/page.tsx",
                          page_route="/orders", dedup_key="k1", occurrence_count=1)
    adapters.from_runtime_exception(row, output_dir=app)
    [e] = events.spooled()
    assert e["kind"] == "runtime.error" and e["node"] == "page_code" and e["release_id"] == 2
    assert e["payload"]["evidence"]["stack"].startswith("at Orders")


def test_usage_blueprint_commits_and_smith_turns_are_mirrored(tmp_path):
    adapters.from_usage_row({"project": "app4", "agent": "data_model:data_model", "kind": "blueprint",
                             "model": "m", "input_tokens": 10, "output_tokens": 5, "est_cost_usd": 0.01})
    adapters.from_blueprint_commit(tmp_path / "app4", version=3, entry={
        "userRequest": "data_model:TASK-1",
        "blueprintDiff": [{"op": "add", "path": "/entities/0/fields/3"}, {"op": "replace", "path": "/pages/1"}]})
    adapters.from_smith_reply(tmp_path / "app4", project_id=None, asked="Build app", meta={"status": "resolved"})
    adapters.from_smith_reply(tmp_path / "app4", project_id=None, asked="The cart shows empty",
                              meta={"status": "resolved"})
    got = events.spooled()
    assert [e["kind"] for e in got] == ["model.call", "blueprint.commit", "smith.turn"]
    assert got[0]["component"] == "data_model" and got[0]["cost_usd"] == 0.01
    assert got[1]["payload"]["sections"] == ["entities", "pages"] and got[1]["payload"]["by"] == "task"
    assert got[2]["payload"]["kind"] == "misread" and got[2]["outcome"] == "accepted"


def test_build_usage_record_reaches_the_stream(tmp_path, monkeypatch):
    from services import build_usage

    monkeypatch.setenv("FORGE_USAGE_LOG", str(tmp_path / "u.jsonl"))
    build_usage.record_usage(project="app5", agent="page_code:ui_engineer", kind="blueprint", model="claude-sonnet-5",
                             usage={"input_tokens": 100, "output_tokens": 50})
    assert "model.call" in _kinds()
