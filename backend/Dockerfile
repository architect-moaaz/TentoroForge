FROM python:3.12-slim AS base

WORKDIR /app

# Install system dependencies.
# `git` is required at runtime: every generated app is committed to its
# own git repo (services/git_service.py) so History reflects real state.
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc libpq-dev git curl ca-certificates gnupg xz-utils && \
    rm -rf /var/lib/apt/lists/*

# Node.js 20 LTS — required by preview.start_preview() which spawns
# `npx next dev` for each project's live-editor preview. Without Node
# in the image, the visual editor's iframe has nothing to load and
# gives 404 in the platform UI (bug B-013).
#
# Using the official prebuilt tarball rather than the NodeSource apt repo
# — the latter sometimes fails on new Debian codenames (`nodistro`) that
# aren't yet in NodeSource's index, and pinning here means the CI image
# stays reproducible across Debian upgrades.
ARG NODE_VERSION=20.18.1
RUN ARCH=$(dpkg --print-architecture) && \
    case "$ARCH" in \
      amd64) NODE_ARCH=x64 ;; \
      arm64) NODE_ARCH=arm64 ;; \
      *) echo "unsupported arch: $ARCH" >&2; exit 1 ;; \
    esac && \
    curl -fsSL "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${NODE_ARCH}.tar.xz" \
      -o /tmp/node.tar.xz && \
    tar -xJf /tmp/node.tar.xz -C /usr/local --strip-components=1 --no-same-owner && \
    rm /tmp/node.tar.xz && \
    node --version && npm --version

# THE RULE LAB'S BUNDLER. The rules editor's "Test it", a decision table's
# check and the fold of a workflow's copy of a rule run the app's own rules
# engine, bundled with esbuild (services/blueprint/rule_lab.py). On a
# checkout it is the repository's node_modules; this image has no repository
# root, so without this the lab answered "unavailable" on forge-v3 (PR #29).
# Pinned to the repository's own version; on the PATH, where rule_lab finds it.
ARG ESBUILD_VERSION=0.27.7
RUN npm install -g --no-audit --no-fund "esbuild@${ESBUILD_VERSION}" && esbuild --version

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# DATA STUDIO'S WAREHOUSE DRIVERS (services/data_studio/warehouses.py): Oracle, Snowflake, BigQuery and Databricks
# read with these alone. SQL Server's pyodbc needs unixODBC (here) and Microsoft's "ODBC Driver 18 for SQL Server",
# which is installed only by accepting Microsoft's licence, so it is not here: until it is, SQL Server says it needs
# its driver. Kept apart from requirements.txt so a machine without them runs the rest unchanged.
RUN apt-get update && apt-get install -y --no-install-recommends unixodbc && rm -rf /var/lib/apt/lists/*
COPY requirements-warehouses.txt .
RUN pip install --no-cache-dir -r requirements-warehouses.txt

# THE BROWSER THE BUILD LOOKS AT PAGES WITH. `page_look` renders every page
# as it is written and `page_review` every page of the built app, both in
# headless Chromium through Playwright; without the browser in the image
# every look is "unavailable" and pages ship unseen, as they did before it.
# Installed to a path the non-root user below can read (the default is
# root's own cache). The system libraries are named here rather than by
# `playwright install --with-deps`: Playwright 1.49 does not know Debian 13
# (this image's base) and falls back to Ubuntu 20.04's package names, two of
# which do not exist, so the install fails (forge-v3, 2026-09-24). The list
# was proven on python:3.12-slim: apt finds every one and Chromium launches.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
      libnss3 libnspr4 libatk1.0-0t64 libatk-bridge2.0-0t64 libatspi2.0-0t64 libcups2t64 libdbus-1-3 \
      libdrm2 libgbm1 libglib2.0-0t64 libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
      libpango-1.0-0 libcairo2 libasound2t64 libx11-6 libxcb1 libxext6 libxi6 libxtst6 libfontconfig1 \
      fonts-liberation fonts-unifont fonts-noto-color-emoji && \
    rm -rf /var/lib/apt/lists/* && \
    playwright install chromium && chmod -R a+rX /ms-playwright

# THE REVIEW'S BROWSER SCRIPT IS NODE. Verify & fix clicks through a running
# app with `scripts/page_shots.mjs`, which imports the npm `playwright`; the
# image had only the Python one, so it said "Playwright is not installed" on
# forge-v3 (2026-10-01). Installed at the Python package's own version, which
# drives the same Chromium build already in /ms-playwright — nothing more is
# downloaded.
#
# THE JOURNEYS NEED MORE THAN THE SCREENSHOTS DO. Verify & fix also walks an app's journeys
# (`journey_verifier/emitter.py`: `driver.spec.ts`), a Playwright TEST file that imports
# `@playwright/test` and, to count rows in the app's database, `postgres`. Neither was in this image,
# so the journeys could not start here. They go in the same folder, at the same version, so they use
# the same Chromium; `journey_verifier/harness.py` links the folder in beside an app's journeys.
RUN mkdir -p /opt/review-node && cd /opt/review-node && echo '{"private": true}' > package.json && \
    PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1 npm install --no-audit --no-fund --no-package-lock \
      "playwright@$(python -c 'import importlib.metadata as m; print(m.version("playwright"))')" \
      "@playwright/test@$(python -c 'import importlib.metadata as m; print(m.version("playwright"))')" postgres && \
    chmod -R a+rX /opt/review-node
ENV FORGE_PLAYWRIGHT_MODULES=/opt/review-node/node_modules

# Copy application code
COPY . .

# WHAT THE EDITOR'S SCRIPTS IMPORT, WHERE NODE LOOKS FOR IT. `static/*.mjs`
# parse and rewrite a page's React source with @babel/parser; on a developer's
# machine those resolve from the repo root's node_modules, and in this image
# there is no repo root — so every attempt to open a page in the editor
# answered "Cannot find package '@babel/parser'" (UAT, both stacks).
RUN cd /app/static && npm install --omit=dev --no-audit --no-fund --no-package-lock

# THE WORDS READER IS NODE TOO. `services/drawn/words.mjs` reads the words an app's screens show with the
# TypeScript parser (App settings -> Languages, Smith's translate_words). Same reason as above: declared beside
# it in services/drawn/package.json, installed here, and asked once so an image that cannot read words fails
# its build instead of every Languages page (forge-v3, 2026-12-28).
RUN cd /app/services/drawn && npm install --omit=dev --no-audit --no-fund --no-package-lock --ignore-scripts \
      --cache /tmp/npm-words && rm -rf /tmp/npm-words && \
    echo '[{"id":"a","code":"const x = <p>{t({ en: \"Hi\", ar: \"x\" })}</p>;"}]' | node words.mjs --said \
      | grep -qF '"said":[{"en":"Hi","ar":"x"}]'

# The lab's bundle, made once here and checked to answer: the first "Test it"
# does not wait for it, and an image whose lab cannot run fails its build.
RUN esbuild scripts/rules/lab.ts --bundle --platform=node --format=cjs \
      --outfile=scripts/rules/lab.cjs --log-level=error && \
    echo '{"op":"batch","conditions":[],"saves":[]}' | node scripts/rules/lab.cjs | grep -q '"conditions"'

# Create output directory
RUN mkdir -p /app/output

# Non-root user
RUN adduser --disabled-password --gecos '' appuser && \
    chown -R appuser:appuser /app
USER appuser

# DATA STUDIO'S LIVE SOURCES NEED DUCKDB'S EXTENSIONS, AND A RUNNING CONTAINER SHOULD NOT DOWNLOAD THEM.
# Reading a bucket, or a Postgres/MySQL database in place, runs `INSTALL httpfs / postgres / mysql`, which fetches
# from extensions.duckdb.org the first time. A production container with no outbound route there (or a flaky one)
# would answer "a live source could not be opened" the first time anyone asked. Installed here, as the user that
# runs the app (extensions live under that user's home), at the DuckDB version pinned in requirements.txt, so
# the runtime `INSTALL` finds them and does nothing. Not fatal: live sources are optional, and a build must not
# stop for a host that is down; the warning says what to do.
RUN python -c "import duckdb; c = duckdb.connect(); [(c.execute('INSTALL ' + e), c.execute('LOAD ' + e)) for e in ('httpfs', 'postgres', 'mysql')]; print('duckdb extensions ready')" \
    || echo "WARNING: DuckDB extensions were not installed into the image; Data Studio's live sources will download them on first use."

EXPOSE 6500

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:6500/health')" || exit 1

# Migrate then serve. `alembic upgrade head` is idempotent — safe to
# re-run on every container start, and prevents "fresh disk boots
# without schema" surprises on new instances.
#
# A BUSY WORKER IS NOT A DEAD ONE. uvicorn's supervisor pings each worker and
# kills one that has not answered in `--timeout-worker-healthcheck` seconds
# (default 5). With three apps compiling at once (load 23 on four cores) a
# worker answered late, was killed and respawned, and the Smith turn it was
# running — a tester's post-build trials — vanished with no end in its ledger
# (forge-v3, 2026-10-09 10:40, "Child process [9] died"). A worker that is
# truly hung still goes, after a minute instead of five seconds.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn main:app --host 0.0.0.0 --port 6500 --workers 2 --timeout-worker-healthcheck 60 --timeout-graceful-shutdown 30"]
