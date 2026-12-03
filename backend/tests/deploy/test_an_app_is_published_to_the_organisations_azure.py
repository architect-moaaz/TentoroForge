"""An organisation that set its Azure keys publishes its apps into its own
subscription (Container Apps + Azure Database for PostgreSQL); one that set
none publishes to Vercel as before; one that set some is refused by name of
what is missing (2026-12-02).

Azure itself is faked here: `FakeAzure` stands in for `AzureClient` in the
publish, and the client is driven over `httpx.MockTransport`. What was proven
against a real PostgreSQL 16 by hand (the app's own login owning its database,
pgvector in `forge_ext`) is the job script's, not these tests'."""
from __future__ import annotations

import gzip
import io
import json
import tarfile
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, text

from models.deployment import Deployment
from services.deploy import azure_config as ac
from services.deploy import azure_provider as ap
from services.deploy.azure_client import AzureClient, AzureError
from services.deploy.provider import DeploySnapshot

FULL = {"AZURE_TENANT_ID": "tenant", "AZURE_CLIENT_ID": "client", "AZURE_CLIENT_SECRET": "secret",
        "AZURE_SUBSCRIPTION_ID": "sub-1", "AZURE_RESOURCE_GROUP": "rg-apps", "AZURE_LOCATION": "West Europe"}


def _config(**over: str) -> ac.AzureConfig:
    return ac.from_values({**FULL, **over})


# ── which host ────────────────────────────────────────────────────────────


def test_no_azure_key_means_vercel_and_a_full_set_means_azure():
    assert ac.from_values({}) is None
    cfg = _config()
    assert (cfg.location, cfg.resource_group, cfg.subscription_id) == ("westeurope", "rg-apps", "sub-1")


def test_a_partial_azure_setup_is_refused_by_name_and_never_sent_to_vercel():
    with pytest.raises(ac.AzureIncomplete) as err:
        ac.from_values({"AZURE_TENANT_ID": "t", "AZURE_CLIENT_ID": "c"})
    assert "Client secret" in str(err.value) and "Resource group" in str(err.value)
    assert "never to Vercel" in str(err.value)
    with pytest.raises(ac.AzureIncomplete) as err:
        ac.from_values({**FULL, "AZURE_POSTGRES_SERVER": "pg-existing"})
    assert err.value.missing == ["AZURE_POSTGRES_ADMIN_USER", "AZURE_POSTGRES_ADMIN_PASSWORD"]


def test_the_azure_keys_never_reach_an_app():
    from services.node_config_specs import platform_only_keys
    assert set(ac.KEYS) <= platform_only_keys()


# ── names and what is built ───────────────────────────────────────────────


@pytest.mark.parametrize("slug", ["kkb5mzo3", "a-very-long-project-short-id-name-that-goes-on", "Ünïcode Name!"])
@pytest.mark.parametrize("side", ["production", "test"])
def test_every_name_is_one_azure_accepts(slug, side):
    import re
    n = ap.names(_config(), slug, side)
    for key in ("app", "job"):
        assert len(n[key]) <= 32 and re.fullmatch(r"[a-z][a-z0-9-]*[a-z0-9]", n[key]), n[key]
    assert re.fullmatch(r"[a-z0-9]{5,50}", n["registry"])
    assert re.fullmatch(r"[a-z][a-z0-9-]{2,62}", n["server"])
    assert len(n["database"]) <= 63 and re.fullmatch(r"[a-z0-9_]+", n["database"])
    assert n["app"].endswith("-test") == (side == "test")


def test_two_long_names_that_share_a_start_stay_two():
    a = ap.names(_config(), "acme-customer-portal-north", "production")["app"]
    b = ap.names(_config(), "acme-customer-portal-south", "production")["app"]
    assert a != b


