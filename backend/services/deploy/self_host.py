"""An exported application, ready to run in the owner's own environment:
Docker Compose on one machine, or Kubernetes.

The export's deployment files were four generic templates that did not fit
how these applications build and run (2026-12-03): the Dockerfile copied a
`.next/standalone` the apps never produce and ran `npm ci` without the
`--legacy-peer-deps` every Forge build needs; nothing created the database,
so the app started against no tables and no logins; the app's own keys
were not carried; and the files were written beside the project instead of
inside the application. Everything here is derived from the application and
from the same image and database step an Azure publish uses
(`templates/azure`): one Dockerfile, one `forge-db.sh`, one admin script.

All of it lands in the application's `deploy/` folder, beside the code it
builds — never over the `docker-compose.yml` and `start.sh` the application
keeps for local development:

    deploy/Dockerfile                  the image (build context: the app folder)
    deploy/Dockerfile.dockerignore     what the build never sees (.env*, node_modules…)
    deploy/forge-db.sh                 the database step, run before the app starts
    deploy/forge-db-admin.mjs          the app's own login to its own database
    deploy/forge-secrets.mjs           makes deploy/.env with fresh secrets
    deploy/.env.example                every setting the app reads, without values
    deploy/docker-compose.yml          db → database step → app
    deploy/k8s/…                       the same, for Kubernetes (kustomize)
    deploy/README.md                   how to run either

A deployment made from an export starts with a NEW database, so its secrets
are made fresh (`forge-secrets.mjs`); nothing secret leaves the platform in
the export (the download leaves every `.env*` out but `.env.example`).
"""
from __future__ import annotations

import re
from pathlib import Path

DEPLOY = "deploy"
_TEMPLATES = Path(__file__).resolve().parents[2] / "templates" / "azure"

#: Settings the app reads that the deployment fills itself, never the owner.
SET_BY_DEPLOYMENT = frozenset({"DATABASE_URL", "NEXTAUTH_URL", "PORT", "NEXT_BASE_PATH", "NEXT_ASSET_PREFIX",
                               "NEXT_PUBLIC_BASE_PATH", "NEXT_DIST_DIR", "FORGE_ENVIRONMENT"})
