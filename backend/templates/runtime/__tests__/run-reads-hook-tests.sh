#!/usr/bin/env bash
# What the application hides from a reader (src/lib/app-hooks/reads.ts), in the
# SHIPPED data engine and routes over a real Postgres: what is proved here is
# SQL, which no stand-in answers for. Needs Postgres's own programs and a built
# app's node_modules (drizzle-orm, postgres); without either it says so and is
# not run.
#   FORGE_TEST_MODULES=<app>/node_modules  ./run-reads-hook-tests.sh
set -e
export LC_ALL=C
DIR="$(cd "$(dirname "$0")" && pwd)"
if [ -z "$FORGE_TEST_MODULES" ] || [ ! -d "$FORGE_TEST_MODULES/drizzle-orm" ] || [ ! -d "$FORGE_TEST_MODULES/postgres" ]; then
  echo "SKIPPED: set FORGE_TEST_MODULES to the node_modules of a built app"; exit 0
fi
BIN=""
for d in "$(dirname "$(command -v postgres 2>/dev/null || echo /nowhere/x)")" /opt/homebrew/opt/postgresql@*/bin /usr/lib/postgresql/*/bin; do
  if [ -x "$d/initdb" ] && [ -x "$d/postgres" ]; then BIN="$d"; fi
done
if [ -z "$BIN" ]; then echo "SKIPPED: no Postgres programs on this machine"; exit 0; fi
OUT="$(mktemp -d /tmp/reads-hook-pg.XXXXXX)"
PORT="${FORGE_TEST_PG_PORT:-55441}"
trap '"$BIN/pg_ctl" -D "$OUT/data" -m immediate stop >/dev/null 2>&1; rm -rf "$OUT"' EXIT
"$BIN/initdb" -D "$OUT/data" -U postgres -A trust --locale=C -E UTF8 >/dev/null
"$BIN/pg_ctl" -D "$OUT/data" -o "-p $PORT -k $OUT -c listen_addresses=127.0.0.1" -l "$OUT/log" -w start >/dev/null
FORGE_TEST_PG="postgres://postgres@127.0.0.1:$PORT/postgres" \
  node --experimental-transform-types --no-warnings "$DIR/what-the-application-hides.pg.test.mts"
