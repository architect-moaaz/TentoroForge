#!/usr/bin/env bash
# send-email-says-when-it-did-not-send.test.mts — the SHIPPED
# workflows/index.ts `send_email` handler against a stubbed provider, a
# stubbed secret resolver and the projected connection map. Checks the four
# outcomes a step can have and that only the connected one claims a send;
# the files a message carries; and Microsoft 365 through Microsoft Graph, as
# the application itself and as one signed-in mailbox.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/send-email-says-when-it-did-not-send.test.mts"
node --experimental-strip-types --no-warnings "$DIR/an-email-carries-its-files.test.mts"
node --experimental-strip-types --no-warnings "$DIR/an-email-goes-through-microsoft-365.test.mts"
node --experimental-strip-types --no-warnings "$DIR/an-email-goes-from-a-signed-in-microsoft-365-mailbox.test.mts"
