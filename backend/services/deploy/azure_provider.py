"""AzureDeployProvider — an app published into its organisation's own Azure
subscription, used only when the organisation set its Azure keys
(`services.deploy.azure_config`).

What lives where, in the organisation's resource group:

* **Shared by the organisation's apps**, made on the first publish that needs
  them unless the settings name existing ones: a container registry, a Log
  Analytics workspace, a Container Apps environment, and a PostgreSQL flexible
  server (16, public access from inside Azure only).
* **Per app and side** (Test and Production are separate, as on Vercel): a
  database on that server with its own login, a container app, and a job.

A publish, in order — the same stages the Publish dialog already shows:

1. snapshot — the platform's files refreshed and the packages vendored, as
   for Vercel; the source is packed with the platform's Dockerfile and
   database step (`templates/azure`).
2. provision_db — the shared pieces made or found, the side's database made.
3. upload/build — the source uploaded and the image built by ACR Tasks.
4. migrate — the database step runs as a one-off Container Apps job from the
   new image: the app's own login is made the database's owner, then the
   same chain the Vercel build runs (reset when empty, prepare, push, verify,
   seed). A refusal ends the publish there: the running version and its data
   are untouched, as when a Vercel build refuses.
5. activate — the container app moved to the new image; Azure switches
   traffic once the new revision runs.
6. done — the live app's database is asked whether it answers, as on Vercel.

Promote sends exactly what Test runs to production: the source packed for the
test publish is kept beside the app and built again with production's
settings. Rollback, own domains and the Smith-driven migration trial are
Vercel-only for now; an Azure-hosted app says so where they are asked for."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import io
import json
import logging
import re
import secrets
import tarfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from models.deployment import LIVE_STATUSES, Deployment
from models.project import Version
from services.deploy.azure_client import AzureClient, AzureError
from services.deploy.azure_config import AZURE, AzureConfig
from services.deploy.env_sync import build_deploy_env
from services.deploy.provider import DeployEvent, DeploySnapshot
from services.deploy.snapshot import build_snapshot_upload

logger = logging.getLogger(__name__)

_TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "azure"
DOCKERFILE = "Dockerfile.forge"
DB_SCRIPT = "forge-db.sh"
DB_ADMIN = "forge-db-admin.mjs"

#: Build and job ceilings. A large app's build on ACR's default agent takes
#: several minutes (npm install and next build, no layer cache).
BUILD_CEILING_S = 45 * 60
JOB_CEILING_S = 30 * 60
REVISION_CEILING_S = 15 * 60
POLL_S = 10.0
SAY_EVERY_S = 60.0

DEFAULT_SKU = "Standard_B2s"     # B1ms allows 50 connections; each app holds a pool of ten
ADMIN_USER = "forgeadmin"


# ── names ─────────────────────────────────────────────────────────────────


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return s or "app"


def _short(text: str, n: int) -> str:
    """At most `n` characters; a cut name keeps a hash of the whole, so two
    long names that share a start stay two."""
    if len(text) <= n:
        return text
    digest = hashlib.sha1(text.encode()).hexdigest()[:6]
    return f"{text[: n - 7].rstrip('-')}-{digest}"


def _shared_suffix(config: AzureConfig) -> str:
    return hashlib.sha1(f"{config.subscription_id}/{config.resource_group}".lower().encode()).hexdigest()


def names(config: AzureConfig, project_slug: str, side: str) -> dict[str, str]:
    """Every name a publish uses. Container app and job names: lower-case
    letters, digits and dashes, starting with a letter, at most 32."""
    base = _short(f"forge-{_slug(project_slug)}", 26)
    app = base if side == "production" else f"{base}-test"
    db = re.sub(r"[^a-z0-9_]", "_", f"app_{_slug(project_slug)}")[:50] + ("" if side == "production" else "_test")
    suffix = _shared_suffix(config)
    return {
        "app": app,
        "job": _short(f"{app}-db", 32),
        "database": db,
        "role": db,                                # the app's own login is named for its database
        "repository": base,
        "registry": config.registry or f"forge{suffix[:12]}",
        "environment": config.environment or "forge-apps",
        "workspace": f"forge-apps-logs-{suffix[:6]}",
        "server": config.postgres_server or f"forge-pg-{suffix[:10]}",
    }


def _derived(purpose: str, project_id: str, side: str) -> str:
    """A secret the platform can make again for the same app and side and
    never has to keep: the app's database password, its sign-in secret."""
    from config import SECRET_KEY
    return hmac.new(str(SECRET_KEY).encode(), f"azure:{purpose}:{project_id}:{side}".encode(),
                    hashlib.sha256).hexdigest()[:48]