def test_the_database_step_is_the_vercel_builds_chain_after_the_owner_is_set():
    from services.blueprint.schema_push import PUBLISH_CHAIN
    script = ap.db_script()
    lines = [l for l in script.splitlines() if l and not l.startswith("#")]
    assert lines[0] == "set -e" and f'node "$HERE/{ap.DB_ADMIN}"' in lines[:3]     # beside the script, wherever it is
    assert "FORGE_KEEP_DB_STATE=1" in script                                    # a database that held the app keeps it
    assert "unset FORGE_ADMIN_DATABASE_URL FORGE_DB_PASSWORD" in script
    assert script.index("reset-schema.ts") < script.index("prepare-schema.ts")
    for cmd in PUBLISH_CHAIN:
        assert " ".join(cmd[1:]) in script


def test_only_public_settings_are_written_into_the_build():
    out = ap.public_env({"NEXT_PUBLIC_APP_URL": "https://x", "DATABASE_URL": "postgres://secret",
                         "NEXTAUTH_SECRET": "s", "NEXT_PUBLIC_EMPTY": ""})
    assert out == 'NEXT_PUBLIC_APP_URL="https://x"\n'


def test_the_source_carries_the_platforms_files_and_no_local_secrets():
    files = [{"file": "package.json", "raw": b"{}"}, {"file": "src/page.tsx", "raw": b"x"}]
    archive = ap.pack(files, ap.platform_files({"NEXT_PUBLIC_A": "1", "NEXTAUTH_SECRET": "no"}))
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(archive))) as tar:
        names = tar.getnames()
        env = tar.extractfile(".env.production").read().decode()
        mode = tar.getmember(ap.DB_SCRIPT).mode
    assert {"package.json", "src/page.tsx", ap.DOCKERFILE, ap.DB_SCRIPT, ap.DB_ADMIN, ".dockerignore"} <= set(names)
    assert "NEXTAUTH_SECRET" not in env and mode & 0o111
    assert ".env.local" in ap.platform_files({})[".dockerignore"].decode()


def test_the_app_holds_its_settings_as_secrets_and_runs_as_one_always_on_process():
    reg = {"login_server": "r.azurecr.io", "username": "r", "password": "pw"}
    body = ap.app_body(_config(), "/env/id", "r.azurecr.io/app:1", reg, {"DATABASE_URL": "postgres://a", "EMPTY": ""})
    props = body["properties"]
    container = props["template"]["containers"][0]
    assert all("value" not in e for e in container["env"])
    assert {"name": "DATABASE_URL", "secretRef": "database-url"} in container["env"]
    assert not any(e["name"] == "EMPTY" for e in container["env"])
    assert props["template"]["scale"] == {"minReplicas": 1, "maxReplicas": 1}
    assert props["configuration"]["ingress"]["targetPort"] == 3000


# ── the publish, against a fake Azure ─────────────────────────────────────


