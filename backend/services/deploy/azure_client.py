"""AzureClient — Azure Resource Manager over plain HTTPS, as the organisation's
own service principal (`services.deploy.azure_config`).

Only what a publish needs: the resource group; a container registry and an
image built in it from an uploaded source (ACR Tasks); a Container Apps
environment, an app and a job; a PostgreSQL flexible server, its firewall,
its extension allowlist and a database; a Log Analytics workspace and a query
of it. No Azure SDK: the calls are few and stable, and the platform image
stays as it is.

Every failure is raised as `AzureError` in words a person can act on ("the
service principal may not create … in resource group X"), with Azure's own
code and message kept beside it."""
from __future__ import annotations

import asyncio
import email.utils
import logging
import time
from typing import Any, Callable

import httpx

logger = logging.getLogger(__name__)

ARM = "https://management.azure.com"
LOGIN = "https://login.microsoftonline.com"
LOGS = "https://api.loganalytics.io"

API_GROUPS = "2021-04-01"
API_REGISTRY = "2023-07-01"
API_TASKS = "2019-06-01-preview"      # listBuildSourceUploadUrl, scheduleRun, runs (what `az acr build` calls)
API_APPS = "2024-03-01"               # Microsoft.App: managedEnvironments, containerApps, jobs
API_POSTGRES = "2022-12-01"           # Microsoft.DBforPostgreSQL/flexibleServers
API_WORKSPACE = "2022-10-01"
API_WORKSPACE_KEYS = "2020-08-01"

TERMINAL = {"succeeded", "failed", "canceled", "cancelled"}
_RETRY_STATUS = {408, 429, 500, 502, 503, 504}
_ATTEMPTS = 6

#: The resource providers a publish uses, for the "not registered" message.
NAMESPACES = ("Microsoft.App", "Microsoft.ContainerRegistry", "Microsoft.DBforPostgreSQL",
              "Microsoft.OperationalInsights")


class AzureError(RuntimeError):
    def __init__(self, message: str, *, code: str = "", status: int = 0, detail: str = ""):
        super().__init__(message)
        self.code = code
        self.status = status
        self.detail = detail


def _wait_hint(r: httpx.Response) -> float | None:
    value = r.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return None


def explain(code: str, message: str, *, resource_group: str = "", op: str = "") -> str:
    """Azure's error, said as what to do about it."""
    c = (code or "").lower()
    m = message or ""
    if c in ("authorizationfailed", "linkedauthorizationfailed") or "does not have authorization" in m:
        return (f"The service principal is not allowed to {op or 'do this'} in resource group "
                f"{resource_group or '(the one set)'}. Give it the Contributor role on that resource group "
                f"in the Azure portal (Access control (IAM) → Add role assignment). Azure said: {m[:300]}")
    if c == "missingsubscriptionregistration" or "not registered to use namespace" in m:
        return ("The subscription has not turned on an Azure service the app needs. In the Azure portal, "
                "Subscriptions → Resource providers, register " + ", ".join(NAMESPACES)
                + f" (a subscription owner can do it once). Azure said: {m[:300]}")
    if c == "resourcegroupnotfound":
        return (f"Resource group {resource_group} does not exist in the subscription, and the service principal "
                f"may not create it. Create it in the Azure portal, or check its name. Azure said: {m[:200]}")
    if c in ("invalidauthenticationtoken", "invalidauthenticationtokentenant", "subscriptionnotfound"):
        return ("The subscription ID does not belong to the tenant the service principal signs in to, "
                f"or the subscription is disabled. Azure said: {m[:300]}")
    if "quota" in c or "quota" in m.lower():
        return f"The subscription's quota does not allow this in the chosen region. Azure said: {m[:300]}"
    return f"Azure refused to {op or 'do this'}: {code or 'error'} — {m[:400]}"


def explain_sign_in(body: dict) -> str:
    text = str(body.get("error_description") or body.get("error") or body)[:300]
    if "AADSTS7000215" in text or "AADSTS7000222" in text:
        return f"Azure did not accept the client secret (wrong, or expired). Create a new one and save it. Azure said: {text}"
    if "AADSTS700016" in text:
        return f"No application with that client ID exists in the tenant. Azure said: {text}"
    if "AADSTS90002" in text or "AADSTS900023" in text:
        return f"No tenant with that tenant ID was found. Azure said: {text}"
    return f"Forge could not sign in to Azure with the service principal. Azure said: {text}"


