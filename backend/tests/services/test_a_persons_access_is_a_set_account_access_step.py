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
       "data": {"entities": [{"id": "ENTITY-001", "name": "Staff"}]},
       "pages": [{"id": "PAGE-001", "name": "Staff admin", "access": "role_restricted", "users": ["ROLE-001"]},
                 {"id": "PAGE-002", "name": "Dashboard", "access": "authenticated", "users": ["ROLE-001"]},
                 {"id": "PAGE-003", "name": "Home", "access": "public"}]}


def _flow(cfg: dict, *, launched_from: list[str] | None = None, trigger: str = "manual") -> AgentResult:
    body = {"name": "Deactivate staff", "trigger": {"kind": trigger, **({"cron": "0 * * * *"} if trigger == "schedule" else {})},
            "steps": [{"key": "off", "type": "action", "config": cfg}]}
    if launched_from is not None:
        body["launchedFrom"] = launched_from
    return AgentResult(task_id="T", agent="workflow", proposals=[ArtifactProposal(
        section="workflows", natural_key="Deactivate staff", body=body)])


@pytest.mark.parametrize("cfg", [
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "active": False},
    {"actionType": "set_account_access", "email": "{{workEmail}}", "active": "{{nowActive}}"},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "resetAuthenticator": True},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "endSessions": True},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "active": False, "allowedRoles": ["Operations"]},
    {"actionType": "set_account_access", "userId": "{{person.userId}}", "active": False, "allowedRoles": ["Operations"],
     "targetRoles": ["Operations"]},
])
def test_a_person_and_a_change_passes(cfg):
    check_workflow_triggers(_flow(cfg, launched_from=["PAGE-001"]), DOC)


@pytest.mark.parametrize("cfg,said", [
    ({"actionType": "set_account_access", "active": False}, "names the person's `userId` or `email`"),
    ({"actionType": "set_account_access", "userId": "{{p}}"}, "says what changes"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "resetAuthenticator": False}, "says what changes"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "active": "no"}, "is true or false"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "active": False, "allowedRoles": ["ROLE-001"]}, "declared roles' names"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "active": False, "allowedRoles": []}, "declared roles' names"),
    ({"actionType": "set_account_access", "userId": "{{p}}", "active": False, "targetRoles": ["Nobody"]}, "`targetRoles` lists declared roles"),
])
def test_a_step_naming_nobody_changing_nothing_or_saying_it_in_words_is_refused(cfg, said):
    with pytest.raises(InvalidTrigger, match=said):
        check_workflow_triggers(_flow(cfg, launched_from=["PAGE-001"]), DOC)


RESET = {"actionType": "set_account_access", "userId": "{{person.userId}}", "resetAuthenticator": True}


@pytest.mark.parametrize("launched_from", [None, [], ["PAGE-002"], ["PAGE-003"], ["PAGE-001", "PAGE-002"]])
def test_a_step_nobody_names_who_may_run_is_refused(launched_from):
    """MED 3 (r19 review): no restricted launch pages and no allowedRoles is
    anyone signed in resetting anyone's authenticator."""
    with pytest.raises(InvalidTrigger, match="names who may run it"):
        check_workflow_triggers(_flow(RESET, launched_from=launched_from), DOC)


@pytest.mark.parametrize("cfg,launched_from,trigger", [
    (RESET, ["PAGE-001"], "manual"),                                    # launched only from a restricted page
    ({**RESET, "allowedRoles": ["Operations"]}, None, "manual"),       # or names who may
    (RESET, None, "schedule"),                                          # or runs as the application
])
def test_a_step_with_who_may_run_it_passes(cfg, launched_from, trigger):
    check_workflow_triggers(_flow(cfg, launched_from=launched_from, trigger=trigger), DOC)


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