#: Made fresh by forge-secrets.mjs.
GENERATED = ("NEXTAUTH_SECRET", "AUTH_SECRET", "CRON_SECRET", "SENSITIVE_ENCRYPTION_KEY",
             "VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "POSTGRES_PASSWORD", "FORGE_DB_PASSWORD")
#: Not secret, and the same everywhere.
DEFAULTS = {"AUTH_TRUST_HOST": "true", "VAPID_SUBJECT": "mailto:notifications@example.com",
            "APP_URL": "http://localhost:3000", "DB_HOST": "postgres", "FORGE_DB_SSL": "disable"}

_SETTING = re.compile(r"^\s*(#\s*)?([A-Z][A-Z0-9_]*)=")


def names(slug: str) -> dict[str, str]:
    base = re.sub(r"[^a-z0-9]+", "-", str(slug or "app").lower()).strip("-")[:40] or "app"
    ident = re.sub(r"[^a-z0-9_]", "_", base)
    return {"slug": base, "database": f"app_{ident}"[:63], "role": f"app_{ident}"[:63], "image": f"{base}:latest"}


def env_example(app_dir: Path) -> str:
    """Every setting the application reads, with no value: the generated
    secrets, the defaults, and each integration it declares (with the comment
    that says what it is for), read from its `.env.local` by NAME only."""
    lines = ["# Settings for this application when you run it yourself.",
             "# `node deploy/forge-secrets.mjs` writes deploy/.env from this file with fresh secrets;",
             "# then fill in the integrations below (blank ones are simply not used).",
             "",
             "# Where people open the app — sign-in needs it exactly.",
             f"APP_URL={DEFAULTS['APP_URL']}",
             "",
             "# Made for you by forge-secrets.mjs — keep them: a new SENSITIVE_ENCRYPTION_KEY makes sealed",
             "# values unreadable, a new NEXTAUTH_SECRET signs everyone out.",
             *[f"{k}=" for k in GENERATED],
             "",
             "# The database. `postgres` is the one in docker-compose.yml / k8s/postgres.yaml; for a managed",
             "# server set DB_HOST to its address, FORGE_DB_SSL=require, and POSTGRES_USER/POSTGRES_PASSWORD",
             "# to its administrator (used only by the database step, never by the app).",
             "POSTGRES_USER=postgres",
             f"DB_HOST={DEFAULTS['DB_HOST']}",
             f"FORGE_DB_SSL={DEFAULTS['FORGE_DB_SSL']}",
             "",
             f"AUTH_TRUST_HOST={DEFAULTS['AUTH_TRUST_HOST']}",
             f"VAPID_SUBJECT={DEFAULTS['VAPID_SUBJECT']}",
             ""]
    taken = set(GENERATED) | set(DEFAULTS) | SET_BY_DEPLOYMENT | {"POSTGRES_USER"}
    local = app_dir / ".env.local"
    if local.is_file():
        block: list[str] = []
        for raw in local.read_text("utf-8", errors="replace").splitlines():
            m = _SETTING.match(raw)
            if m:
                key = m.group(2)
                if key not in taken and not key.startswith("FORGE_PREVIEW"):
                    taken.add(key)
                    block.append(f"{key}=")
            elif raw.startswith("#") and "managed by Forge" not in raw and not raw.startswith("# ---"):
                block.append(raw)                       # what an integration is for, in the app's own words
        if any(_SETTING.match(b) for b in block):
            lines += ["# This application's integrations — set the ones you use."] + block
    return "\n".join(lines).rstrip() + "\n"


SECRETS_MJS = r'''// Makes deploy/.env (and deploy/k8s/app.env) from deploy/.env.example, with fresh secrets.
// Run once: `node deploy/forge-secrets.mjs`. A value already in deploy/.env is kept, so running it
// again never changes a secret the deployment already uses.
import { createECDH, randomBytes } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const read = (f) => existsSync(f) ? readFileSync(f, "utf8") : "";
const parse = (text) => Object.fromEntries(text.split("\n").map((l) => /^([A-Z][A-Z0-9_]*)=(.*)$/.exec(l))
  .filter(Boolean).map((m) => [m[1], m[2]]));
const have = parse(read(join(here, ".env")));
const b64url = (b) => b.toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const ecdh = createECDH("prime256v1"); ecdh.generateKeys();
const fresh = {
  NEXTAUTH_SECRET: randomBytes(32).toString("hex"),
  CRON_SECRET: b64url(randomBytes(24)),
  SENSITIVE_ENCRYPTION_KEY: randomBytes(32).toString("base64"),
  VAPID_PUBLIC_KEY: b64url(ecdh.getPublicKey()),
  VAPID_PRIVATE_KEY: b64url(ecdh.getPrivateKey()),
  POSTGRES_PASSWORD: randomBytes(18).toString("hex"),
  FORGE_DB_PASSWORD: randomBytes(18).toString("hex"),
};
fresh.AUTH_SECRET = have.NEXTAUTH_SECRET || fresh.NEXTAUTH_SECRET;
const out = read(join(here, ".env.example")).split("\n").map((line) => {
  const m = /^([A-Z][A-Z0-9_]*)=(.*)$/.exec(line);
  if (!m) return line;
  const [, key, value] = m;
  return `${key}=${have[key] || value || fresh[key] || ""}`;
}).join("\n");
writeFileSync(join(here, ".env"), out, { mode: 0o600 });
writeFileSync(join(here, "k8s", "app.env"), out, { mode: 0o600 });
console.log("Wrote deploy/.env and deploy/k8s/app.env — keep them out of version control.");
'''


def compose(n: dict[str, str]) -> str:
    db, role, image = n["database"], n["role"], n["image"]
    return f"""# Run this application on one machine:
#   node deploy/forge-secrets.mjs        (once — writes deploy/.env)
#   docker compose -f deploy/docker-compose.yml up -d --build
# The database step runs before the app on every `up`: it makes the app's own login
# and database, migrates them in place, and seeds a new database once.
name: {n['slug']}

services:
  postgres:
    # Postgres 16 with pgvector (an embedding field is a vector column).
    image: pgvector/pgvector:pg16
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${{POSTGRES_USER:-postgres}}
      POSTGRES_PASSWORD: ${{POSTGRES_PASSWORD:?run node deploy/forge-secrets.mjs first}}
      POSTGRES_DB: postgres
    volumes:
      - pgdata:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U $${{POSTGRES_USER:-postgres}}"]
      interval: 5s
      timeout: 3s
      retries: 20

  database-step:
    build:
      context: ..
      dockerfile: deploy/Dockerfile
      args:
        NEXT_PUBLIC_APP_URL: ${{APP_URL:-http://localhost:3000}}
    image: ${{IMAGE:-{image}}}
    command: ["/bin/sh", "./deploy/forge-db.sh"]
    env_file: [.env]
    environment:
      FORGE_ADMIN_DATABASE_URL: postgresql://${{POSTGRES_USER:-postgres}}:${{POSTGRES_PASSWORD}}@${{DB_HOST:-postgres}}:5432/postgres
      FORGE_APP_DATABASE_URL: postgresql://{role}:${{FORGE_DB_PASSWORD}}@${{DB_HOST:-postgres}}:5432/{db}
      FORGE_DB_NAME: {db}
      FORGE_DB_ROLE: {role}
      FORGE_ENVIRONMENT: production
    depends_on:
      postgres:
        condition: service_healthy
    restart: "no"

  app:
    image: ${{IMAGE:-{image}}}
    restart: unless-stopped
    env_file: [.env]
    environment:
      DATABASE_URL: postgresql://{role}:${{FORGE_DB_PASSWORD}}@${{DB_HOST:-postgres}}:5432/{db}
      NEXTAUTH_URL: ${{APP_URL:-http://localhost:3000}}
      FORGE_ENVIRONMENT: production
    ports:
      - "${{APP_PORT:-3000}}:3000"
    depends_on:
      database-step:
        condition: service_completed_successfully
    healthcheck:
      test: ["CMD-SHELL", "curl -s -o /dev/null http://localhost:3000/api/health/db || exit 1"]
      interval: 15s
      timeout: 5s
      retries: 10

volumes:
  pgdata:
"""


def k8s(n: dict[str, str]) -> dict[str, str]:
    slug, db, role = n["slug"], n["database"], n["role"]
    secret = f"{slug}-env"
    db_env = f"""            - name: POSTGRES_PASSWORD
              valueFrom: {{secretKeyRef: {{name: {secret}, key: POSTGRES_PASSWORD}}}}
            - name: FORGE_DB_PASSWORD
              valueFrom: {{secretKeyRef: {{name: {secret}, key: FORGE_DB_PASSWORD}}}}
            - name: POSTGRES_USER
              valueFrom: {{secretKeyRef: {{name: {secret}, key: POSTGRES_USER}}}}
            - name: DB_HOST
              valueFrom: {{secretKeyRef: {{name: {secret}, key: DB_HOST}}}}"""
    return {
        "kustomization.yaml": f"""# Kubernetes, with kustomize (built into kubectl):
#   node deploy/forge-secrets.mjs                   (once — writes deploy/k8s/app.env)
#   docker build -f deploy/Dockerfile -t <registry>/{slug}:<tag> --build-arg NEXT_PUBLIC_APP_URL=https://<your-host> .
#   docker push <registry>/{slug}:<tag>             then set `images` below and the host in ingress.yaml
#   kubectl apply -k deploy/k8s
# A managed Postgres: drop postgres.yaml from `resources` and set DB_HOST / FORGE_DB_SSL=require /
# POSTGRES_USER / POSTGRES_PASSWORD (its administrator) in app.env.
apiVersion: kustomize.config.k8s.io/v1beta1
kind: Kustomization
namespace: {slug}
resources:
  - namespace.yaml
  - postgres.yaml
  - app.yaml
  - ingress.yaml
secretGenerator:
  - name: {secret}
    envs: [app.env]
images:
  - name: APP_IMAGE
    newName: registry.example.com/{slug}
    newTag: latest
""",
        "namespace.yaml": f"""apiVersion: v1
kind: Namespace
metadata:
  name: {slug}
""",
        "postgres.yaml": f"""# Postgres 16 with pgvector, for a cluster with no managed database. One replica, its own volume.
apiVersion: v1
kind: Service
metadata:
  name: postgres
spec:
  selector: {{app: postgres}}
  ports: [{{port: 5432, targetPort: 5432}}]
---
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: postgres
spec:
  serviceName: postgres
  replicas: 1
  selector:
    matchLabels: {{app: postgres}}
  template:
    metadata:
      labels: {{app: postgres}}
    spec:
      containers:
        - name: postgres
          image: pgvector/pgvector:pg16
          ports: [{{containerPort: 5432}}]
          env:
            - name: POSTGRES_DB
              value: postgres
            - name: POSTGRES_USER
              valueFrom: {{secretKeyRef: {{name: {secret}, key: POSTGRES_USER}}}}
            - name: POSTGRES_PASSWORD
              valueFrom: {{secretKeyRef: {{name: {secret}, key: POSTGRES_PASSWORD}}}}
            - name: PGDATA
              value: /var/lib/postgresql/data/pgdata
          readinessProbe:
            exec: {{command: ["sh", "-c", "pg_isready -U \\"$POSTGRES_USER\\""]}}
            periodSeconds: 5
          volumeMounts:
            - {{name: data, mountPath: /var/lib/postgresql/data}}
  volumeClaimTemplates:
    - metadata: {{name: data}}
      spec:
        accessModes: [ReadWriteOnce]
        resources: {{requests: {{storage: 10Gi}}}}
""",
        "app.yaml": f"""# ONE REPLICA, REPLACED NOT ROLLED: the app keeps live state in its own memory (a driver's position for
# the people following, open live streams) and ticks its own scheduler every minute, so two copies
# would split the one and double the other. The database step runs as an init container before
# every new version, so a refused migration never starts it and the old data is left as it was.
apiVersion: apps/v1
kind: Deployment
metadata:
  name: {slug}
spec:
  replicas: 1
  strategy: {{type: Recreate}}
  selector:
    matchLabels: {{app: {slug}}}
  template:
    metadata:
      labels: {{app: {slug}}}
    spec:
      initContainers:
        - name: database-step
          image: APP_IMAGE
          imagePullPolicy: IfNotPresent
          command: ["/bin/sh", "./deploy/forge-db.sh"]
          envFrom: [{{secretRef: {{name: {secret}}}}}]
          env:
{db_env}
            - name: FORGE_ADMIN_DATABASE_URL
              value: postgresql://$(POSTGRES_USER):$(POSTGRES_PASSWORD)@$(DB_HOST):5432/postgres
            - name: FORGE_APP_DATABASE_URL
              value: postgresql://{role}:$(FORGE_DB_PASSWORD)@$(DB_HOST):5432/{db}
            - {{name: FORGE_DB_NAME, value: {db}}}
            - {{name: FORGE_DB_ROLE, value: {role}}}
            - {{name: FORGE_ENVIRONMENT, value: production}}
          resources:
            requests: {{cpu: 250m, memory: 512Mi}}
            limits: {{memory: 2Gi}}
      containers:
        - name: app
          image: APP_IMAGE
          imagePullPolicy: IfNotPresent
          ports: [{{containerPort: 3000}}]
          envFrom: [{{secretRef: {{name: {secret}}}}}]
          env:
{db_env}
            - name: DATABASE_URL
              value: postgresql://{role}:$(FORGE_DB_PASSWORD)@$(DB_HOST):5432/{db}
            - name: NEXTAUTH_URL
              valueFrom: {{secretKeyRef: {{name: {secret}, key: APP_URL}}}}
            - {{name: FORGE_ENVIRONMENT, value: production}}
          startupProbe:
            tcpSocket: {{port: 3000}}
            periodSeconds: 5
            failureThreshold: 60
          livenessProbe:
            tcpSocket: {{port: 3000}}
            periodSeconds: 20
          resources:
            requests: {{cpu: 500m, memory: 1Gi}}
            limits: {{memory: 2Gi}}
---
apiVersion: v1
kind: Service
metadata:
  name: {slug}
spec:
  selector: {{app: {slug}}}
  ports: [{{port: 80, targetPort: 3000}}]
""",
        "ingress.yaml": f"""# The app's address. Set the host (and APP_URL in app.env to https://<that host>), and the ingress
# class and TLS issuer your cluster uses.
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: {slug}
  # annotations:
  #   cert-manager.io/cluster-issuer: letsencrypt
spec:
  # ingressClassName: nginx
  tls:
    - hosts: [app.example.com]
      secretName: {slug}-tls
  rules:
    - host: app.example.com
      http:
        paths:
          - path: /
            pathType: Prefix
            backend:
              service: {{name: {slug}, port: {{number: 80}}}}
""",
        ".gitignore": "app.env\n",
    }


def readme(n: dict[str, str], app_name: str) -> str:
    return f"""# Running {app_name} yourself

Everything here runs the same image: `deploy/Dockerfile`, built from the application folder.
Before the app starts, a **database step** (`deploy/forge-db.sh`) makes the app's own database
login and database, migrates them in place, and seeds a **new** database once with the demo
data and logins. A step that refuses a change (data that would not fit) stops there, and the
running version keeps its data as it was.

## First: the settings

```bash
node deploy/forge-secrets.mjs
```

This writes `deploy/.env` (and `deploy/k8s/app.env`) from `deploy/.env.example` with fresh
secrets. Then set `APP_URL` to the address people will open, and fill in the integrations the
app uses (email, payments…). Keep both files out of version control and keep the secrets: a new
`SENSITIVE_ENCRYPTION_KEY` makes sealed values unreadable, a new `NEXTAUTH_SECRET` signs
everyone out.

## Docker Compose (one machine)

```bash
docker compose -f deploy/docker-compose.yml up -d --build
docker compose -f deploy/docker-compose.yml logs -f database-step app
```

The app answers on port 3000 (`APP_PORT` to change it). Put a TLS proxy in front of it for a
public address, and set `APP_URL` to that address.

## Kubernetes

```bash
docker build -f deploy/Dockerfile -t <registry>/{n['slug']}:<tag> --build-arg NEXT_PUBLIC_APP_URL=https://<host> .
docker push <registry>/{n['slug']}:<tag>
# set `images` in deploy/k8s/kustomization.yaml and the host in deploy/k8s/ingress.yaml
kubectl apply -k deploy/k8s
```

With a managed Postgres (RDS, Cloud SQL, Azure Database…): remove `postgres.yaml` from the
kustomization, and in `app.env` set `DB_HOST` to its address, `FORGE_DB_SSL=require`, and
`POSTGRES_USER` / `POSTGRES_PASSWORD` to its administrator. The administrator is used only by
the database step; the app signs in as its own login (`{n['role']}`), which owns its database
and nothing else. Image search needs the `vector` extension allowed on that server.

## What to know

- **One replica.** The app keeps live state in its own memory and runs its own scheduler every
  minute; run exactly one copy (the Kubernetes deployment replaces rather than rolls).
- **The demo logins** seeded into a new database have known passwords: change them, or remove
  those accounts, before real people use the app.
- **A new deployment starts with a new, empty database.** Moving the data of an app already
  published by Forge is a separate step (a dump and restore, with that app's own
  `SENSITIVE_ENCRYPTION_KEY`).
- Uploaded files are stored in the app's database; there is no file volume to keep.
"""


def bundle(app_dir: str | Path, *, slug: str, app_name: str = "Application") -> dict[str, str]:
    """Every deployment file, by its path under the application folder."""
    from services.deploy.azure_provider import db_script
    app = Path(app_dir)
    n = names(slug)
    files = {
        f"{DEPLOY}/Dockerfile": (_TEMPLATES / "Dockerfile.forge").read_text("utf-8"),
        f"{DEPLOY}/Dockerfile.dockerignore": "node_modules\n.next\n.next-*\n.forge-jit\n.forge-check\n.git\n"
                                               ".env\n.env.local\n.env.*.local\ndeploy/.env\ndeploy/k8s/app.env\n",
        f"{DEPLOY}/forge-db.sh": db_script(),
        f"{DEPLOY}/forge-db-admin.mjs": (_TEMPLATES / "forge-db-admin.mjs").read_text("utf-8"),
        f"{DEPLOY}/forge-secrets.mjs": SECRETS_MJS,
        f"{DEPLOY}/.env.example": env_example(app),
        f"{DEPLOY}/.gitignore": ".env\n",
        f"{DEPLOY}/docker-compose.yml": compose(n),
        f"{DEPLOY}/README.md": readme(n, app_name),
    }
    files.update({f"{DEPLOY}/k8s/{name}": text for name, text in k8s(n).items()})
    return files


def app_dir_of(project_dir: str | Path) -> Path:
    """The application folder: `<project>/app` for a Blueprint app, else the project itself."""
    root = Path(project_dir)
    nested = root / "app"
    return nested if (nested / "package.json").is_file() else root


def write(project_dir: str | Path, *, slug: str, app_name: str = "Application") -> list[str]:
    """Write the deployment files into the application folder; their paths there."""
    app = app_dir_of(project_dir)
    written = []
    for rel, text in bundle(app, slug=slug, app_name=app_name).items():
        target = app / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, "utf-8")
        if rel.endswith(".sh"):
            target.chmod(0o755)
        written.append(rel)
    return written


