"""A person an identity provider brings in is never left with a login and no
record behind it (DITANS, 2026-12-17).

A healthcare professional new to DITANS pressed "Continue with Google" on the
sign-in page. The sign-in page sends no sign-up form, and the Candidate record
has required fields only that form filled (a plan, open to offers, who sees the
profile). The record was refused — "Plan is required" — the login was made
anyway, and the person signed in to their home page answering 403: there was no
record to read.

Now, when a provider makes the account, a required field nobody was asked
starts at rest (a choice at its "not yet" option, else its first; a yes/no at
no), the way `account_initial` starts the fields a process owns. A record that
still cannot be made makes no login: the person is sent to sign up, told why.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FOUNDATION = ROOT / "templates/app-foundation/src"


def _read(rel: str) -> str:
    return (FOUNDATION / rel).read_text()


def _admit_sso() -> str:
    auth = _read("auth.ts")
    return auth[auth.index("async function admitSso"):auth.index("IS THIS SESSION STILL HELD")]


def test_a_provider_made_account_fills_what_nobody_was_asked():
    jit = _admit_sso()
    assert "accountValues(intent.account, email, name, role, { unasked: true })" in jit
    row = _read("lib/account-row.ts")
    assert "opts: { unasked?: boolean } = {}" in row
    assert "recordFrom(input, email, name, opts.unasked === true)" in row
    # Only a required field, only when nobody asked, only what a choice can settle.
    assert "if (f.required && unasked) {" in row


def test_a_record_that_cannot_be_made_makes_no_login():
    jit = _admit_sso()
    refuse = jit.index('return "/login?error=AccountIncomplete";')
    insert = jit.index("tx.insert(users)")
    assert refuse < insert, "the refusal comes before the login is made"
    # The record is written whenever the login is: there is no path with a login and no record.
    assert "await writeAccountRow(tx, created.id, account.values);" in jit
    assert "if (!account.error) await writeAccountRow" not in jit


def test_the_refusal_is_said_in_words():
    sdk = _read("sdk/auth.tsx")
    errors = sdk[sdk.index("const SIGN_IN_ERRORS"):]
    assert "AccountIncomplete:" in errors.split("};")[0]
    assert "sign-up form" in errors.split("};")[0]


def test_the_password_sign_up_still_refuses_a_missing_field():
    # The form asks: a field the person left empty is theirs to fill, not ours to guess.
    signup = (FOUNDATION / "app/api/auth/signup/route.ts").read_text()
    assert "unasked" not in signup


def _resting(fields: list[dict]) -> list:
    """Run the template's own `restingValue` on these fields."""
    node = shutil.which("node")
    if not node:
        pytest.skip("node is not installed")
    row = _read("lib/account-row.ts")
    start = row.index("const AT_REST")
    end = row.index("export function accountValues")
    script = row[start:end] + f"\nconsole.log(JSON.stringify({json.dumps(fields)}.map((f) => restingValue(f) ?? null)));\n"
    out = subprocess.run([node, "--experimental-strip-types", "--input-type=module-typescript", "-e", script],
                         capture_output=True, text=True, timeout=60)
    if out.returncode != 0 and "input-type" in out.stderr:
        pytest.skip("this node cannot run TypeScript")
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_a_choice_starts_at_not_yet_else_first_and_a_yes_no_at_no():
    opts = lambda *vs: [{"label": v, "value": v} for v in vs]  # noqa: E731
    got = _resting([
        {"name": "plan", "kind": "select", "options": opts("Free", "Premium", "Pro")},
        {"name": "profileVisibility", "kind": "select", "options": opts("share_when_apply", "discoverable", "let_verified_find")},
        {"name": "status", "kind": "select", "options": opts("approved", "pending", "rejected")},
        {"name": "openToOffers", "kind": "checkbox"},
        {"name": "licenceNumber", "kind": "text"},
        {"name": "joinedOn", "kind": "date"},
    ])
    assert got == ["Free", "share_when_apply", "pending", False, None, None]
