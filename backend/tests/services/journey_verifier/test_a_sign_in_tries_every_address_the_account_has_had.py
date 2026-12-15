"""A journey that saves the account's email moves it admin -> A, and a retry or a second size moves it A -> B. If the second save did
not take, the note names B while the account is still A, and a sign-in that tried only the note's address and the original never
tried A: every phone journey (all sign in as this account) failed with "email and password do not match" (taskMate, 2026-12-02).
The note now keeps every address the account has had, and the sign-in and the page check try each."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from services.blueprint import page_review as pr
from services.journey_verifier import emitter

TS = Path(emitter.__file__).read_text(encoding="utf-8")


def test_the_note_keeps_every_address_and_the_sign_in_tries_each():
    assert 'const HISTORY = "__all__"' in TS and "function knownEmails(original: string)" in TS
    assert "knownEmails(step.email).find((e) => !tried.has(e))" in TS            # each address is tried once, not just two
    assert TS.count("rememberEmail(before, mail)") == 3                          # the three forms still record the change
    assert "all[original] = [...new Set([...(all[original] || [original]), from, to])]" in TS


def test_the_page_check_tries_every_address_newest_first_and_the_original_last(tmp_path):
    (tmp_path / "journeys").mkdir()
    note = {pr.ADMIN_EMAIL: "b@example.com", "__all__": {pr.ADMIN_EMAIL: [pr.ADMIN_EMAIL, "a@example.com", "b@example.com"]}}
    (tmp_path / "journeys" / ".test-credentials.json").write_text(json.dumps(note), encoding="utf-8")
    assert pr.admin_emails(tmp_path) == ["b@example.com", "a@example.com", pr.ADMIN_EMAIL]


def test_an_old_note_without_a_history_still_reads(tmp_path):
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / ".test-credentials.json").write_text(json.dumps({pr.ADMIN_EMAIL: "journey@example.com"}), encoding="utf-8")
    assert pr.admin_emails(tmp_path) == ["journey@example.com", pr.ADMIN_EMAIL]
    assert pr.admin_emails(None) == [pr.ADMIN_EMAIL]


@pytest.mark.skipif(not shutil.which("node"), reason="node is needed to run the note's own code")
def test_the_notes_own_code_remembers_a_chain_and_offers_every_address(tmp_path):
    """The TypeScript that writes and reads the note, cut out of the driver and run as it is: admin -> A -> B offers B, A, admin."""
    start, end = TS.index("const credsFile ="), TS.index("// A SIGN-IN IS DONE ONCE PER COPY")
    nl = chr(10)
    script = tmp_path / "note.ts"
    script.write_text('import * as fs from "node:fs";' + nl + "process.env.JOURNEY_CREDS_FILE = " + json.dumps(str(tmp_path / "note.json")) + ";" + nl
                      + TS[start:end] + nl
                      + "rememberEmail('admin@example.com','a@example.com');rememberEmail('a@example.com','b@example.com');" + nl
                      + "console.log(JSON.stringify(knownEmails('admin@example.com')));" + nl, encoding="utf-8")
    out = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-600:]
    assert json.loads(out.stdout.strip().splitlines()[-1]) == ["b@example.com", "a@example.com", "admin@example.com"]