def database_url(server_host: str, user: str, password: str, database: str) -> str:
    return (f"postgresql://{quote(user, safe='')}:{quote(password, safe='')}@{server_host}:5432/"
            f"{quote(database, safe='')}?sslmode=require")


def secret_name(key: str) -> str:
    """An environment variable's name as a Container Apps secret name."""
    return re.sub(r"[^a-z0-9-]", "-", key.lower()).strip("-")[:253] or "secret"


# ── the source Azure builds ───────────────────────────────────────────────


def db_script() -> str:
    """The database step, the same chain as the Vercel build (`vercel.json`),
    from the one list both read (`schema_push.PUBLISH_CHAIN`)."""
    from services.blueprint.schema_push import PUBLISH_CHAIN
    lines = [
        "#!/bin/sh",
        "# THE APP'S DATABASE, MADE READY FOR THIS VERSION — run as a one-off job before",
        "# the new version takes traffic. Platform-owned (services.deploy.azure_provider).",
        "set -e",
        '# beside this script, wherever it is placed (the image root on Azure, deploy/ in an export)',
        'HERE="$(cd "$(dirname "$0")" && pwd)"',
        f'node "$HERE/{DB_ADMIN}"',
        "# A database that already held the app keeps its data: migrated in place, never reseeded.",
        'if [ -z "$FORGE_KEEP_DB_STATE" ] && [ -f /tmp/forge-db-kept ]; then export FORGE_KEEP_DB_STATE=1; fi',
        'export DATABASE_URL="$FORGE_APP_DATABASE_URL"',
        "unset FORGE_ADMIN_DATABASE_URL FORGE_DB_PASSWORD",
        "if [ -f src/db/reset-schema.ts ]; then npx tsx src/db/reset-schema.ts; fi",
    ]
    for cmd in PUBLISH_CHAIN:
        if cmd[1] == "tsx":
            lines.append(f"if [ -f {cmd[2]} ]; then npx tsx {cmd[2]}; fi")
        else:
            lines.append(" ".join(cmd) + " < /dev/null")
    lines.append('echo "[forge-db] the database is ready for this version"')
    return "\n".join(lines) + "\n"


def public_env(env: dict[str, str]) -> str:
    """`.env.production`: the settings `next build` writes into the pages
    (NEXT_PUBLIC_*), and nothing else — they are public by name."""
    out = [f"{k}={json.dumps(str(v))}" for k, v in sorted(env.items()) if k.startswith("NEXT_PUBLIC_") and v]
    return "\n".join(out) + ("\n" if out else "")


def pack(files: list[dict], extra: dict[str, bytes]) -> bytes:
    """A .tar.gz build context: the app's files and the platform's own."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        def add(name: str, raw: bytes, mode: int = 0o644) -> None:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(raw), mode, 0
            tar.addfile(info, io.BytesIO(raw))
        taken = set(extra)
        for f in files:
            if f["file"] not in taken:
                add(f["file"], f["raw"])
        for name, raw in extra.items():
            add(name, raw, 0o755 if name.endswith(".sh") else 0o644)
    return buf.getvalue()


def platform_files(env: dict[str, str]) -> dict[str, bytes]:
    return {
        DOCKERFILE: (_TEMPLATES / DOCKERFILE).read_bytes(),
        DB_ADMIN: (_TEMPLATES / DB_ADMIN).read_bytes(),
        DB_SCRIPT: db_script().encode(),
        ".env.production": public_env(env).encode(),
        ".dockerignore": b"node_modules\n.next\n.next-*\n.git\n.env.local\n",
    }


def _kept_source(output_dir: str | Path) -> Path:
    """Where the test publish's packed source is kept for a promote."""
    root = Path(output_dir)
    home = root.parent if (root.parent / ".forge").is_dir() else root
    return home / ".forge" / "publish" / "azure-test-source.tar.gz"


