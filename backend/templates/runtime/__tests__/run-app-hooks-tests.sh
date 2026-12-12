#!/usr/bin/env bash
# The application's message seam: the SHIPPED
# workflows/index.ts asking src/lib/app-hooks/messages.ts before a message
# step sends (set_account_access runs in run-invite-tests.sh).
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/an-automated-message-is-the-applications-to-tune.test.mts"
node --experimental-strip-types --no-warnings "$DIR/an-event-starts-and-resumes-only-what-the-application-allows.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-payment-and-a-subscription-name-who-acted.test.mts"
node --experimental-strip-types --no-warnings "$DIR/a-file-is-asked-about-as-the-record-it-belongs-to.test.mts"
node --experimental-strip-types --no-warnings "$DIR/an-email-is-laid-out-by-the-application.test.mts"
