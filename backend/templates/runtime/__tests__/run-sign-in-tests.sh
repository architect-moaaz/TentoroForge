#!/usr/bin/env bash
# The SHIPPED lib/sign-in.ts and lib/sign-in-guard.ts: providers by name, domains, roles from claims,
# magic tokens as digests; and the sign-in cookies under the app's prefix.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/a-person-signs-in-the-way-the-policy-says.test.mts"
# The guard past the password: the pause, codes, trusted browsers, sessions.
node --experimental-strip-types --no-warnings "$DIR/a-password-is-not-the-whole-way-in.test.mts"
# Who the app is for, asked of Forge before any session (src/auth.ts, lib/forge-door.ts, the request page).
node --experimental-strip-types --no-warnings "$DIR/an-app-is-for-its-own-people.test.mts"
