#!/usr/bin/env bash
# a-json-value-is-resolved-all-the-way-down.test.mts — the SHIPPED workflows/index.ts
# `_resolveValueMap`: templates and $ tokens inside an object or list value are worked out.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-transform-types --no-warnings "$DIR/a-json-value-is-resolved-all-the-way-down.test.mts"
