"""Turning a person's login off or on, resetting their authenticator, or
signing them out everywhere is a `set_account_access` step: the login is the
platform's, which no process writes directly. The author is told how to write
it and is refused a step naming nobody, changing nothing, or saying `active`
in words. The runtime suite `run-invite-tests.sh` runs the shipped handler."""
from __future__ import annotations

import pytest

from services.blueprint.agent_contract import AgentResult, ArtifactProposal, InvalidTrigger, check_workflow_triggers
from services.blueprint.executors import NODE_TASKS
from services.catalog import workflow_nodes
from services.node_config_specs import NODE_CONFIG_SPECS

DOC = {"roles": [{"id": "ROLE-001", "name": "Operations"}],
       "data": {"entities": [{"id": "ENTITY-001", "name": "Staff"}]}}


def _flow(cfg: dict) -> AgentResult:
    return AgentResult(task_id="T", agent="workflow", proposals=[ArtifactProposal(
        section="workflows", natural_key="Deactivate staff", body={"name": "Deactivate staff", "trigger": {"kind": "manual"},
                                                                  "steps": [{"key": "off", "type": "action", "config": cfg}]})])


@pytest.mark.parametrize("cfg", [
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "active": False},
    {"actionType": "set_account_access", "email": "{{workEmail}}", "active": "{{nowActive}}"},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "resetAuthenticator": True},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "endSessions": True},
])
def test_a_person_and_a_change_passes(cfg):
    check_workflow_triggers(_flow(cfg), DOC)


@pytest.mark.parametrize("cfg,said", [
    ({"actionType": "set_account_access", "active": False}, "names the person's `userId` or `email`"),
    ({"actionType": "set_account_access", "userId": "{{p}}"}, "says what changes"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "resetAuthenticator": False}, "says what changes"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "active": "no"}, "is true or false"),
])
def test_a_step_naming_nobody_changing_nothing_or_saying_it_in_words_is_refused(cfg, said):
    with pytest.raises(InvalidTrigger, match=said):
        check_workflow_triggers(_flow(cfg), DOC)


def test_the_step_writer_is_told_how_to_turn_someone_off():
    text = " ".join(str(v) for v in NODE_TASKS.values()).replace("\n", " ")
    assert "`set_account_access`" in text and "`resetAuthenticator: true`" in text


def test_the_step_is_in_the_catalogue_and_needs_no_service_settings():
    assert "set_account_access" in workflow_nodes().action_types
    assert NODE_CONFIG_SPECS["set_account_access"] == []


def test_ending_sessions_also_forgets_the_signed_in_devices():
    """A session minted with a device id is judged by the device list
    (`stillSignedIn`), not by `sessionVersion`; ending sessions must empty the
    list too, or a reset or "end sessions" leaves every such session open."""
    from pathlib import Path
    engine = (Path(__file__).resolve().parents[2] / "templates" / "runtime" / "workflows" / "index.ts").read_text("utf-8")
    step = engine[engine.index('registerActionHandler("set_account_access"'):]
    step = step[: step.index("registerActionHandler(", 10)]
    assert 'if (endSessions && "signedInDevices" in users) set.signedInDevices = [];' in step
    guard = (Path(__file__).resolve().parents[2] / "templates" / "app-foundation" / "src" / "lib" / "sign-in-guard.ts").read_text("utf-8")
    assert "signedInDevices" in guard and "export function stillSignedIn" in guard
