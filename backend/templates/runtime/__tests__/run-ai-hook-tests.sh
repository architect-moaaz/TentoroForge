#!/usr/bin/env bash
# The application's say over its AI steps (src/lib/app-hooks/ai.ts). Bundles the
# test with esbuild, aliasing the dynamic imports (the key resolver, the SDK and
# the application's hook) to local stubs. Exits non-zero on a failure.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="${ESBUILD_BIN:-$(cd "$DIR/../../../.." && pwd)/node_modules/.bin}"
"$BIN/esbuild" "$DIR/an-ai-step-is-the-applications-to-pause.test.mts" \
  --bundle --platform=node --format=esm \
  --alias:@/lib/integrations/resolver="$DIR/ai-stub-resolver.mts" \
  --alias:@anthropic-ai/sdk="$DIR/ai-stub-anthropic.mts" \
  --alias:@/lib/app-hooks/ai="$DIR/ai-stub-app-hooks.mts" \
  --outfile=/tmp/ai-hook-test.mjs >/dev/null
node /tmp/ai-hook-test.mjs