# ── the container app and its job ─────────────────────────────────────────


def _secrets_and_env(env: dict[str, str]) -> tuple[list[dict], list[dict]]:
    secrets_, refs = [], []
    for key, value in sorted(env.items()):
        if value in (None, ""):
            continue
        name = secret_name(key)
        secrets_.append({"name": name, "value": str(value)})
        refs.append({"name": key, "secretRef": name})
    return secrets_, refs


def app_body(config: AzureConfig, environment_id: str, image: str, registry: dict, env: dict[str, str]) -> dict:
    """ONE REPLICA, ALWAYS ON. The app keeps live things in its own memory (a
    driver's position for the people following, open live streams) and runs
    its own clock (`instrumentation.ts` ticks the scheduler every minute), so
    it is one process that never sleeps."""
    secrets_, refs = _secrets_and_env(env)
    secrets_.append({"name": "registry-password", "value": registry["password"]})
    return {
        "location": config.location,
        "properties": {
            "managedEnvironmentId": environment_id,
            "configuration": {
                "activeRevisionsMode": "Single",
                "ingress": {"external": True, "targetPort": 3000, "transport": "auto", "allowInsecure": False},
                "registries": [{"server": registry["login_server"], "username": registry["username"],
                                "passwordSecretRef": "registry-password"}],
                "secrets": secrets_,
            },
            "template": {
                "containers": [{"name": "app", "image": image, "env": refs,
                                "resources": {"cpu": 1.0, "memory": "2Gi"}}],
                "scale": {"minReplicas": 1, "maxReplicas": 1},
            },
        },
    }


def job_body(config: AzureConfig, environment_id: str, image: str, registry: dict,
             env: dict[str, str]) -> dict:
    secrets_, refs = _secrets_and_env(env)
    secrets_.append({"name": "registry-password", "value": registry["password"]})
    return {
        "location": config.location,
        "properties": {
            "environmentId": environment_id,
            "configuration": {
                "triggerType": "Manual", "replicaTimeout": JOB_CEILING_S, "replicaRetryLimit": 0,
                "manualTriggerConfig": {"parallelism": 1, "replicaCompletionCount": 1},
                "registries": [{"server": registry["login_server"], "username": registry["username"],
                                "passwordSecretRef": "registry-password"}],
                "secrets": secrets_,
            },
            "template": {"containers": [{"name": "db", "image": image, "command": ["/bin/sh", f"./{DB_SCRIPT}"],
                                         "env": refs, "resources": {"cpu": 1.0, "memory": "2Gi"}}]},
        },
    }


# ── the provider ──────────────────────────────────────────────────────────