class FakeAzure:
    def __init__(self, *, server_exists: bool = False, build: str = "Succeeded", job: str = "Succeeded",
                 db_exists: bool = False):
        self.calls: list[tuple] = []
        self.server_exists, self.build, self.job, self.db_exists = server_exists, build, job, db_exists
        self.app_env: dict[str, str] = {}
        self.job_env: dict[str, str] = {}
        self.archive = b""

    async def _sleep(self, _s):
        return None

    async def ensure_resource_group(self):
        self.calls.append(("rg",))

    async def ensure_workspace(self, name):
        self.calls.append(("workspace", name))
        return {"id": "ws", "customer_id": "cust", "shared_key": "k"}

    async def ensure_environment(self, name, ws):
        self.calls.append(("environment", name))
        return {"id": f"/env/{name}", "default_domain": "happy-sea-123.westeurope.azurecontainerapps.io"}

    async def ensure_registry(self, name):
        self.calls.append(("registry", name))
        return {"login_server": f"{name}.azurecr.io", "username": name, "password": "regpw"}

    async def get_server(self, name):
        self.calls.append(("get_server", name))
        return {"properties": {"fullyQualifiedDomainName": f"{name}.postgres.database.azure.com"}} \
            if self.server_exists else None

    async def create_server(self, name, *, admin, password, sku):
        self.calls.append(("create_server", name, admin, sku))
        self.server_exists = True
        return {"properties": {"fullyQualifiedDomainName": f"{name}.postgres.database.azure.com"}}

    async def allow_azure_services(self, server):
        self.calls.append(("firewall", server))

    async def allow_extension(self, server, ext):
        self.calls.append(("extension", ext))
        return False

    async def drop_database(self, server, name):
        self.calls.append(("drop_db", name))

    async def ensure_database(self, server, name):
        self.calls.append(("db", name))
        made = not self.db_exists
        self.db_exists = True
        return made

    async def upload_source(self, registry, archive):
        self.archive = archive
        self.calls.append(("upload", len(archive)))
        return "source/abc.tar.gz"

    async def start_build(self, registry, source, image, *, dockerfile):
        self.calls.append(("build", image, dockerfile))
        return "ca1"

    async def build_state(self, registry, run_id):
        return self.build

    async def build_log(self, registry, run_id):
        return "npm ERR! missing script: build"

    async def put_job(self, name, body):
        self.calls.append(("put_job", name))
        c = body["properties"]["template"]["containers"][0]
        secrets_ = {s["name"]: s["value"] for s in body["properties"]["configuration"]["secrets"]}
        self.job_env = {e["name"]: secrets_[e["secretRef"]] for e in c["env"]}
        self.job_command = c["command"]
        return {}

    async def start_job(self, name):
        self.calls.append(("start_job", name))
        return f"{name}-x1"

    async def job_state(self, name, execution):
        return self.job

    async def query_logs(self, customer_id, kql):
        return [["[prepare-schema] refused: 3 orders have no customer"]]

    async def put_app(self, name, body):
        self.calls.append(("put_app", name))
        c = body["properties"]["template"]["containers"][0]
        secrets_ = {s["name"]: s["value"] for s in body["properties"]["configuration"]["secrets"]}
        self.app_env = {e["name"]: secrets_[e["secretRef"]] for e in c["env"]}
        return {"properties": {"configuration": {"ingress": {
            "fqdn": f"{name}.happy-sea-123.westeurope.azurecontainerapps.io"}}}}

    async def get_app(self, name):
        return {"properties": {"latestRevisionName": f"{name}--r1", "provisioningState": "Succeeded"}}

    async def revision(self, app, name):
        return {"properties": {"runningState": "Running", "healthState": "Healthy"}}

    async def delete_app(self, name):
        self.calls.append(("delete_app", name))

    async def delete_job(self, name):
        self.calls.append(("delete_job", name))

    async def close(self):
        pass


@pytest_asyncio.fixture
async def db_session(test_db):
    from database import async_session
    async with async_session() as s:
        yield s


@pytest_asyncio.fixture
async def project(db_session):
    org_id, user_id, project_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    await db_session.execute(text("INSERT INTO organizations (id, name, slug) VALUES (:id, 'x', :slug)"),
                             {"id": str(org_id), "slug": f"x{org_id.hex[:8]}"})
    await db_session.execute(text("INSERT INTO platform_users (id, email, name, password_hash) "
                                  "VALUES (:id, :email, 'Test', 'x')"),
                             {"id": str(user_id), "email": f"{user_id.hex[:8]}@b.c"})
    await db_session.execute(text("INSERT INTO projects (id, org_id, owner_id, name, short_id, status) "
                                  "VALUES (:id, :org, :owner, 'Acme', :sid, 'ready')"),
                             {"id": str(project_id), "org": str(org_id), "owner": str(user_id),
                              "sid": project_id.hex[:8]})
    await db_session.commit()
    return {"id": project_id, "org_id": org_id, "short_id": project_id.hex[:8]}


