"""The strongest check that needs no paid model: run the REAL executor and orchestrator for every
model-driven node with a recording stand-in for the model, and look at what the model was sent.

The skill text must be in the call of the agent it is routed to and in no other agent's call."""
from __future__ import annotations

import json

import pytest

from services import skill_library as lib
from services import skills as sk
from services.blueprint.executors import make_executor
from services.blueprint.orchestrator import DAG, run
from services.blueprint.service import BlueprintService

PICKS = ["frontend-design", "copywriting", "sql-queries", "stripe-integration", "expo-router", "user-stories",
         "react-expert", "stride-analysis-patterns", "ads", "competitor-profiling", "pricing", "site-architecture"]


@pytest.fixture()
def svc(tmp_path):
    s = BlueprintService.create(output_dir=tmp_path, app_id="a", name="Recruitment", domain="ATS")
    s.doc["data"] = {"entities": [{"id": "ENTITY-001", "name": "Candidate", "table": "candidates",
                                   "status": "VERIFIED"}]}
    s.doc["designSystem"] = {"visualPersonality": "calm"}
    (tmp_path / ".forge").mkdir(exist_ok=True)
    sk.write_org_snapshot(tmp_path, [], [])
    for slug in PICKS:
        sk.turn_on(tmp_path, lib.library()[slug])
    return s


def _marker(slug):
    return f"## Skill: {lib.library()[slug].name}"


NODES = [n for n, spec in DAG.items()
         if spec.kind == "agent" and spec.agent not in sk.READS_NONE and n not in ("page_code", "component_kit",
                                                                                   "ui_direction", "native_code")]


@pytest.mark.parametrize("node", NODES)
def test_the_model_is_sent_the_skills_of_the_agent_that_owns_the_node(svc, node):
    sent: list[str] = []

    def model(*, system, user, schema, **_k):
        sent.append(system + user)
        return json.dumps({"proposals": [], "confidence": 0.9, "assumptions": [], "issues": [],
                           "change_requests": []})

    agent = DAG[node].agent
    with sk.bound(svc.output_dir):
        try:
            run(svc, make_executor(svc, model), plan=[node])
        except Exception:  # noqa: BLE001 — a node whose inputs are missing may refuse; only the prompts matter
            pass
    if not sent:
        pytest.skip(f"{node} makes no model call on an empty blueprint")
    for text in sent:
        got = {s for s in PICKS if _marker(s) in text}
        want = {s for s in PICKS if agent in lib.library()[s].agents}
        assert got == want, f"{node} ({agent}): sent {sorted(got)}, routed {sorted(want)}"