class AzureDeployProvider:
    name = AZURE

    def __init__(self, db: AsyncSession, config: AzureConfig, org_id: Any = None,
                 client: AzureClient | None = None) -> None:
        self.db = db
        self.config = config
        self.org_id = org_id
        self.azure = client or AzureClient(config)

    async def publish(self, snapshot: DeploySnapshot) -> AsyncIterator[DeployEvent]:
        from services.deploy import environments as envs
        from services.deploy.vercel_provider import (_keep_tick_key, _read_source_meta, _refresh_platform_files, _smoke_test_db,
                                                     edits_refused_words, edits_retired_event)
        row: Deployment | None = None
        side = envs.normalise(snapshot.environment)
        n = names(self.config, snapshot.project_slug, side)
        try:
            row = await self._begin_row(snapshot, _read_source_meta)
            yield DeployEvent("snapshot", "Packaging app source…")

            # 1. THE SOURCE: what Test runs (promote), or the app as it is now.
            kept: bytes | None = None
            files: list[dict] = []
            if snapshot.promote_from:
                promoted = await self.db.get(Deployment, uuid.UUID(snapshot.promote_from))
                source = _kept_source(snapshot.output_dir)
                if (promoted is None or promoted.environment != envs.TEST or promoted.target != AZURE
                        or promoted.status not in LIVE_STATUSES or promoted.project_id != row.project_id
                        or not source.is_file()):
                    async for e in self._fail(row, "Nothing to promote: the test version is not live on Azure. "
                                              "Publish to Test first.", "promote: no live test deployment"):
                        yield e
                    return
                kept = source.read_bytes()
                row.source_digest = promoted.source_digest
            else:
                # THE APP'S OWN EDITS FIRST, before anything is written or packaged (`_refresh_platform_files`).
                from services.smith.file_edit import EditsNoLongerFit
                try:
                    retired = _refresh_platform_files(Path(snapshot.output_dir))
                except EditsNoLongerFit as exc:
                    async for e in self._fail(row, edits_refused_words(exc), f"edits_no_longer_fit: {exc}"[:2000]):
                        yield e
                    return
                said = edits_retired_event(retired)
                if said is not None:
                    yield said
                from services.deploy.vendor_refresh import VendorRefreshError, refresh_vendor_and_deps
                try:
                    refresh_vendor_and_deps(Path(snapshot.output_dir), project_slug=snapshot.project_slug)
                except VendorRefreshError as exc:
                    async for e in self._fail(row, f"Vendor refresh failed: {exc}", f"vendor_refresh: {exc}"):
                        yield e
                    return
                files = build_snapshot_upload(Path(snapshot.output_dir))
                row.source_digest = envs.source_digest(files)
            row.status = "snapshot"
            await self._flush()

            # 2. WHAT THE ORGANISATION'S APPS SHARE, then this side's database.
            yield DeployEvent("provision_db", f"Signing in to Azure (resource group {self.config.resource_group})…")
            await self.azure.ensure_resource_group()
            workspace = await self.azure.ensure_workspace(n["workspace"])
            yield DeployEvent("provision_db", "Preparing the container apps environment (several minutes the first time)…")
            environment = await self.azure.ensure_environment(n["environment"], workspace)
            registry = await self.azure.ensure_registry(n["registry"])
            server_host, admin_user, admin_password = None, "", ""
            async for note in self._ensure_server(n):
                if isinstance(note, tuple):
                    server_host, admin_user, admin_password = note
                else:
                    yield DeployEvent("provision_db", note)
            if side == envs.TEST and snapshot.reset_test_data:
                yield DeployEvent("provision_db", "Starting the test data again from demo data…")
                await self.azure.drop_database(n["server"], n["database"])
            created = await self.azure.ensure_database(n["server"], n["database"])
            fqdn = f"{n['app']}.{environment['default_domain']}" if environment["default_domain"] else ""
            url = f"https://{fqdn}" if fqdn else ""
            row.resources = {"resource_group": self.config.resource_group, "app": n["app"], "job": n["job"],
                             "registry": n["registry"], "environment": n["environment"], "server": n["server"],
                             "database": n["database"], "fqdn": fqdn}
            await self._flush()

            # 3. THE SETTINGS, as the Vercel publish makes them, and the app's own address.
            from services.app_reporting import publish_env
            from services.blueprint.assembly import existing_secrets
            from services.push_keys import VAPID_KEYS
            local = existing_secrets(Path(snapshot.output_dir))
            cron_secret = local.get("CRON_SECRET") or _keep_tick_key(Path(snapshot.output_dir)) or secrets.token_urlsafe(24)
            app_secrets = {k: local[k] for k in (*VAPID_KEYS, "SENSITIVE_ENCRYPTION_KEY", "FORGE_INSIGHTS_USER_SALT",
                                                 "FORGE_INSIGHTS_URL", "FORGE_INSIGHTS_KEY") if local.get(k)}
            payments_env, remove_env = dict(snapshot.payments_env), tuple(snapshot.remove_env)
            if snapshot.address_env is not None and url:
                payments_env, remove_env = await snapshot.address_env(self.db, url)
            side_env = {**publish_env(snapshot.project_id),
                        **envs.integrations_for(side, dict(snapshot.integrations)),
                        **envs.side_settings(side, test_recipients=snapshot.test_recipients),
                        **payments_env}
            for gone in remove_env:
                side_env.pop(gone, None)
            password = _derived("database", snapshot.project_id, side)
            app_url = database_url(server_host, n["role"], password, n["database"])
            env = build_deploy_env(
                integrations=side_env, neon_url=app_url, vercel_url="",
                # THE SIGN-IN SECRET, the same on every publish of this side
                # without being kept anywhere: sessions survive a publish.
                nextauth_secret=_derived("nextauth", snapshot.project_id, side),
                cron_secret=cron_secret,
                # OFF VERCEL THE APP MUST BE TOLD ITS ADDRESS: NextAuth has no VERCEL_URL to fall back to.
                nextauth_url=url, app_secrets=app_secrets,
                keep_db_state=not created)
            env["CRON_SECRET"] = env.get("CRON_SECRET") or cron_secret
            if url:
                env.setdefault("NEXT_PUBLIC_APP_URL", url)

            # 4. THE IMAGE, built in the organisation's registry.
            archive = kept if kept is not None else pack(files, platform_files(env))
            if kept is not None:
                archive = _with_public_env(archive, env)
            if side == envs.TEST and kept is None:
                _remember_source(snapshot.output_dir, archive)
            image = f"{registry['login_server']}/{n['repository']}:{side}-{(row.source_digest or 'x')[:12]}-{int(time.time())}"
            row.resources = {**row.resources, "image": image}
            yield DeployEvent("upload", f"Sending the app's source to Azure ({len(archive) // 1024} KB)…")
            source = await self.azure.upload_source(n["registry"], archive)
            run_id = await self.azure.start_build(n["registry"], source, image, dockerfile=DOCKERFILE)
            row.resources = {**row.resources, "build_run": run_id}
            row.status = "build"
            await self._flush()
            yield DeployEvent("build", "Azure is building your app…")
            state = _Waited()
            async for e in self._wait(state, "build", lambda: self.azure.build_state(n["registry"], run_id),
                                      done={"succeeded"}, failed={"failed", "canceled", "error", "timeout"},
                                      ceiling=BUILD_CEILING_S):
                yield e
            if state.result != "succeeded":
                tail = await self.azure.build_log(n["registry"], run_id)
                async for e in self._fail(row, f"The build failed on Azure ({state.result or 'did not finish'})."
                                          + (f"\n\n{tail}" if tail else ""), f"azure build {state.result}"):
                    yield e
                return

            # 5. THE DATABASE STEP, before the new version takes traffic.
            yield DeployEvent("migrate", "Preparing the database for this version…")
            job_env = {**env,
                       "FORGE_ADMIN_DATABASE_URL": database_url(server_host, admin_user, admin_password, "postgres"),
                       "FORGE_APP_DATABASE_URL": app_url, "FORGE_DB_NAME": n["database"],
                       "FORGE_DB_ROLE": n["role"], "FORGE_DB_PASSWORD": password}
            await self.azure.put_job(n["job"], job_body(self.config, environment["id"], image, registry, job_env))
            execution = await self.azure.start_job(n["job"])
            row.resources = {**row.resources, "job_run": execution}
            await self._flush()
            state = _Waited()
            async for e in self._wait(state, "migrate", lambda: self.azure.job_state(n["job"], execution),
                                      done={"succeeded"}, failed={"failed", "stopped", "degraded"},
                                      ceiling=JOB_CEILING_S):
                yield e
            if state.result != "succeeded":
                said = await self._job_lines(workspace, n["job"], execution)
                async for e in self._fail(
                        row, "Not published: the database step did not finish"
                        + (f" — {said}" if said else f" ({state.result or 'no answer'})")
                        + ". Nothing was switched over, and the running version keeps its data as it was.",
                        f"azure db job {state.result}"):
                    yield e
                return

            # 6. THE NEW VERSION, live once its revision runs.
            yield DeployEvent("activate", "Switching the app to the new version…")
            app = await self.azure.put_app(n["app"], app_body(self.config, environment["id"], image, registry, env))
            fqdn = (((app.get("properties") or {}).get("configuration") or {}).get("ingress") or {}).get("fqdn") or fqdn
            url = f"https://{fqdn}"
            revision = _Waited()
            async for e in self._wait_revision(revision, n["app"]):
                yield e
            if revision.result != "running":
                async for e in self._fail(row, f"The new version did not start on Azure ({revision.result or 'no answer'}). "
                                          "The previous version keeps serving.", f"azure revision {revision.result}"):
                    yield e
                return
            row.url = row.deployment_url = url
            row.resources = {**row.resources, "fqdn": fqdn, "revision": revision.detail}
            row.finished_at = datetime.now(timezone.utc)
            yield DeployEvent("smoke", "Checking database is reachable and populated…")
            ok, problem = await _smoke_test_db(url)
            row.status = "succeeded" if ok else "succeeded_with_warnings"
            if not ok:
                row.error = f"DB smoke failed: {problem}"[:2000]
            self.db.add(Version(project_id=uuid.UUID(snapshot.project_id), commit_hash=None, files_changed=None,
                                message=(f"Promote the test version → {url}" if snapshot.promote_from
                                         else f"Publish to {side} on Azure → {url}")))
            await self._flush()
            if ok:
                yield DeployEvent("done", f"Test version live at {url}" if side == envs.TEST else f"Live at {url}",
                                  data={"url": url, "deployment_id": str(row.id), "domains": [], "environment": side})
            else:
                yield DeployEvent("smoke_failed", f"Live at {url} but database is unhealthy: {problem}",
                                  data={"url": url, "deployment_id": str(row.id), "error": problem, "environment": side})

        except asyncio.CancelledError:
            if row is not None and row.status not in ("succeeded", "succeeded_with_warnings", "failed"):
                from services.deploy.runs import INTERRUPTED
                row.status, row.error, row.finished_at = "failed", INTERRUPTED, datetime.now(timezone.utc)
                try:
                    await self._flush()
                except Exception:  # noqa: BLE001
                    pass
            raise
        except Exception as exc:  # noqa: BLE001 — said, never a traceback
            if row is not None:
                row.status, row.error, row.finished_at = "failed", str(exc)[:2000], datetime.now(timezone.utc)
                try:
                    await self._flush()
                except Exception:  # noqa: BLE001
                    pass
            logger.warning("[azure] publish of %s failed", snapshot.project_slug, exc_info=not isinstance(exc, AzureError))
            yield DeployEvent("error", f"Publish failed: {exc}")
        finally:
            await self.azure.close()

    # ── pieces ──────────────────────────────────────────────────────────

    async def _ensure_server(self, n: dict) -> AsyncIterator[Any]:
        """The organisation's database server: the one its settings name, or
        the one Forge made for it (kept in its settings), or a new one.
        Yields notes, then (host, admin user, admin password)."""
        cfg = self.config
        user, password = cfg.postgres_admin_user, cfg.postgres_admin_password
        server = await self.azure.get_server(n["server"])
        forge_made = cfg.postgres_server == names(AzureConfig(**{**cfg.__dict__, "postgres_server": ""}),
                                                  "x", "production")["server"]
        if server is None and cfg.postgres_server and forge_made and user and password:
            # THE SERVER FORGE MADE IS GONE, or its making never finished: made
            # again under the administrator Forge kept for it.
            yield f"Creating the organisation's database server {n['server']} again (about ten minutes)…"
            server = await self.azure.create_server(n["server"], admin=user, password=password,
                                                    sku=cfg.postgres_sku or DEFAULT_SKU)
        if server is None:
            if cfg.postgres_server:
                raise AzureError(f"The database server {cfg.postgres_server} named in the Azure settings was not "
                                 f"found in resource group {cfg.resource_group}.")
            user, password = ADMIN_USER, "Aa1" + secrets.token_hex(20)
            # KEPT BEFORE IT IS MADE: a publish that stops half-way leaves the
            # organisation with the password of the server Azure goes on making.
            if self.org_id is not None:
                from services.deploy.azure_config import remember
                await remember(self.org_id, self.db, {"AZURE_POSTGRES_SERVER": n["server"],
                                                      "AZURE_POSTGRES_ADMIN_USER": user,
                                                      "AZURE_POSTGRES_ADMIN_PASSWORD": password})
            yield f"Creating the organisation's database server {n['server']} (about ten minutes, once)…"
            server = await self.azure.create_server(n["server"], admin=user, password=password,
                                                    sku=cfg.postgres_sku or DEFAULT_SKU)
        elif not (user and password):
            raise AzureError(f"The database server {n['server']} exists, but its administrator is not in the "
                             "Azure settings (Postgres admin user and password).")
        await self.azure.allow_azure_services(n["server"])
        if await self.azure.allow_extension(n["server"], "VECTOR"):
            yield "Allowed pgvector on the database server…"
        host = ((server.get("properties") or {}).get("fullyQualifiedDomainName")
                or f"{n['server']}.postgres.database.azure.com")
        yield (host, user, password)

    async def _wait(self, out: "_Waited", stage: str, read, *, done: set[str], failed: set[str],
                    ceiling: float) -> AsyncIterator[DeployEvent]:
        """Poll `read()` until it says done or failed (into `out.result`),
        saying every minute that it is still going."""
        started = last_said = time.time()
        while True:
            try:
                state = (await read() or "").lower()
            except AzureError as exc:
                out.result = f"unreadable: {exc}"
                return
            if state in done or state in failed:
                out.result = state
                return
            if time.time() - started > ceiling:
                out.result = "timed out"
                return
            if time.time() - last_said > SAY_EVERY_S:
                yield DeployEvent(stage, f"Still {state or 'working'} on Azure "
                                  f"({int((time.time() - started) // 60)} min)…")
                last_said = time.time()
            await self.azure._sleep(POLL_S)

    async def _wait_revision(self, out: "_Waited", app: str) -> AsyncIterator[DeployEvent]:
        started = last_said = time.time()
        while time.time() - started < REVISION_CEILING_S:
            got = await self.azure.get_app(app) or {}
            props = got.get("properties") or {}
            name = props.get("latestRevisionName") or ""
            if name and str(props.get("provisioningState") or "").lower() in ("succeeded", ""):
                rev = (await self.azure.revision(app, name)).get("properties") or {}
                running = str(rev.get("runningState") or "").lower()
                health = str(rev.get("healthState") or "").lower()
                out.detail = name
                if running in ("running", "runningatmaxscale") and health in ("healthy", "none", ""):
                    out.result = "running"
                    return
                if running in ("failed", "degraded") or health == "unhealthy" or str(
                        rev.get("provisioningState") or "").lower() == "failed":
                    out.result = running or health or "failed"
                    return
            if time.time() - last_said > SAY_EVERY_S:
                yield DeployEvent("activate", f"Waiting for the new version to start "
                                  f"({int((time.time() - started) // 60)} min)…")
                last_said = time.time()
            await self.azure._sleep(POLL_S)
        out.result = "timed out"

    async def _job_lines(self, workspace: dict, job: str, execution: str) -> str:
        """What the database step said last, from the environment's logs —
        a minute or two behind, so asked a few times; "" when nothing came."""
        if not workspace.get("customer_id"):
            return ""
        kql = (f"ContainerAppConsoleLogs_CL | where ContainerJobName_s == '{job}' "
               f"| where ContainerGroupName_s startswith '{execution}' | order by TimeGenerated asc "
               f"| project Log_s | take 400")
        for _ in range(6):
            try:
                rows = await self.azure.query_logs(workspace["customer_id"], kql)
            except Exception:  # noqa: BLE001 — the logs are a help
                rows = []
            lines = [str(r[0]).strip() for r in rows if r and str(r[0]).strip()]
            if lines:
                said = [l for l in lines if re.search(r"refus|error|cannot|failed|✗", l, re.I)] or lines
                return " | ".join(said[-6:])[:900]
            await self.azure._sleep(20.0)
        return ""

    async def _fail(self, row: Deployment, message: str, error: str) -> AsyncIterator[DeployEvent]:
        row.status, row.error, row.finished_at = "failed", error[:2000], datetime.now(timezone.utc)
        await self._flush()
        yield DeployEvent("error", message, {"reason": error[:600]})

    async def _begin_row(self, snapshot: DeploySnapshot, read_meta) -> Deployment:
        row = Deployment(id=uuid.uuid4(), project_id=uuid.UUID(snapshot.project_id), target=AZURE, status="pending",
                         started_at=datetime.now(timezone.utc), environment=snapshot.environment or "production",
                         promoted_from=uuid.UUID(snapshot.promote_from) if snapshot.promote_from else None)
        row.git_sha, row.git_commit_subject, row.app_version = read_meta(Path(snapshot.output_dir))
        if snapshot.source_commit:
            row.git_sha, row.git_commit_subject = snapshot.source_commit, (snapshot.source_subject or "")[:200] or None
        if snapshot.triggered_by:
            try:
                row.triggered_by = uuid.UUID(snapshot.triggered_by)
            except (ValueError, AttributeError):
                pass
        self.db.add(row)
        await self._flush()
        return row

    async def _flush(self) -> None:
        try:
            await self.db.commit()
        except Exception:
            await self.db.rollback()
            raise

    async def destroy(self, deployment_id: str) -> None:
        """The side's container app, job and database. What the organisation's
        apps share (registry, environment, server) stays."""
        d = await self.db.get(Deployment, uuid.UUID(deployment_id))
        try:
            if d is not None and d.resources:
                await destroy_resources(self.azure, d.resources)
        finally:
            await self.azure.close()


