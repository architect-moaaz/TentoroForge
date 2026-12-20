"""A workflow step in a connected system (`actionType: "connector_action"`) sends what Forge tested.

A business system the organisation connected (a CRM, a calendar, a text-message service) offers actions; a step
names the system, one action and its inputs. The projection writes the connector's description into the step — the
request templates, how to sign them, the outputs, the error dictionary — and never a key: the app reads its keys from
this side's `CONN_<CONNECTOR>_<FIELD>` variables. The runtime fills the templates exactly as Forge's own runner does
when it tests the connection, so what Forge proved is what the app sends; that parity is checked here for every
built-in action. The runtime half is `templates/runtime/__tests__/a-connected-system-step-does-what-its-connector-says`.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx
import pytest

from services.blueprint.projection import project_workflows
from services.catalog import workflow_nodes
from services.catalog.connector_steps import prompt_block
from services.connections import connectors as C
from services.connections import runner

RUNTIME = Path(__file__).resolve().parents[2] / "templates" / "runtime"
NODE = shutil.which("node")


def _doc(config: dict) -> dict:
    return {"data": {"entities": []}, "workflows": [{
        "id": "FLOW-001", "name": "Welcome a new contact", "trigger": {"kind": "manual"},
        "steps": [{"key": "add_contact", "name": "Add them to the CRM", "type": "action", "config": config}]}]}


def _node(tmp_path: Path) -> dict:
    [file] = list((tmp_path / "src/lib/workflows/definitions").glob("*.json"))
    nodes = json.loads(file.read_text())["definition"]["nodes"]
    return next(n for n in nodes if n["id"] == "add_contact")


def test_the_step_carries_its_connectors_description_and_no_key(tmp_path):
    project_workflows(_doc({"actionType": "connector_action", "connector": "hubspot", "action": "create_contact",
                            "inputs": {"email": "{{email}}"}}), tmp_path)
    config = _node(tmp_path)["data"]["config"]
    spec = config["connectorSpec"]
    assert spec == json.loads(json.dumps(C.get("hubspot").runtime_spec())), "the catalogue's own description"
    assert spec["envPrefix"] == "CONN_HUBSPOT_" and spec["fields"] == ["access_token"]
    assert set(spec["actions"]["create_contact"]) == {"name", "request", "outputs", "inputs"}
    assert config["inputs"] == {"email": "{{email}}"}
    text = json.dumps(config)
    assert not re.search(r"pat-[a-z0-9]{2}-|sk_(test|live)_|Bearer [A-Za-z0-9]", text), "no key value travels"


def test_a_step_for_a_system_forge_does_not_know_carries_nothing(tmp_path):
    project_workflows(_doc({"actionType": "connector_action", "connector": "nowhere", "action": "x"}), tmp_path)
    assert "connectorSpec" not in _node(tmp_path)["data"]["config"]


def test_the_catalog_says_what_a_connector_step_is_missing():
    catalog = workflow_nodes()
    step = {"key": "s", "type": "action", "config": {"actionType": "connector_action"}}
    assert catalog.step_errors(step) == ["config needs one of: connector", "config needs one of: action"]
    step["config"].update(connector="hubspot", action="create_contact", inputs={})
    assert catalog.step_errors(step) == ["HubSpot “Add a contact” needs email"]
    step["config"]["inputs"] = {"email": "{{email}}", "shoe_size": "9"}
    assert catalog.step_errors(step) == ["HubSpot “Add a contact” has no input shoe_size"]
    step["config"].update(action="delete_everything")
    assert "HubSpot has no action 'delete_everything'" in catalog.step_errors(step)[0]
    step["config"].update(connector="nowhere")
    assert catalog.step_errors(step) == ["there is no connected system 'nowhere'"]


def test_the_systems_an_app_acts_in_are_read_from_either_step_shape():
    doc = {"workflows": [{"steps": [
        {"type": "action", "config": {"actionType": "connector_action", "connector": "twilio"}},
        {"type": "connector_action", "config": {"connector": "hubspot"}},
        {"type": "action", "config": {"actionType": "connector_action", "connector": "twilio"}},
    ]}]}
    assert C.systems_used(doc) == ["twilio", "hubspot"]
    assert [n["need"] for n in C.needs_of(doc) if n["kind"] == C.SYSTEM] == ["system:twilio", "system:hubspot"]


def test_the_step_author_is_told_each_system_and_its_actions():
    block = prompt_block()
    assert '`config.actionType: "connector_action"`' in block
    for c in C.CONNECTORS.values():
        if c.serves == C.SYSTEM and c.actions:
            assert f"- {c.id} ({c.name}):" in block
            for a in c.actions:
                assert f"    {a.id} — " in block


# --------------------------------------------------------------------------- #
# Parity: the runtime builds what Forge's runner builds
# --------------------------------------------------------------------------- #

def _sample(i: C.Input) -> object:
    return {"number": 42, "email": "ada@example.com", "phone": "+971500000000", "datetime": "2026-12-21T15:00:00",
            "date": "2026-12-21", "boolean": True}.get(i.type, f"{i.name} value")


def _cases() -> list[tuple[C.Connector, C.Action, dict, dict]]:
    out = []
    for c in C.CONNECTORS.values():
        keys = {f.name: f"{f.name}-v" for f in c.fields}
        keys.update(instance_url="https://acme.my.test", base_uri="https://demo.docu.test", account_id="acc-1",
                    expires_at="9999999999")
        for a in c.actions:
            # Every input once, and once with the optional ones left empty.
            out.append((c, a, keys, {i.name: _sample(i) for i in a.inputs}))
            out.append((c, a, keys, {i.name: _sample(i) for i in a.inputs if i.required}))
    return out


def _uuidless(text: str) -> str:
    return re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", text)


def _python(c: C.Connector, a: C.Action, keys: dict, inputs: dict) -> dict:
    spec = runner.build(c, a.request, keys, inputs)
    req = httpx.Request(spec["method"], spec["url"], params=spec["params"] or None, headers=spec["headers"],
                        json=spec.get("json"), data=spec.get("data"))
    auth = req.headers.get("authorization")
    if spec["auth"]:
        auth = "Basic " + base64.b64encode(f"{spec['auth'][0]}:{spec['auth'][1]}".encode()).decode()
    return _normal(spec["method"], str(req.url), auth, req.content.decode() or None,
                   "form" if "data" in spec else "json")


def _normal(method: str, url: str, auth: str | None, body: str | None, kind: str) -> dict:
    parts = urlsplit(url)
    if body is None:
        parsed = None
    elif kind == "form":
        parsed = dict(parse_qsl(body))
    else:
        parsed = json.loads(_uuidless(body))
    return {"method": method, "url": f"{parts.scheme}://{parts.netloc}{parts.path}",
            "query": sorted(parse_qsl(parts.query)), "auth": auth, "body": parsed}


@pytest.mark.skipif(NODE is None, reason="node is needed to run the shipped runtime")
def test_every_built_in_action_is_sent_by_the_app_as_forge_sends_it():
    cases = _cases()
    assert len(cases) >= 20, "every built-in business-system action"
    stdin = json.dumps([{"spec": c.runtime_spec(), "action": a.id, "keys": keys, "inputs": inputs}
                        for c, a, keys, inputs in cases])
    run = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings",
                          str(RUNTIME / "__tests__" / "_connector-build.mts")],
                         input=stdin, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    built = json.loads(run.stdout)
    for (c, a, keys, inputs), ts in zip(cases, built):
        kind = "form" if a.request.body_type == "form" else "json"
        app = _normal(ts["method"], ts["url"], ts["headers"].get("Authorization"), ts.get("body"), kind)
        forge = _python(c, a, keys, inputs)
        assert app == forge, f"{c.id}.{a.id} with {sorted(inputs)}"


@pytest.mark.skipif(NODE is None, reason="node is needed to run the shipped runtime")
def test_the_runtime_suite_passes():
    out = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings",
                          str(RUNTIME / "__tests__" / "a-connected-system-step-does-what-its-connector-says.test.mts")],
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stdout[-2000:] + out.stderr[-2000:]
