#!/usr/bin/env bash
# A role's own sign-in rules (`signIn.roleRules`): the authenticator (RFC 4226/6238 vectors),
# backup codes, the sealed secret, password rules per role with the leak check, session limits,
# new-device alerts and pause alerts — and, with no rules, nothing asked of anyone.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
node --experimental-strip-types --no-warnings "$DIR/a-role-signs-in-by-its-own-rules.test.mts"
POLICY=none node --experimental-strip-types --no-warnings "$DIR/a-role-signs-in-by-its-own-rules.test.mts"