class AzureClient:
    """Async client — one per publish; `await close()` when done."""

    def __init__(self, config: Any, *, transport: httpx.AsyncBaseTransport | None = None,
                 sleep: Callable[[float], Any] = asyncio.sleep, poll_s: float = 5.0) -> None:
        self.config = config
        self._client = httpx.AsyncClient(timeout=120.0, transport=transport)
        self._tokens: dict[str, tuple[str, float]] = {}
        self._sleep = sleep
        self.poll_s = poll_s

    # ── sign-in ──────────────────────────────────────────────────────

    async def token(self, scope: str = f"{ARM}/.default") -> str:
        held = self._tokens.get(scope)
        if held and held[1] - 120 > time.time():
            return held[0]
        r = await self._client.post(
            f"{LOGIN}/{self.config.tenant_id}/oauth2/v2.0/token",
            data={"grant_type": "client_credentials", "client_id": self.config.client_id,
                  "client_secret": self.config.client_secret, "scope": scope})
        try:
            body = r.json()
        except ValueError:
            body = {"error": r.text[:300]}
        if r.status_code != 200 or not body.get("access_token"):
            raise AzureError(explain_sign_in(body), code=str(body.get("error") or ""), status=r.status_code)
        self._tokens[scope] = (body["access_token"], time.time() + float(body.get("expires_in") or 3600))
        return body["access_token"]

    # ── requests ─────────────────────────────────────────────────────

    def sub(self, path: str = "") -> str:
        return f"/subscriptions/{self.config.subscription_id}{path}"

    def rg(self, path: str = "") -> str:
        return self.sub(f"/resourceGroups/{self.config.resource_group}{path}")

    async def request(self, method: str, path: str, api: str | None, *, json: Any = None,
                      op: str = "", ok: tuple[int, ...] = (), scope: str = f"{ARM}/.default",
                      base: str = ARM) -> httpx.Response:
        url = path if path.startswith("https://") else f"{base}{path}"
        params = {"api-version": api} if api else None
        last: httpx.Response | None = None
        for attempt in range(_ATTEMPTS):
            headers = {"Authorization": f"Bearer {await self.token(scope)}"}
            try:
                r = await self._client.request(method, url, params=params, json=json, headers=headers)
            except httpx.TransportError as exc:
                if attempt == _ATTEMPTS - 1:
                    raise AzureError(f"Azure did not answer while trying to {op or method}: {exc}") from exc
                await self._sleep(min(30.0, 2.0 ** attempt))
                continue
            if r.status_code in ok or r.is_success:
                return r
            last = r
            if r.status_code in _RETRY_STATUS and attempt < _ATTEMPTS - 1:
                await self._sleep(min(60.0, _wait_hint(r) or 2.0 ** (attempt + 1)))
                continue
            break
        assert last is not None
        try:
            err = (last.json() or {}).get("error") or {}
        except ValueError:
            err = {"message": last.text[:400]}
        code, message = str(err.get("code") or ""), str(err.get("message") or "")
        raise AzureError(explain(code, message, resource_group=self.config.resource_group, op=op),
                         code=code, status=last.status_code, detail=message)

    async def get(self, path: str, api: str, *, op: str = "") -> dict | None:
        r = await self.request("GET", path, api, op=op or f"read {path.rsplit('/', 1)[-1]}", ok=(404,))
        return None if r.status_code == 404 else (r.json() if r.content else {})

    async def put(self, path: str, api: str, body: dict, *, op: str, wait_s: float = 1800.0) -> dict:
        """PUT a resource and wait until Azure says it is there (or why not)."""
        r = await self.request("PUT", path, api, json=body, op=op)
        return await self._settle(r, path, api, op=op, wait_s=wait_s)

    async def _settle(self, r: httpx.Response, path: str, api: str, *, op: str, wait_s: float) -> dict:
        deadline = time.time() + wait_s
        watch = r.headers.get("azure-asyncoperation")
        if watch:
            while True:
                s = await self.request("GET", watch, None, op=op)
                body = s.json() if s.content else {}
                state = str(body.get("status") or "").lower()
                if state in TERMINAL:
                    if state != "succeeded":
                        err = body.get("error") or {}
                        raise AzureError(explain(str(err.get("code") or ""), str(err.get("message") or state),
                                                 resource_group=self.config.resource_group, op=op),
                                         code=str(err.get("code") or ""))
                    break
                if time.time() > deadline:
                    raise AzureError(f"Azure was still working on it after {int(wait_s // 60)} minutes: {op}")
                await self._sleep(self.poll_s)
        body = r.json() if r.content else {}
        while True:
            state = str(((body or {}).get("properties") or {}).get("provisioningState") or "succeeded").lower()
            if state in TERMINAL:
                if state != "succeeded":
                    raise AzureError(f"Azure could not {op}: it ended {state}.")
                return body or {}
            if time.time() > deadline:
                raise AzureError(f"Azure was still working on it after {int(wait_s // 60)} minutes: {op}")
            await self._sleep(self.poll_s)
            body = await self.get(path, api, op=op) or {}

    async def post(self, path: str, api: str, body: dict | None = None, *, op: str) -> dict:
        r = await self.request("POST", path, api, json=body if body is not None else {}, op=op)
        return r.json() if r.content else {}

    async def delete(self, path: str, api: str, *, op: str) -> None:
        await self.request("DELETE", path, api, op=op, ok=(404,))

    # ── resource group ───────────────────────────────────────────────

    async def ensure_resource_group(self) -> None:
        path = self.sub(f"/resourcegroups/{self.config.resource_group}")
        if await self.get(path, API_GROUPS, op="read the resource group") is None:
            await self.put(path, API_GROUPS, {"location": self.config.location}, op="create the resource group")

    # ── Log Analytics (the apps' logs) ───────────────────────────────

    async def ensure_workspace(self, name: str) -> dict:
        """The workspace the environment writes logs to: {customer_id, shared_key, id}."""
        path = self.rg(f"/providers/Microsoft.OperationalInsights/workspaces/{name}")
        ws = await self.get(path, API_WORKSPACE, op="read the log workspace")
        if ws is None:
            ws = await self.put(path, API_WORKSPACE, {
                "location": self.config.location,
                "properties": {"sku": {"name": "PerGB2018"}, "retentionInDays": 30}},
                op="create the log workspace")
        keys = await self.post(f"{path}/sharedKeys", API_WORKSPACE_KEYS, op="read the log workspace's key")
        return {"id": ws.get("id") or path, "customer_id": (ws.get("properties") or {}).get("customerId", ""),
                "shared_key": keys.get("primarySharedKey", "")}

    async def query_logs(self, customer_id: str, kql: str) -> list[list[Any]]:
        r = await self.request("POST", f"/v1/workspaces/{customer_id}/query", None, json={"query": kql},
                               op="read the logs", scope=f"{LOGS}/.default", base=LOGS)
        tables = (r.json() or {}).get("tables") or []
        return (tables[0].get("rows") or []) if tables else []

    # ── container registry and images ────────────────────────────────

    async def ensure_registry(self, name: str) -> dict:
        """{login_server, username, password} for a registry with its admin user on."""
        path = self.rg(f"/providers/Microsoft.ContainerRegistry/registries/{name}")
        reg = await self.get(path, API_REGISTRY, op="read the container registry")
        if reg is None:
            reg = await self.put(path, API_REGISTRY, {
                "location": self.config.location, "sku": {"name": "Basic"},
                "properties": {"adminUserEnabled": True}}, op="create the container registry")
        elif not (reg.get("properties") or {}).get("adminUserEnabled"):
            reg = await self.put(path, API_REGISTRY, {
                "location": reg.get("location") or self.config.location, "sku": reg.get("sku") or {"name": "Basic"},
                "properties": {"adminUserEnabled": True}}, op="let the container apps pull from the registry")
        creds = await self.post(f"{path}/listCredentials", API_REGISTRY, op="read the registry's pull credentials")
        passwords = creds.get("passwords") or []
        return {"login_server": (reg.get("properties") or {}).get("loginServer") or f"{name}.azurecr.io",
                "username": creds.get("username") or name,
                "password": (passwords[0] or {}).get("value", "") if passwords else ""}

    async def upload_source(self, registry: str, archive: bytes) -> str:
        """Upload a .tar.gz build context; the relative path a build reads it from."""
        path = self.rg(f"/providers/Microsoft.ContainerRegistry/registries/{registry}/listBuildSourceUploadUrl")
        where = await self.post(path, API_TASKS, op="get an upload address for the app's source")
        upload_url, relative = where.get("uploadUrl"), where.get("relativePath")
        if not upload_url or not relative:
            raise AzureError("The registry gave no upload address for the app's source.")
        for attempt in range(_ATTEMPTS):
            try:
                r = await self._client.put(upload_url, content=archive,
                                           headers={"x-ms-blob-type": "BlockBlob",
                                                    "Content-Type": "application/gzip"})
            except httpx.TransportError as exc:
                if attempt == _ATTEMPTS - 1:
                    raise AzureError(f"Uploading the app's source to Azure failed: {exc}") from exc
                await self._sleep(2.0 ** attempt)
                continue
            if r.is_success:
                return str(relative)
            if r.status_code in _RETRY_STATUS and attempt < _ATTEMPTS - 1:
                await self._sleep(_wait_hint(r) or 2.0 ** (attempt + 1))
                continue
            raise AzureError(f"Uploading the app's source to Azure failed: HTTP {r.status_code} {r.text[:200]}")
        raise AzureError("Uploading the app's source to Azure failed.")

    async def start_build(self, registry: str, source: str, image: str, *, dockerfile: str,
                          timeout_s: int = 3600) -> str:
        """Start an image build from an uploaded source; its run id."""
        path = self.rg(f"/providers/Microsoft.ContainerRegistry/registries/{registry}/scheduleRun")
        r = await self.request("POST", path, API_TASKS, op="start building the app", json={
            "type": "DockerBuildRequest", "imageNames": [image], "isPushEnabled": True,
            "sourceLocation": source, "dockerFilePath": dockerfile, "timeout": timeout_s,
            "platform": {"os": "Linux", "architecture": "amd64"},
            "agentConfiguration": {"cpu": 2}})
        body = r.json() if r.content else {}
        run_id = (body.get("properties") or {}).get("runId") or body.get("name")
        follow = r.headers.get("location")
        deadline = time.time() + 300
        while not run_id and follow:
            # ACCEPTED AS AN OPERATION (202): the run is what its Location
            # answers with, once it answers 200.
            s = await self.request("GET", follow, None, op="start building the app")
            if s.status_code == 200 and s.content:
                done = s.json()
                run_id = (done.get("properties") or {}).get("runId") or done.get("name")
                break
            if time.time() > deadline:
                break
            await self._sleep(self.poll_s)
        if not run_id:
            raise AzureError("Azure accepted the build but did not say which run it is.")
        return str(run_id)

    async def build_state(self, registry: str, run_id: str) -> str:
        """Queued, Started, Running, Succeeded, Failed, Canceled, Error or Timeout."""
        path = self.rg(f"/providers/Microsoft.ContainerRegistry/registries/{registry}/runs/{run_id}")
        run = await self.get(path, API_TASKS, op="read the build") or {}
        return str((run.get("properties") or {}).get("status") or "")

    async def build_log(self, registry: str, run_id: str, *, lines: int = 40) -> str:
        """The build's last lines, or "" when Azure has none to give."""
        try:
            path = self.rg(f"/providers/Microsoft.ContainerRegistry/registries/{registry}/runs/{run_id}/listLogSasUrl")
            link = (await self.post(path, API_TASKS, op="read the build log")).get("logLink")
            if not link:
                return ""
            r = await self._client.get(link)
            text = r.text if r.is_success else ""
        except Exception:  # noqa: BLE001 — a log is a help, never the failure
            return ""
        return "\n".join(text.strip().splitlines()[-lines:])

    # ── Container Apps ───────────────────────────────────────────────

    async def ensure_environment(self, name: str, workspace: dict) -> dict:
        """{id, default_domain} of a Container Apps environment."""
        path = self.rg(f"/providers/Microsoft.App/managedEnvironments/{name}")
        env = await self.get(path, API_APPS, op="read the container apps environment")
        if env is None:
            env = await self.put(path, API_APPS, {
                "location": self.config.location,
                "properties": {"appLogsConfiguration": {
                    "destination": "log-analytics",
                    "logAnalyticsConfiguration": {"customerId": workspace["customer_id"],
                                                  "sharedKey": workspace["shared_key"]}}}},
                op="create the container apps environment", wait_s=1800)
        props = env.get("properties") or {}
        return {"id": env.get("id") or path, "default_domain": props.get("defaultDomain", "")}

    async def put_app(self, name: str, body: dict) -> dict:
        return await self.put(self.rg(f"/providers/Microsoft.App/containerApps/{name}"), API_APPS, body,
                              op=f"create or update the container app {name}")

    async def get_app(self, name: str) -> dict | None:
        return await self.get(self.rg(f"/providers/Microsoft.App/containerApps/{name}"), API_APPS,
                              op="read the container app")

    async def revision(self, app: str, revision: str) -> dict:
        return await self.get(self.rg(f"/providers/Microsoft.App/containerApps/{app}/revisions/{revision}"),
                              API_APPS, op="read the app's revision") or {}

    async def delete_app(self, name: str) -> None:
        await self.delete(self.rg(f"/providers/Microsoft.App/containerApps/{name}"), API_APPS,
                          op=f"delete the container app {name}")

    async def put_job(self, name: str, body: dict) -> dict:
        return await self.put(self.rg(f"/providers/Microsoft.App/jobs/{name}"), API_APPS, body,
                              op=f"create or update the job {name}")

    async def start_job(self, name: str) -> str:
        """Start a manual job; the execution's name."""
        out = await self.post(self.rg(f"/providers/Microsoft.App/jobs/{name}/start"), API_APPS, {},
                              op=f"start the job {name}")
        execution = out.get("name") or str(out.get("id") or "").rsplit("/", 1)[-1]
        if not execution:
            raise AzureError(f"Azure started the job {name} but did not say which run it is.")
        return str(execution)

    async def job_state(self, name: str, execution: str) -> str:
        """Running, Processing, Succeeded, Failed, Stopped or Degraded."""
        run = await self.get(self.rg(f"/providers/Microsoft.App/jobs/{name}/executions/{execution}"),
                             API_APPS, op="read the job's run") or {}
        return str((run.get("properties") or {}).get("status") or "")

    async def delete_job(self, name: str) -> None:
        await self.delete(self.rg(f"/providers/Microsoft.App/jobs/{name}"), API_APPS, op=f"delete the job {name}")

    # ── PostgreSQL flexible server ───────────────────────────────────

    def _server(self, name: str, path: str = "") -> str:
        return self.rg(f"/providers/Microsoft.DBforPostgreSQL/flexibleServers/{name}{path}")

    async def get_server(self, name: str) -> dict | None:
        return await self.get(self._server(name), API_POSTGRES, op="read the database server")

    async def create_server(self, name: str, *, admin: str, password: str, sku: str) -> dict:
        tier = "Burstable" if sku.startswith("Standard_B") else "GeneralPurpose"
        return await self.put(self._server(name), API_POSTGRES, {
            "location": self.config.location,
            "sku": {"name": sku, "tier": tier},
            "properties": {
                "version": "16", "administratorLogin": admin, "administratorLoginPassword": password,
                "storage": {"storageSizeGB": 32},
                "backup": {"backupRetentionDays": 7, "geoRedundantBackup": "Disabled"},
                "highAvailability": {"mode": "Disabled"},
                "network": {"publicNetworkAccess": "Enabled"},
            }}, op="create the database server", wait_s=2700)

    async def allow_azure_services(self, server: str) -> None:
        """The server answers connections from inside Azure (the apps and the
        job), and from nowhere else unless its owner adds a rule."""
        await self.put(self._server(server, "/firewallRules/AllowAllAzureServicesAndResourcesWithinAzureIps"),
                       API_POSTGRES, {"properties": {"startIpAddress": "0.0.0.0", "endIpAddress": "0.0.0.0"}},
                       op="let the container apps reach the database server")

    async def allow_extension(self, server: str, extension: str) -> bool:
        """Add an extension to the server's allowlist (`azure.extensions`).
        True when it changed."""
        path = self._server(server, "/configurations/azure.extensions")
        conf = await self.get(path, API_POSTGRES, op="read the server's extension allowlist") or {}
        current = [x.strip() for x in str((conf.get("properties") or {}).get("value") or "").split(",") if x.strip()]
        if extension.upper() in {x.upper() for x in current}:
            return False
        await self.put(path, API_POSTGRES, {"properties": {"value": ",".join([*current, extension.upper()]),
                                                           "source": "user-override"}},
                       op="allow the pgvector extension on the database server")
        return True

    async def ensure_database(self, server: str, name: str) -> bool:
        """True when the database was made now."""
        path = self._server(server, f"/databases/{name}")
        if await self.get(path, API_POSTGRES, op="read the app's database") is not None:
            return False
        await self.put(path, API_POSTGRES, {"properties": {"charset": "UTF8", "collation": "en_US.utf8"}},
                       op=f"create the database {name}")
        return True

    async def drop_database(self, server: str, name: str) -> None:
        await self.delete(self._server(server, f"/databases/{name}"), API_POSTGRES, op=f"delete the database {name}")

    async def close(self) -> None:
        await self._client.aclose()


__all__ = ["AzureClient", "AzureError", "explain", "explain_sign_in"]