@pytest.fixture
def app_dir(tmp_path, monkeypatch):
    root = tmp_path / "out"
    (root / ".forge").mkdir(parents=True)
    app = root / "app"
    (app / "src").mkdir(parents=True)
    (app / "package.json").write_text('{"name":"acme"}')
    (app / "src" / "page.tsx").write_text("export default () => null;")
    (app / ".env.local").write_text("CRON_SECRET=tick-key\nSENSITIVE_ENCRYPTION_KEY=seal\n")
    monkeypatch.setattr("services.deploy.vercel_provider._refresh_platform_files", lambda p: None)
    monkeypatch.setattr("services.deploy.vendor_refresh.refresh_vendor_and_deps", lambda *a, **k: None)

    async def _smoke(url):
        return True, None
    monkeypatch.setattr("services.deploy.vercel_provider._smoke_test_db", _smoke)
    return app


async def _publish(db, project, app_dir, fake, *, side="production", promote_from=None, remembered=None):
    snap = DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"], output_dir=str(app_dir),
                          integrations={"RESEND_API_KEY": "re_1"}, environment=side, promote_from=promote_from)
    provider = ap.AzureDeployProvider(db=db, config=_config(), org_id=project["org_id"], client=fake)
    if remembered is not None:
        async def _remember(org_id, db_, values):
            remembered.update(values)
        import services.deploy.azure_config as cfg_mod
        cfg_mod_remember = cfg_mod.remember
        cfg_mod.remember = _remember
        try:
            return [e async for e in provider.publish(snap)]
        finally:
            cfg_mod.remember = cfg_mod_remember
    return [e async for e in provider.publish(snap)]


async def _row(db, project_id) -> Deployment:
    db.expire_all()
    return (await db.execute(select(Deployment).where(Deployment.project_id == project_id)
                             .order_by(Deployment.created_at.desc()))).scalars().first()


@pytest.mark.asyncio
async def test_a_first_publish_makes_the_server_once_and_runs_the_app_under_its_own_login(db_session, project, app_dir):
    fake, kept = FakeAzure(), {}
    events = await _publish(db_session, project, app_dir, fake, remembered=kept)
    assert events[-1].stage == "done", [(e.stage, e.message) for e in events]
    n = ap.names(_config(), project["short_id"], "production")
    url = f"https://{n['app']}.happy-sea-123.westeurope.azurecontainerapps.io"
    assert events[-1].data["url"] == url
    # the server Forge made is kept (encrypted) before it is made
    assert kept["AZURE_POSTGRES_SERVER"] == n["server"] and kept["AZURE_POSTGRES_ADMIN_USER"] == ap.ADMIN_USER
    assert ("create_server", n["server"], ap.ADMIN_USER, ap.DEFAULT_SKU) in fake.calls
    # the order: database step from the new image, then the app moved to it
    order = [c[0] for c in fake.calls]
    assert order.index("build") < order.index("start_job") < order.index("put_app")
    # the app signs in to its database as its own login; only the job holds the administrator
    assert fake.app_env["DATABASE_URL"].startswith(f"postgresql://{n['role']}:")
    assert "FORGE_ADMIN_DATABASE_URL" not in fake.app_env and "FORGE_DB_PASSWORD" not in fake.app_env
    assert fake.job_env["FORGE_ADMIN_DATABASE_URL"].startswith(f"postgresql://{ap.ADMIN_USER}:")
    assert fake.job_command == ["/bin/sh", f"./{ap.DB_SCRIPT}"]
    # off Vercel the app is told its own address; its keys and the org's travel
    assert fake.app_env["NEXTAUTH_URL"] == url and fake.app_env["NEXT_PUBLIC_APP_URL"] == url
    assert fake.app_env["CRON_SECRET"] == "tick-key" and fake.app_env["SENSITIVE_ENCRYPTION_KEY"] == "seal"
    assert fake.app_env["RESEND_API_KEY"] == "re_1" and fake.app_env["FORGE_ENVIRONMENT"] == "production"
    assert "FORGE_KEEP_DB_STATE" not in fake.app_env           # a new database is seeded
    row = await _row(db_session, project["id"])
    assert (row.target, row.status, row.url) == ("azure", "succeeded", url)
    assert row.resources["app"] == n["app"] and row.resources["database"] == n["database"]


