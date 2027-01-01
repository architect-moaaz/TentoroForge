"""THE PERMISSION MATRIX (2027-01-01): which of an app's roles may do which
action on which record kind, process, module and part of a screen — decided
in the Blueprint, edited in App settings → Permissions with no code, and
answered by one projected file (`src/lib/permissions.ts`) that the buttons,
the server routes and the workflows all read.

Until something is decided, who may act is what it always was: worked out
from the pages each role reaches. An old Blueprint projects exactly the
access it did.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
from pathlib import Path

import pytest

from services import app_permissions as P
from services.blueprint import permission_matrix as M
from services.blueprint.projection import (
    entity_access, launch_roles, menu_scopes, project_entity_access, project_workflows, role_routes,
)
from services.blueprint.service import BlueprintService

BACKEND = Path(__file__).resolve().parents[2]
TEMPLATES = BACKEND / "templates"
FOUNDATION = TEMPLATES / "app-foundation"
NODE_TEST = TEMPLATES / "runtime/__tests__/a-step-that-names-an-action-is-asked.test.mts"


def _shop() -> dict:
    """Corner Shop: a clerk takes orders, a manager approves refunds and runs
    the back office (Billing), an admin keeps the shop."""
    return {
        "roles": [
            {"id": "ROLE-001", "name": "Clerk", "description": "Takes orders", "permissions": []},
            {"id": "ROLE-002", "name": "Manager", "description": "Approves refunds", "permissions": []},
            {"id": "ROLE-003", "name": "Admin", "description": "Keeps the shop", "permissions": []},
        ],
        "permissions": [],
        "data": {"entities": [
            {"id": "ENTITY-001", "name": "Order", "table": "orders", "fields": [{"name": "total", "type": "number"}]},
            {"id": "ENTITY-002", "name": "Invoice", "table": "invoices", "fields": [{"name": "amount", "type": "number"}]},
        ]},
        "modules": [
            {"id": "MODULE-001", "name": "Sales", "description": "Orders"},
            {"id": "MODULE-002", "name": "Billing", "description": "Invoices"},
        ],
        "pages": [
            {"id": "PAGE-001", "name": "Orders", "purpose": "Take and refund orders", "route": "/orders", "access": "role_restricted",
             "users": ["ROLE-001", "ROLE-002", "ROLE-003"], "module": "MODULE-001",
             "data": {"primaryEntity": "ENTITY-001"},
             "sections": [{"key": "refunds", "label": "Refunds", "roles": ["ROLE-002", "ROLE-003"]},
                          {"key": "list", "label": "All orders"}]},
            {"id": "PAGE-002", "name": "Invoices", "purpose": "Bill customers", "route": "/invoices", "access": "role_restricted",
             "users": ["ROLE-002", "ROLE-003"], "module": "MODULE-002", "data": {"primaryEntity": "ENTITY-002"}},
        ],
        "workflows": [
            {"id": "FLOW-001", "name": "Refund an order", "launchedFrom": ["PAGE-001"],
             "trigger": {"kind": "manual", "detail": "A manager refunds an order"}, "steps": [
                {"key": "start", "name": "Start", "type": "start", "next": ["refund"]},
                {"key": "refund", "name": "Refund", "type": "action", "entity": "ENTITY-001",
                 "action": "approve", "next": []},
            ]},
        ],
    }


@pytest.fixture
def app(tmp_path: Path) -> Path:
    svc = BlueprintService.create(output_dir=tmp_path, app_id="shop", name="Corner Shop", domain="retail")
    for key, value in _shop().items():
        svc.doc[key] = value
    svc.save()
    # The fixture's ids were written by hand; the registry learns them as an
    # imported app's would, so a new role is not minted over ROLE-001.
    from services.smith.smith import bootstrap
    bootstrap(svc)
    (tmp_path / "app/src/lib").mkdir(parents=True)
    return tmp_path


def _doc(out: Path) -> dict:
    return BlueprintService.load(output_dir=str(out)).doc


# --------------------------------------------------------------------------- #
# The contract
# --------------------------------------------------------------------------- #

def test_the_contract_takes_the_new_fields_and_an_old_blueprint_still_fits(app):
    svc = BlueprintService.load(output_dir=str(app))
    svc.validate()  # the old shape: no decisions, no module roles, no step actions beyond one
    svc.doc["roles"][1]["formerNames"] = ["Supervisor"]
    svc.doc["modules"][1]["roles"] = ["ROLE-002"]
    svc.doc["permissions"] = [{"id": "PERM-001", "name": "Order: export", "subject": "ENTITY-001",
                               "action": "export", "enforced": True}]
    svc.validate()
    svc.save()
    back = _doc(app)
    assert back["roles"][1]["formerNames"] == ["Supervisor"] and back["modules"][1]["roles"] == ["ROLE-002"]
    assert back["permissions"][0]["action"] == "export" and back["permissions"][0]["enforced"] is True
    schema = json.loads((BACKEND / "contracts/blueprint.schema.json").read_text())
    text = json.dumps(schema)
    assert '"enforced"' in text and '"formerNames"' in text


# --------------------------------------------------------------------------- #
# Derived until decided
# --------------------------------------------------------------------------- #

def test_nothing_decided_projects_the_access_the_pages_give():
    doc = _shop()
    plain = copy.deepcopy(doc)
    # An enforced=false permission is a note: it decides nothing.
    doc["permissions"] = [{"id": "PERM-001", "name": "Order: delete", "subject": "ENTITY-001", "action": "delete"}]
    doc["roles"][2]["permissions"] = ["PERM-001"]
    assert entity_access(doc) == entity_access(plain)
    assert launch_roles(doc) == launch_roles(plain)
    assert role_routes(doc) == role_routes(plain)
    assert menu_scopes(doc) == menu_scopes(plain)


def test_a_decision_is_the_complete_list_of_who_may():
    doc = _shop()
    doc["permissions"] = [
        {"id": "PERM-001", "name": "Order: delete", "subject": "ENTITY-001", "action": "delete", "enforced": True},
        {"id": "PERM-002", "name": "Order: approve", "subject": "ENTITY-001", "action": "approve", "enforced": True},
    ]
    doc["roles"][2]["permissions"] = ["PERM-001", "PERM-002"]
    doc["roles"][1]["permissions"] = ["PERM-002"]
    access = entity_access(doc)["orders"]
    assert access["delete"] == ["Admin"]
    assert sorted(access["read"]) == ["Admin", "Clerk", "Manager"]  # not decided: from the pages
    matrix = M.permission_matrix(doc)
    order = next(s for s in matrix["subjects"] if s["kind"] == "entity" and s["id"] == "ENTITY-001")
    assert order["actions"]["approve"] == ["Admin", "Manager"] and set(order["decided"]) == {"delete", "approve"}
    # The process whose step approves is offered only to who may approve.
    assert M.launcher_guards(doc, doc["workflows"][0]) == [("approve", "orders")]


def test_a_module_a_role_cannot_see_leaves_its_menu_and_its_pages_answer_403():
    doc = _shop()
    doc["modules"][1]["roles"] = ["ROLE-003"]  # Billing: the admin only
    # The middleware refuses its pages to everyone else (403)…
    assert {r["route"]: r["roles"] for r in role_routes(doc)}["/invoices"] == ["Admin"]
    # …and the rail lists them for the admin alone. Sales, for everyone, is unchanged.
    roles, _audience = menu_scopes(doc)
    assert roles["PAGE-002"] == ["Admin"]
    assert roles["PAGE-001"] == ["Admin", "Clerk", "Manager"]
    # A module for roles that cannot open any of its pages never empties a gate.
    doc["modules"][1]["roles"] = ["ROLE-001"]
    assert {r["route"]: r["roles"] for r in role_routes(doc)}["/invoices"]


def test_the_step_guard_rides_on_the_workflow_node(tmp_path):
    doc = _shop()
    project_workflows(doc, str(tmp_path))
    wf = json.loads((tmp_path / "src/lib/workflows/definitions/refund-an-order.json").read_text())
    nodes = (wf.get("definition") or wf)["nodes"]
    guards = {n["data"]["label"]: (n["data"].get("config") or {}).get("guard") for n in nodes}
    assert guards["Refund"] == {"action": "approve", "subject": "orders"}
    assert guards["Start"] is None


# --------------------------------------------------------------------------- #
# The projected matrix, run as shipped
# --------------------------------------------------------------------------- #

def test_permissions_ts_is_projected_beside_entity_access(tmp_path):
    out = project_entity_access(_shop(), str(tmp_path))
    assert "src/lib/permissions.ts" in out["files"] and "src/lib/entity-access.ts" in out["files"]
    text = (tmp_path / "src/lib/permissions.ts").read_text()
    for name in ("export function can(", "export function canSee(", "export function mayRun(", "export function roleOf("):
        assert name in text
    assert "Generated from the Living Blueprint" in text


def test_can_and_the_step_guards_answer_as_decided(tmp_path):
    doc = _shop()
    doc["permissions"] = [{"id": "PERM-001", "name": "Order: approve", "subject": "ENTITY-001", "action": "approve",
                           "enforced": True}]
    doc["roles"][1]["permissions"] = ["PERM-001"]
    doc["roles"][1]["formerNames"] = ["Supervisor"]
    doc["modules"][1]["roles"] = ["ROLE-002", "ROLE-003"]
    M.project_permissions(doc, str(tmp_path))
    run = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(NODE_TEST)],
                         capture_output=True, text=True,
                         env={**os.environ, "PERMISSIONS_TS": str(tmp_path / "src/lib/permissions.ts")})
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]


# --------------------------------------------------------------------------- #
# Enforcement in the shipped route text
# --------------------------------------------------------------------------- #

def test_the_data_route_refuses_each_operation_on_its_own():
    route = (TEMPLATES / "data-api-route.ts").read_text()
    assert 'import { roleOf } from "@/lib/permissions"' in route
    for op in ("read", "create", "update", "delete"):
        assert f'deniedFor(entity, session as any, "{op}")' in route
    # A decided operation is asked by itself; an undecided one falls back to read/write.
    assert 'access[op] ?? (op === "read" ? access.read : access.write)' in route
    assert route.count('{ error: "Forbidden" }') >= 1


def test_the_workflow_routes_and_engine_ask_before_a_guarded_step_runs():
    from services import runtime_injector
    text = Path(runtime_injector.__file__).read_text()
    assert 'import { refusalAhead } from "@/lib/workflows/guards"' in text
    assert "refusalAhead(" in text and 'code: "FORBIDDEN"' in text
    engine = (TEMPLATES / "runtime/workflows/engine.ts").read_text()
    assert "guardRefusal(" in engine and "forbidden: true" in engine


def test_buttons_a_role_cannot_use_are_not_drawn():
    client = (FOUNDATION / "src/sdk/client.tsx").read_text()
    assert "export function useCan(" in client and "export function Can(" in client
    assert client.count("useCan().mayRun(") >= 2  # WorkflowButton and WorkflowForm
    page = (FOUNDATION / "src/lib/schema-page.tsx").read_text()
    assert "forThisRole(page, user)" in page
    server = (FOUNDATION / "src/sdk/server.ts").read_text()
    assert "export async function can(" in server and "export async function canSee(" in server


def test_an_app_without_a_matrix_gets_an_open_one(tmp_path):
    from services.runtime_injector import ensure_permissions_module
    ensure_permissions_module(tmp_path)
    text = (tmp_path / "src/lib/permissions.ts").read_text()
    assert "export function can(" in text and "export function mayRun(" in text
    (tmp_path / "src/lib/permissions.ts").write_text("// projected", "utf-8")
    ensure_permissions_module(tmp_path)
    assert (tmp_path / "src/lib/permissions.ts").read_text() == "// projected"


# --------------------------------------------------------------------------- #
# App settings → Permissions
# --------------------------------------------------------------------------- #

def test_the_view_shows_roles_and_every_row(app):
    v = P.view(app)
    assert [r["name"] for r in v["roles"]] == ["Clerk", "Manager", "Admin"]
    assert next(r for r in v["roles"] if r["name"] == "Admin")["admin"] is True
    order = next(s for s in v["records"] if s["id"] == "ENTITY-001")
    assert {a["action"] for a in order["actions"]} >= {"read", "create", "update", "delete", "approve"}
    assert any(s["id"] == "FLOW-001" for s in v["processes"])
    assert {s["id"] for s in v["modules"]} == {"MODULE-001", "MODULE-002"}
    assert any(s["label"].startswith("Refunds") or s["label"] == "Refunds" for s in v["sections"])


def test_a_saved_cell_is_a_version_and_reaches_the_app(app):
    order = next(s for s in P.view(app)["records"] if s["id"] == "ENTITY-001")
    out = P.save(app, cells=[{"subject": order["subject"], "action": "delete", "roles": ["Admin"]}])
    assert out["version"] >= 1 and "Admin" in out["said"]
    doc = _doc(app)
    perm = next(p for p in doc["permissions"] if p.get("enforced") and p["action"] == "delete")
    assert perm["subject"] == "ENTITY-001"
    assert [r["name"] for r in doc["roles"] if perm["id"] in (r.get("permissions") or [])] == ["Admin"]
    assert '"delete": [\n      "Admin"\n    ]' in (app / "app/src/lib/entity-access.ts").read_text()
    assert (app / "app/src/lib/permissions.ts").is_file()
    row = next(a for a in next(s for s in out["records"] if s["id"] == "ENTITY-001")["actions"] if a["action"] == "delete")
    assert row["allowed"] == ["Admin"] and row["decided"] is True
    # Handed back to the pages: the decision is a note again, the access derived.
    back = P.save(app, cells=[{"subject": order["subject"], "action": "delete", "reset": True}])
    row = next(a for a in next(s for s in back["records"] if s["id"] == "ENTITY-001")["actions"] if a["action"] == "delete")
    assert row["decided"] is False and "Clerk" in row["allowed"]


def test_a_module_and_a_section_are_shown_to_the_roles_ticked(app):
    v = P.view(app)
    billing = next(s for s in v["modules"] if s["id"] == "MODULE-002")
    P.save(app, cells=[{"subject": billing["subject"], "action": "view", "roles": ["Admin"]}])
    assert next(m for m in _doc(app)["modules"] if m["id"] == "MODULE-002")["roles"] == ["ROLE-003"]
    refunds = next(s for s in v["sections"] if "Refunds" in s["label"])
    P.save(app, cells=[{"subject": refunds["subject"], "action": "view", "roles": ["Clerk", "Manager", "Admin"]}])
    page = next(p for p in _doc(app)["pages"] if p["id"] == "PAGE-001")
    assert next(s for s in page["sections"] if s["key"] == "refunds")["roles"] == []  # every role
    with pytest.raises(P.PermissionsRefused, match="at least one role"):
        P.save(app, cells=[{"subject": billing["subject"], "action": "view", "roles": []}])


def test_roles_are_added_renamed_and_deleted(app):
    roles = [{"id": "ROLE-001", "name": "Cashier"}, {"id": "ROLE-002", "name": "Manager"},
             {"id": "ROLE-003", "name": "Admin"}, {"name": "Auditor"}]
    out = P.save(app, roles=roles)
    assert [r["name"] for r in out["roles"]] == ["Cashier", "Manager", "Admin", "Auditor"]
    doc = _doc(app)
    clerk = next(r for r in doc["roles"] if r["id"] == "ROLE-001")
    assert clerk["name"] == "Cashier" and clerk["formerNames"] == ["Clerk"]
    auditor = next(r for r in doc["roles"] if r["name"] == "Auditor")
    # Deleting a role takes it off every page, section and module it was on.
    keep = [{"id": r["id"], "name": r["name"]} for r in out["roles"] if r["name"] != "Manager"]
    P.save(app, roles=keep)
    doc = _doc(app)
    assert next(r for r in doc["roles"] if r["id"] == "ROLE-002")["status"] == "DEPRECATED"
    assert all("ROLE-002" not in (p.get("users") or []) for p in doc["pages"])
    assert all("ROLE-002" not in (s.get("roles") or []) for p in doc["pages"] for s in p.get("sections") or [])
    assert auditor["id"].startswith("ROLE-")


def test_the_last_admin_the_signup_role_and_bad_names_are_refused(app):
    with pytest.raises(P.PermissionsRefused, match="last administrator"):
        P.save(app, roles=[{"id": "ROLE-001", "name": "Clerk"}, {"id": "ROLE-002", "name": "Manager"}])
    with pytest.raises(P.PermissionsRefused, match="at least one role"):
        P.save(app, roles=[])
    with pytest.raises(P.PermissionsRefused, match="Two roles"):
        P.save(app, roles=[{"id": "ROLE-001", "name": "Clerk"}, {"id": "ROLE-002", "name": "clerk"},
                           {"id": "ROLE-003", "name": "Admin"}])
    svc = BlueprintService.load(output_dir=str(app))
    svc.doc.setdefault("security", {})["signupRole"] = "ROLE-001"
    svc.save()
    with pytest.raises(P.PermissionsRefused, match="sign up"):
        P.save(app, roles=[{"id": "ROLE-002", "name": "Manager"}, {"id": "ROLE-003", "name": "Admin"}])
    with pytest.raises(P.PermissionsRefused, match="not a role"):
        order = next(s for s in P.view(app)["records"] if s["id"] == "ENTITY-001")
        P.save(app, cells=[{"subject": order["subject"], "action": "delete", "roles": ["Nobody"]}])


def test_nothing_changed_is_no_version(app):
    before = BlueprintService.load(output_dir=str(app)).versions()
    out = P.save(app, cells=[])
    assert out["said"] == "Nothing changed." and BlueprintService.load(output_dir=str(app)).versions() == before


def test_an_app_brought_current_before_its_projection_still_builds(tmp_path):
    """Sign-in, the SDK and the engine import the matrix; an engine refresh
    that reaches an app before its next projection writes the empty one, and
    never replaces the app's own."""
    from services.blueprint.assembly import PROJECTED_PATHS
    from services.smith.sync_app import refresh_engine
    assert "src/lib/permissions.ts" in PROJECTED_PATHS
    (tmp_path / "src").mkdir()
    refresh_engine(tmp_path, None, complete=False)
    text = (tmp_path / "src/lib/permissions.ts").read_text()
    assert "export function can(" in text
    (tmp_path / "src/lib/permissions.ts").write_text("// the app's own", "utf-8")
    refresh_engine(tmp_path, None, complete=False)
    assert (tmp_path / "src/lib/permissions.ts").read_text() == "// the app's own"
