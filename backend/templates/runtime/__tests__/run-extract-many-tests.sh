#!/usr/bin/env bash
# Runs the ai_identify_product handler test. Bundles ai-extract-many.test.mts
# with esbuild, aliasing the two dynamic-imported modules (@/lib/integrations/resolver
# and @anthropic-ai/sdk) to the local stubs so the handler runs end-to-end without
# a real SDK or key. Exits non-zero on assertion failure.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN="${ESBUILD_BIN:-$(cd "$DIR/../../../.." && pwd)/node_modules/.bin}"
"$BIN/esbuild" "$DIR/ai-extract-many.test.mts" \
  --bundle --platform=node --format=esm \
  --alias:@/lib/integrations/resolver="$DIR/ai-stub-resolver.mts" \
  --alias:@anthropic-ai/sdk="$DIR/ai-stub-anthropic.mts" \
  --outfile=/tmp/ai-extract-many-test.mjs >/dev/null 2>&1
node /tmp/ai-extract-many-test.mjs