@pytest.mark.asyncio
async def test_a_redeploy_keeps_the_data_the_sign_in_secret_and_the_database_password(db_session, project, app_dir):
    first = FakeAzure()
    await _publish(db_session, project, app_dir, first, remembered={})
    again = FakeAzure(server_exists=True, db_exists=True)
    provider_cfg = _config(AZURE_POSTGRES_SERVER=ap.names(_config(), project["short_id"], "production")["server"],
                           AZURE_POSTGRES_ADMIN_USER="forgeadmin", AZURE_POSTGRES_ADMIN_PASSWORD="Aa1x")
    snap = DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"], output_dir=str(app_dir))
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=provider_cfg, org_id=project["org_id"],
                                                       client=again).publish(snap)]
    assert events[-1].stage == "done"
    assert not any(c[0] == "create_server" for c in again.calls)
    assert again.app_env["FORGE_KEEP_DB_STATE"] == "1"
    assert again.app_env["NEXTAUTH_SECRET"] == first.app_env["NEXTAUTH_SECRET"]
    assert again.app_env["DATABASE_URL"] == first.app_env["DATABASE_URL"]


@pytest.mark.asyncio
async def test_a_failed_build_changes_nothing_and_says_what_the_build_said(db_session, project, app_dir):
    fake = FakeAzure(build="Failed")
    events = await _publish(db_session, project, app_dir, fake, remembered={})
    assert events[-1].stage == "error" and "missing script: build" in events[-1].message
    assert not any(c[0] in ("start_job", "put_app") for c in fake.calls)
    assert (await _row(db_session, project["id"])).status == "failed"


@pytest.mark.asyncio
async def test_a_refused_database_step_leaves_the_running_version_as_it_was(db_session, project, app_dir):
    fake = FakeAzure(job="Failed")
    events = await _publish(db_session, project, app_dir, fake, remembered={})
    assert events[-1].stage == "error"
    assert events[-1].message.startswith("Not published") and "3 orders have no customer" in events[-1].message
    assert not any(c[0] == "put_app" for c in fake.calls)


@pytest.mark.asyncio
async def test_test_has_its_own_app_and_database_and_promote_sends_exactly_what_test_ran(db_session, project, app_dir):
    test_side = FakeAzure()
    events = await _publish(db_session, project, app_dir, test_side, side="test", remembered={})
    assert events[-1].stage == "done"
    n_test = ap.names(_config(), project["short_id"], "test")
    assert ("db", n_test["database"]) in test_side.calls and test_side.app_env["FORGE_ENVIRONMENT"] == "test"
    tested = await _row(db_session, project["id"])
    # an edit after the test publish does not slip into the promote
    (app_dir / "src" / "page.tsx").write_text("export default () => 'edited after test';")
    prod = FakeAzure(server_exists=True)
    cfg = _config(AZURE_POSTGRES_SERVER=n_test["server"], AZURE_POSTGRES_ADMIN_USER="forgeadmin",
                  AZURE_POSTGRES_ADMIN_PASSWORD="Aa1x")
    snap = DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"], output_dir=str(app_dir),
                          environment="production", promote_from=str(tested.id))
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=cfg, org_id=project["org_id"],
                                                       client=prod).publish(snap)]
    assert events[-1].stage == "done", events[-1].message
    with tarfile.open(fileobj=io.BytesIO(gzip.decompress(prod.archive))) as tar:
        page = tar.extractfile("src/page.tsx").read().decode()
        public = tar.extractfile(".env.production").read().decode()
    assert "edited after test" not in page
    prod_app = ap.names(_config(), project["short_id"], "production")["app"]
    assert f"https://{prod_app}." in public and "-test." not in public            # production's own address


