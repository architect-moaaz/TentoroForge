#!/usr/bin/env bash
# a-password-meets-the-apps-rules.test.mts — the SHIPPED password-rules.ts, with
# the default policy and with the rules DITANS's lab asks for.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-transform-types --no-warnings "$DIR/a-password-meets-the-apps-rules.test.mts"
RULES=lab node --experimental-transform-types --no-warnings "$DIR/a-password-meets-the-apps-rules.test.mts"
