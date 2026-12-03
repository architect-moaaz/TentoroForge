"""An exported application runs where its owner runs it: Docker Compose on one
machine, or Kubernetes (2026-12-03).

The export's deployment files were four generic templates: a Dockerfile copying
a `.next/standalone` the apps never produce and running `npm ci` without the
`--legacy-peer-deps` every Forge build needs; nothing that made the database;
none of the app's own keys; written beside the project instead of in the app.
And the download zipped `.env.local` — the local database, the app's own keys
and the organisation's integration keys — with everything else.

Proven by hand the same day on an exported Claimsdesk: under Docker Compose and
on a kind cluster (`kubectl apply -k`), the database step made the app's own
login and database and seeded it, the app served pages and signed the admin
in, and a redeploy kept the data (FORGE_KEEP_DB_STATE).
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
import yaml

from services.deploy import self_host
from services.deploy.azure_provider import db_script


@pytest.fixture
def project(tmp_path: Path) -> Path:
    app = tmp_path / "app"
    (app / "src").mkdir(parents=True)
    (app / "package.json").write_text('{"name":"claims"}')
    (app / "src" / "page.tsx").write_text("export default () => null;")
    (app / "docker-compose.yml").write_text("services: {postgres: {}}\n")       # the app's own, for local runs
    (app / ".env.local").write_text(
        "DATABASE_URL=postgresql://postgres:postgres@localhost:5432/app_x\n"
        "SENSITIVE_ENCRYPTION_KEY=c2VjcmV0\nNEXTAUTH_SECRET=keep-out\n"
        "# Email Notifications — carries this application's `send_email` steps.\n# RESEND_API_KEY=\n"
        "# --- managed by Forge platform (integrations) --- do not edit below by hand\n"
        "STRIPE_SECRET_KEY=sk_live_the_organisations\n")
    (app / ".env.production.local").write_text("X=1\n")
    (tmp_path / ".forge").mkdir()
    (tmp_path / ".forge" / "note.json").write_text("{}")
    return tmp_path


def _zip(project: Path) -> zipfile.ZipFile:
    return zipfile.ZipFile(io.BytesIO(self_host.zip_bytes(project, slug="ab12cd34", app_name="Claimsdesk")))


def test_no_settings_file_leaves_in_the_download(project):
    names = _zip(project).namelist()
    assert not [n for n in names if Path(n).name.startswith(".env") and not n.endswith(".env.example")]
    data = b"".join(_zip(project).read(n) for n in names)
    assert b"sk_live_the_organisations" not in data and b"keep-out" not in data and b"c2VjcmV0" not in data


def test_the_deployment_files_sit_in_the_app_beside_what_it_builds(project):
    names = set(_zip(project).namelist())
    for rel in ("Dockerfile", "Dockerfile.dockerignore", "forge-db.sh", "forge-db-admin.mjs", "forge-secrets.mjs",
                ".env.example", "docker-compose.yml", "README.md", "k8s/kustomization.yaml", "k8s/app.yaml",
                "k8s/postgres.yaml", "k8s/ingress.yaml", "k8s/namespace.yaml"):
        assert f"app/deploy/{rel}" in names, rel
    assert "app/docker-compose.yml" in names                      # the app's own local-run file is kept as it was
    assert _zip(project).read("app/docker-compose.yml") == b"services: {postgres: {}}\n"
    mode = _zip(project).getinfo("app/deploy/forge-db.sh").external_attr >> 16
    assert mode & 0o111


def test_the_image_is_the_one_an_azure_publish_builds():
    dockerfile = self_host.bundle(Path("/nonexistent"), slug="x")["deploy/Dockerfile"]
    assert "npm install --legacy-peer-deps" in dockerfile and "npx next build" in dockerfile
    assert ".next/standalone" not in dockerfile and "npm ci" not in dockerfile
    assert self_host.bundle(Path("/nonexistent"), slug="x")["deploy/forge-db.sh"] == db_script()
    ignore = self_host.bundle(Path("/nonexistent"), slug="x")["deploy/Dockerfile.dockerignore"]
    assert ".env.local" in ignore and "node_modules" in ignore


def test_every_setting_is_named_and_none_is_carried(project):
    example = self_host.bundle(project / "app", slug="x")["deploy/.env.example"]
    for name in ("APP_URL", "NEXTAUTH_SECRET", "SENSITIVE_ENCRYPTION_KEY", "CRON_SECRET", "VAPID_PUBLIC_KEY",
                 "POSTGRES_PASSWORD", "FORGE_DB_PASSWORD", "RESEND_API_KEY", "STRIPE_SECRET_KEY"):
        assert f"\n{name}=" in example, name
    assert "keep-out" not in example and "sk_live" not in example and "c2VjcmV0" not in example
    assert "\nDATABASE_URL=" not in example                  # the deployment makes it
    assert "`send_email`" in example                      # what each integration is for, in the app's words


def test_compose_runs_the_database_step_before_the_app():
    files = self_host.bundle(Path("/nonexistent"), slug="ab12cd34")
    c = yaml.safe_load(files["deploy/docker-compose.yml"])
    s = c["services"]
    assert s["database-step"]["command"] == ["/bin/sh", "./deploy/forge-db.sh"]
    assert s["app"]["depends_on"]["database-step"]["condition"] == "service_completed_successfully"
    assert s["database-step"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert s["database-step"]["build"] == {"context": "..", "dockerfile": "deploy/Dockerfile",
                                           "args": {"NEXT_PUBLIC_APP_URL": "${APP_URL:-http://localhost:3000}"}}
    assert s["app"]["environment"]["DATABASE_URL"].startswith("postgresql://app_ab12cd34:")  # its own login
    assert "FORGE_ADMIN_DATABASE_URL" not in s["app"]["environment"]


def test_kubernetes_runs_one_copy_with_the_database_step_first():
    files = self_host.bundle(Path("/nonexistent"), slug="ab12cd34")
    docs = [d for name, text in files.items() if name.startswith("deploy/k8s/") and name.endswith(".yaml")
            for d in yaml.safe_load_all(text) if d]
    deployment = next(d for d in docs if d.get("kind") == "Deployment")
    spec = deployment["spec"]
    assert spec["replicas"] == 1 and spec["strategy"]["type"] == "Recreate"
    pod = spec["template"]["spec"]
    assert pod["initContainers"][0]["command"] == ["/bin/sh", "./deploy/forge-db.sh"]
    # an image loaded onto the node (kind, a private mirror) is used as it is; `:latest` alone would pull
    assert {c["imagePullPolicy"] for c in pod["initContainers"] + pod["containers"]} == {"IfNotPresent"}
    app_env = {e["name"]: e for e in pod["containers"][0]["env"]}
    assert app_env["DATABASE_URL"]["value"].startswith("postgresql://app_ab12cd34:$(FORGE_DB_PASSWORD)@$(DB_HOST)")
    assert "FORGE_ADMIN_DATABASE_URL" not in app_env
    # variables a $(…) refers to are defined before it in the same list
    order = [e["name"] for e in pod["initContainers"][0]["env"]]
    assert order.index("POSTGRES_PASSWORD") < order.index("FORGE_ADMIN_DATABASE_URL")
    kustom = yaml.safe_load(files["deploy/k8s/kustomization.yaml"])
    assert kustom["secretGenerator"][0]["envs"] == ["app.env"] and "postgres.yaml" in kustom["resources"]
    assert {d["kind"] for d in docs} >= {"Namespace", "Service", "StatefulSet", "Deployment", "Ingress"}


def test_the_production_bundle_is_written_into_the_application_not_over_it(project):
    written = self_host.write(project, slug="ab12cd34", app_name="Claimsdesk")
    assert "deploy/docker-compose.yml" in written
    assert (project / "app" / "deploy" / "forge-db.sh").stat().st_mode & 0o111
    assert (project / "app" / "docker-compose.yml").read_text() == "services: {postgres: {}}\n"
    assert not (project / "Dockerfile").exists()


def test_the_admin_step_can_make_the_database_and_knows_one_that_holds_the_app():
    admin = (self_host._TEMPLATES / "forge-db-admin.mjs").read_text()
    assert "CREATE DATABASE" in admin and 'FORGE_DB_SSL === "disable"' in admin and "/tmp/forge-db-kept" in admin