async def destroy_resources(client: AzureClient, resources: dict) -> list[str]:
    """Delete one side's app, job and database; the names removed."""
    gone: list[str] = []
    if resources.get("app"):
        await client.delete_app(resources["app"])
        gone.append(resources["app"])
    if resources.get("job"):
        await client.delete_job(resources["job"])
        gone.append(resources["job"])
    if resources.get("server") and resources.get("database"):
        await client.drop_database(resources["server"], resources["database"])
        gone.append(f"{resources['server']}/{resources['database']}")
    return gone


class _Waited:
    """What a wait ended with: `result` (a state, "timed out", "unreadable: …")
    and, for a revision, its name in `detail`."""

    def __init__(self) -> None:
        self.result = ""
        self.detail = ""


def _remember_source(output_dir: str | Path, archive: bytes) -> None:
    path = _kept_source(output_dir)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(archive)
    except OSError:
        logger.warning("[azure] could not keep the test source at %s; promote will ask for a new test publish", path)


def _with_public_env(archive: bytes, env: dict[str, str]) -> bytes:
    """The kept test source with production's public settings."""
    src = tarfile.open(fileobj=io.BytesIO(gzip.decompress(archive)), mode="r")
    files: list[dict] = []
    extra: dict[str, bytes] = {}
    for member in src.getmembers():
        if not member.isfile():
            continue
        raw = src.extractfile(member).read()  # type: ignore[union-attr]
        if member.name in (DOCKERFILE, DB_ADMIN, DB_SCRIPT, ".dockerignore"):
            extra[member.name] = raw
        elif member.name != ".env.production":
            files.append({"file": member.name, "raw": raw})
    extra[".env.production"] = public_env(env).encode()
    return pack(files, extra)


__all__ = ["AzureDeployProvider", "app_body", "database_url", "db_script", "destroy_resources", "job_body",
           "names", "pack", "platform_files", "public_env", "secret_name"]
