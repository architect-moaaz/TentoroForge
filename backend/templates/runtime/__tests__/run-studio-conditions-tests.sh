#!/usr/bin/env bash
# A Data Studio report run by the app itself: conditions, the median, Studio's periods.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-transform-types --no-warnings "$DIR/studio-conditions-in-the-app.test.mts"