#: What a downloaded export never carries: built output, the editor's scratch,
#: and every settings file but the example — they hold the local database, the
#: app's own keys and the organisation's integration keys.
SKIP_DIRS = frozenset({"node_modules", ".next", ".git", ".forge-jit", ".forge-check"})


#: What the platform keeps beside a Blueprint only to be quicker (the read of an app's words): rebuilt when
#: missing, and nothing of the app's, so a download leaves it out.
CACHE = (".forge", "cache")


def exported(path: Path) -> bool:
    if any(part in SKIP_DIRS or part.startswith(".next-") for part in path.parts):
        return False
    if tuple(path.parts[:2]) == CACHE:
        return False
    name = path.name
    return not (name.startswith(".env") and name != ".env.example")


def zip_bytes(project_dir: str | Path, *, slug: str, app_name: str = "Application", prefix: str = "") -> bytes:
    """The project as a download: its source (`exported`), with the deployment
    files made fresh in the application's `deploy/` folder. `prefix` puts it
    all under one top folder."""
    import io
    import zipfile
    root = Path(project_dir)
    app = app_dir_of(root)
    deploy = {str((app / rel).relative_to(root)): text
              for rel, text in bundle(app, slug=slug, app_name=app_name).items()}
    lead = f"{prefix.strip('/')}/" if prefix else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root)
            if not path.is_file() or not exported(rel) or str(rel) in deploy:
                continue
            zf.write(path, lead + str(rel))
        for rel, text in sorted(deploy.items()):
            info = zipfile.ZipInfo(lead + rel)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if rel.endswith(".sh") else 0o644) << 16
            zf.writestr(info, text)
    return buf.getvalue()


__all__ = ["DEPLOY", "app_dir_of", "bundle", "env_example", "exported", "names", "write", "zip_bytes"]
