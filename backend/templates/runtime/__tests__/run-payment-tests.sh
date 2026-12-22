#!/usr/bin/env bash
# The SHIPPED payments modules: every gateway's signature and events, its API
# calls, units, routing, the ledger's moves, subscription access, the stand-in.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/a-payment-is-believed-only-from-a-signed-event.test.mts"
node --experimental-strip-types --no-warnings "$DIR/every-gateway-is-believed-only-from-itself.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-refund-is-for-what-it-says.test.mts"
node --experimental-strip-types --no-warnings "$DIR/tamara-is-paid-only-when-tamara-says-so.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-process-from-before-the-gateways-still-hears.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-payer-who-never-came-back-is-still-paid-for.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-saved-card-is-charged-only-as-stripe-says.test.mts"
node --experimental-strip-types --no-warnings "$DIR/the-saved-card-steps-check-what-they-are-given.test.mts"