def test_the_catalogue_and_the_writer_say_it_sits_behind_launch_roles():
    from services.catalog import WORKFLOW_NODE_CATALOG_PATH
    text = WORKFLOW_NODE_CATALOG_PATH.read_text("utf-8")
    assert "Put it behind launch roles" in text and "allowedRoles" in text
    prompt = " ".join(str(v) for v in NODE_TASKS.values()).replace("\n", " ")
    assert "`allowedRoles`" in prompt and "launch roles" in prompt


def test_the_runtime_asks_for_launch_roles_or_allowed_roles():
    from pathlib import Path
    engine = (Path(__file__).resolve().parents[2] / "templates" / "runtime" / "workflows" / "index.ts").read_text("utf-8")
    step = engine[engine.index('registerActionHandler("set_account_access"'):]
    step = step[: step.index("registerActionHandler(", 10)]
    # every person who pushed the run: who it runs as, who started it, whose event resumed it
    assert "const principals = _principalsOf(ctx);" in step and "for (const p of principals)" in step
    assert "this step changes only" in step and "tenancy.isPlatformRole" in step and "membershipsOf(id)" in step
    # round 5: launch roles cover the target when nothing else names whom; roles are what people are in the org
    assert "const covers = targetRoles.length ? targetRoles : allowedRoles.length ? allowedRoles : (launch ?? []);" in step
    assert "p.role = r?.role != null ? String(r.role) : null;" in step, "the actor's role is the one resolved for their org"
    assert "targetRole = member.role || null;" in step, "the target's role is their membership's in that org"
    assert "if ((ctx.variables as any)?.__anonymousCaller)" in step, "a signed-out caller's mark refuses whoever the run continues as"
    helper = engine[engine.index("async function _launchRoles"):][:900]
    principals = engine[engine.index("function _principalsOf"):][:1400]
    assert '(ctx as any).user' in principals and "__user" in principals and "__resumedBy" in principals
    assert 'import("./launch-roles")' in helper and '!roles.includes("*") && !roles.includes("@signed-in")' in helper


def test_the_step_holds_its_own_line_on_who_runs_it():
    """MED 7 (r19 review): a workflow with no launch roles admits anybody, so
    the step refuses a run nobody signed in started (`__anonymousCaller`, which
    only the HTTP routes set), reads the actor from `ctx.user` alone, and holds
    a signed-in actor to `allowedRoles`. Run in run-invite-tests.sh."""
    from pathlib import Path
    engine = (Path(__file__).resolve().parents[2] / "templates" / "runtime" / "workflows" / "index.ts").read_text("utf-8")
    step = engine[engine.index('registerActionHandler("set_account_access"'):]
    step = step[: step.index("registerActionHandler(", 10)]
    assert "const principals = _principalsOf(ctx);" in step
    assert "allowedRoles.includes(p.role" in step


def test_a_refused_access_change_fails_the_run_even_inside_a_loop():
    """DITANS FLOW-648 (a for_each with a set_account_access step) reported
    "completed" with its access changes refused: the loop collected the error
    and went on. A refusal (`refusedAccess`) now fails the run, as a business
    rule's refusal does; "changed nothing" is still an ordinary outcome
    (behaviour: run-invite-tests.sh)."""
    from pathlib import Path
    runtime = Path(__file__).resolve().parents[2] / "templates" / "runtime" / "workflows"
    engine = (runtime / "engine.ts").read_text("utf-8")
    assert "(actionOutput as { refusedAccess?: unknown }).refusedAccess === true" in engine
    assert "{ refused: true });" in engine.split("refusedAccess === true")[1][:400]
    index = (runtime / "index.ts").read_text("utf-8")
    loop = index[index.index('registerActionHandler("for_each"'):]
    loop = loop[: loop.index("registerActionHandler(", 10)]
    assert "(out as any).refusedAccess === true" in loop and "refusedAccess: true" in loop
    step = index[index.index('registerActionHandler("set_account_access"'):]
    step = step[: step.index("registerActionHandler(", 10)]
    assert "refusedAccess: true" in step and 'return fail(`there is no login for' in step