@pytest.mark.asyncio
async def test_promote_without_a_live_test_version_on_azure_is_refused(db_session, project, app_dir):
    events = await _publish(db_session, project, app_dir, FakeAzure(), promote_from=str(uuid.uuid4()), remembered={})
    assert events[-1].stage == "error" and "Publish to Test first" in events[-1].message


@pytest.mark.asyncio
async def test_an_app_stays_on_the_host_its_first_publish_chose(db_session, project, monkeypatch):
    class P:
        id, org_id = project["id"], project["org_id"]

    async def azure_set(org_id, db):
        return _config()
    monkeypatch.setattr(ac, "load", azure_set)
    assert (await ac.choose(P, db_session))[0] == ac.AZURE            # a new app goes to Azure
    db_session.add(Deployment(id=uuid.uuid4(), project_id=project["id"], target="vercel", status="succeeded",
                              vercel_project_id="prj_1"))
    await db_session.commit()
    assert (await ac.choose(P, db_session)) == (ac.VERCEL, None)       # a live Vercel app is not moved


@pytest.mark.asyncio
async def test_an_azure_app_whose_settings_were_removed_is_refused_not_moved(db_session, project, monkeypatch):
    class P:
        id, org_id = project["id"], project["org_id"]

    async def none_set(org_id, db):
        return None
    monkeypatch.setattr(ac, "load", none_set)
    db_session.add(Deployment(id=uuid.uuid4(), project_id=project["id"], target="azure", status="succeeded",
                              resources={"app": "forge-x"}))
    await db_session.commit()
    with pytest.raises(ac.AzureMissing):
        await ac.choose(P, db_session)


# ── the client, over a mock transport ─────────────────────────────────────


def _client(handler) -> AzureClient:
    return AzureClient(_config(), transport=httpx.MockTransport(handler), sleep=_no_sleep, poll_s=0)


async def _no_sleep(_s):
    return None


