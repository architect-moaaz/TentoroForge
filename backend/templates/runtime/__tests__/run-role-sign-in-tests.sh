#!/usr/bin/env bash
# A role's own sign-in rules (`signIn.roleRules`): the authenticator (RFC 4226/6238 vectors),
# backup codes, the sealed secret, password rules per role with the leak check, session limits,
# new-device alerts and pause alerts — and, with no rules, nothing asked of anyone.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/a-role-signs-in-by-its-own-rules.test.mts"
POLICY=none node --experimental-strip-types --no-warnings "$DIR/a-role-signs-in-by-its-own-rules.test.mts"
# authorize() itself (src/auth.ts): codes reach the pause, a paused link, one-use tickets, a new secret each
# set-up, the organisation's role, a company provider, an unreadable secret, the reset's order.
node --experimental-strip-types --no-warnings "$DIR/a-sign-in-is-held-by-authorize.test.mts"
# A membership list that cannot be read throws on the sign-in path (strict), never reads as none.
node --experimental-strip-types --no-warnings "$DIR/a-membership-read-that-fails-is-not-none.test.mts"
