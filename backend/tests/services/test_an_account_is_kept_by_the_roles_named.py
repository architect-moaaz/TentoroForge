"""People's accounts are kept by the roles the application names.

The Blueprint says who keeps other people's accounts (`security.accountKeepers`);
a role anyone can take at signup is refused there when the Blueprint is saved,
with the reason. The app carries the answer in `account.ts` (`ACCOUNT_KEEPERS`,
null when the Blueprint does not say) and the SHIPPED data route asks it before
an account is made, changed where it decides access, or removed —
templates/runtime/__tests__/an-account-is-kept-by-the-roles-named.test.mts.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from services.blueprint import account_model as A
from services.blueprint.service import BlueprintInvalid, BlueprintService

BACKEND = Path(__file__).resolve().parents[2]
RUNTIME = BACKEND / "templates" / "runtime"


def _roles(doc: dict) -> dict:
    doc["roles"] = [
        {"id": "ROLE-001", "name": "Member", "description": "Signs up", "permissions": []},
        {"id": "ROLE-002", "name": "Admin", "description": "Runs the place", "permissions": []},
    ]
    doc.setdefault("security", {})["signupRole"] = "ROLE-001"
    return doc


def test_a_keeper_anyone_can_become_by_signing_up_is_refused_at_save(tmp_path):
    svc = BlueprintService.create(output_dir=tmp_path, app_id="club", name="Club", domain="membership")
    _roles(svc.doc)
    svc.doc["security"]["accountKeepers"] = ["ROLE-002"]
    svc.validate()                                            # a role that is only given: fine
    svc.doc["security"]["accountKeepers"] = ["ROLE-001"]
    with pytest.raises(BlueprintInvalid) as exc:
        svc.validate()
    assert "Member" in str(exc.value) and "signup" in str(exc.value)
    svc.doc["security"]["accountKeepers"] = ["ROLE-999"]
    with pytest.raises(BlueprintInvalid) as exc:
        svc.validate()
    assert "ROLE-999" in str(exc.value)


def test_the_app_carries_the_keepers_by_name_and_null_when_unsaid(tmp_path):
    doc = _roles({})
    assert A.account_keepers(doc) is None
    doc["security"]["accountKeepers"] = []
    assert A.account_keepers(doc) == []
    doc["security"]["accountKeepers"] = ["ROLE-002", "ROLE-001"]
    assert A.account_keepers(doc) == ["Admin"], "a signup role never reaches the app as a keeper"
    A.project_account(doc, tmp_path)
    text = next(tmp_path.rglob("account.ts")).read_text()
    assert re.search(r'export const ACCOUNT_KEEPERS: string\[\] \| null = \["Admin"\];', text)


def test_the_security_step_is_asked_who_keeps_accounts():
    from services.blueprint.executors import NODE_TASKS
    text = NODE_TASKS["security"]
    assert "`accountKeepers`" in text and "never a role a person" in text


def test_the_data_route_asks_before_an_account_is_written():
    route = (BACKEND / "templates" / "data-api-route.ts").read_text()
    for op in ('accountRefusal(entity, "create"', 'accountRefusal(entity, "update"', 'accountRefusal(entity, "delete"'):
        assert op in route
    assert 'if (!access) return op !== "read" && isAccounts(entity);' in route


@pytest.mark.skipif(shutil.which("node") is None, reason="node is needed to run the shipped code")
def test_the_shipped_route_keeps_accounts_under_node():
    run = subprocess.run(["node", "--experimental-strip-types", "--no-warnings",
                          str(RUNTIME / "__tests__" / "an-account-is-kept-by-the-roles-named.test.mts")],
                         capture_output=True, text=True, timeout=120)
    if "unknown option" in run.stderr or "bad option" in run.stderr:
        pytest.skip("this node cannot strip types")
    assert run.returncode == 0, run.stdout[-3000:] + run.stderr[-2000:]


def _older_app(tmp_path: Path) -> Path:
    """An app made before the route asked who keeps accounts: a data route and an engine, and none of
    ownership-roles.ts, ownership-rules.ts, account.ts or permissions.ts."""
    import json
    out = tmp_path / "out"
    lib = out / "app" / "src" / "lib"
    lib.mkdir(parents=True)
    (out / "app" / "package.json").write_text('{"name":"older"}')
    route = out / "app" / "src" / "app" / "api" / "data" / "[...path]" / "route.ts"
    route.parent.mkdir(parents=True)
    route.write_text("// the route it was built with\n")
    (lib / "data-engine.ts").write_text("// the engine it was built with\n")
    (out / ".forge" / "blueprint").mkdir(parents=True)
    (out / ".forge" / "blueprint" / "current.json").write_text(json.dumps(
        {"application": {"name": "Older"}, "security": {"authentication": "none"}}))
    return out


def _imports_resolve(app: Path) -> list[str]:
    """Every `@/lib/...` the written data route imports, missing from the app."""
    route = (app / "src/app/api/data/[...path]/route.ts").read_text()
    wanted = sorted(set(re.findall(r'from "@/lib/([\w/-]+)"', route)))
    return [w for w in wanted if not any((app / "src/lib" / f"{w}{ext}").is_file() for ext in (".ts", ".tsx", "/index.ts"))]


def test_a_publish_of_an_older_app_writes_what_the_route_imports_before_the_build(tmp_path):
    from services.deploy.vercel_provider import _refresh_platform_files
    out = _older_app(tmp_path)
    app = out / "app"
    _refresh_platform_files(app)
    route = (app / "src/app/api/data/[...path]/route.ts").read_text()
    assert "accountRefusal" in route, "the publish wrote the new route"
    for rel in ("ownership-roles.ts", "ownership-rules.ts", "account.ts", "permissions.ts"):
        assert (app / "src/lib" / rel).is_file(), f"{rel} is written with it"
    assert "export function accountWriteRefusal" in (app / "src/lib/ownership-roles.ts").read_text()
    assert "ACCOUNT_KEEPERS" in (app / "src/lib/account.ts").read_text()
    missing = [m for m in _imports_resolve(app) if m not in ("api-keys", "append-only-entities", "server-written",
                                                             "error_reporter", "entity-access", "data-engine")]
    assert not missing, f"the route imports modules the app does not have: {missing}"


def test_an_app_s_own_modules_are_never_overwritten(tmp_path):
    from services.runtime_injector import ensure_data_route_imports
    out = _older_app(tmp_path)
    lib = out / "app" / "src" / "lib"
    (lib / "account.ts").write_text("export const SIGNUP_ROLE = \"Member\";\n")
    (lib / "ownership-rules.ts").write_text("// the app's own rules\n")
    written = ensure_data_route_imports(out / "app")
    assert written == ["src/lib/ownership-roles.ts"]
    assert (lib / "account.ts").read_text() == "export const SIGNUP_ROLE = \"Member\";\n"
    assert (lib / "ownership-rules.ts").read_text() == "// the app's own rules\n"