@pytest.mark.asyncio
async def test_the_client_signs_in_once_and_waits_out_a_throttle():
    seen = {"token": 0, "get": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.host == "login.microsoftonline.com":
            seen["token"] += 1
            body = dict(x.split("=") for x in req.content.decode().split("&"))
            assert body["grant_type"] == "client_credentials" and body["client_id"] == "client"
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        assert req.headers["authorization"] == "Bearer tok"
        seen["get"] += 1
        if seen["get"] == 1:
            return httpx.Response(429, headers={"retry-after": "1"}, json={"error": {"code": "TooManyRequests"}})
        return httpx.Response(200, json={"name": "rg-apps"})

    c = _client(handler)
    assert await c.get(c.sub("/resourcegroups/rg-apps"), "2021-04-01") == {"name": "rg-apps"}
    await c.get(c.sub("/resourcegroups/rg-apps"), "2021-04-01")
    assert seen == {"token": 1, "get": 3}
    await c.close()


@pytest.mark.asyncio
async def test_a_missing_role_is_said_as_what_to_do():
    def handler(req):
        if req.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        return httpx.Response(403, json={"error": {"code": "AuthorizationFailed", "message": "does not have authorization"}})

    c = _client(handler)
    with pytest.raises(AzureError) as err:
        await c.put(c.rg("/providers/Microsoft.App/containerApps/a"), "2024-03-01", {}, op="create the container app")
    assert "Contributor role" in str(err.value) and "rg-apps" in str(err.value) and err.value.code == "AuthorizationFailed"
    await c.close()


@pytest.mark.asyncio
async def test_a_wrong_secret_is_said_plainly():
    def handler(req):
        return httpx.Response(401, json={"error": "invalid_client",
                                         "error_description": "AADSTS7000215: Invalid client secret provided."})

    c = _client(handler)
    with pytest.raises(AzureError) as err:
        await c.token()
    assert "client secret" in str(err.value)
    await c.close()


@pytest.mark.asyncio
async def test_a_resource_azure_is_still_making_is_waited_for():
    states = iter(["Creating", "Creating", "Succeeded"])

    def handler(req):
        if req.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if req.method == "PUT":
            return httpx.Response(201, json={"properties": {"provisioningState": "Accepted"}})
        return httpx.Response(200, json={"properties": {"provisioningState": next(states), "defaultDomain": "d"}})

    c = _client(handler)
    got = await c.put(c.rg("/providers/Microsoft.App/managedEnvironments/e"), "2024-03-01", {}, op="make it")
    assert got["properties"]["defaultDomain"] == "d"
    await c.close()


@pytest.mark.asyncio
async def test_a_build_accepted_as_an_operation_is_followed_to_its_run():
    def handler(req):
        if req.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if req.url.path.endswith("/scheduleRun"):
            body = json.loads(req.content)
            assert body["type"] == "DockerBuildRequest" and body["dockerFilePath"] == "Dockerfile.forge"
            return httpx.Response(202, headers={"location": "https://management.azure.com/op/1"})
        return httpx.Response(200, json={"properties": {"runId": "ca7"}})

    c = _client(handler)
    assert await c.start_build("reg", "source/x.tar.gz", "reg.azurecr.io/a:1", dockerfile="Dockerfile.forge") == "ca7"
    await c.close()


@pytest.mark.asyncio
async def test_pgvector_is_added_to_the_allowlist_without_dropping_what_is_there():
    put: list[dict] = []

    def handler(req):
        if req.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": "tok", "expires_in": 3600})
        if req.method == "PUT":
            put.append(json.loads(req.content))
            return httpx.Response(200, json={})
        return httpx.Response(200, json={"properties": {"value": "PG_TRGM,UUID-OSSP"}})

    c = _client(handler)
    assert await c.allow_extension("pg", "vector") is True
    assert put == [{"properties": {"value": "PG_TRGM,UUID-OSSP,VECTOR", "source": "user-override"}}]
    await c.close()


@pytest.mark.asyncio
async def test_a_server_forge_made_that_is_gone_is_made_again_under_the_kept_administrator(db_session, project, app_dir):
    made = ap.names(_config(), project["short_id"], "production")["server"]
    cfg = _config(AZURE_POSTGRES_SERVER=made, AZURE_POSTGRES_ADMIN_USER="forgeadmin", AZURE_POSTGRES_ADMIN_PASSWORD="Aa1kept")
    fake = FakeAzure(server_exists=False)
    snap = DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"], output_dir=str(app_dir))
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=cfg, org_id=project["org_id"],
                                                       client=fake).publish(snap)]
    assert events[-1].stage == "done", events[-1].message
    assert ("create_server", made, "forgeadmin", ap.DEFAULT_SKU) in fake.calls
    assert ":Aa1kept@" in fake.job_env["FORGE_ADMIN_DATABASE_URL"]


@pytest.mark.asyncio
async def test_a_server_the_organisation_named_is_never_made_by_forge(db_session, project, app_dir):
    cfg = _config(AZURE_POSTGRES_SERVER="their-own-pg", AZURE_POSTGRES_ADMIN_USER="dba", AZURE_POSTGRES_ADMIN_PASSWORD="pw")
    fake = FakeAzure(server_exists=False)
    snap = DeploySnapshot(project_id=str(project["id"]), project_slug=project["short_id"], output_dir=str(app_dir))
    events = [e async for e in ap.AzureDeployProvider(db=db_session, config=cfg, org_id=project["org_id"],
                                                       client=fake).publish(snap)]
    assert events[-1].stage == "error" and "their-own-pg" in events[-1].message
    assert not any(c[0] == "create_server" for c in fake.calls)
