"""Sign-up holds the app's password rules and never takes what only the server writes.

DITANS (2026-12-01): the sign-up page asked for eight characters with an
uppercase letter, a number and a symbol while the route took any six; and a
re-projected account.ts would have let a sign-up set seven fields the phone-code
route alone writes (its secret, attempts, the time the number was proved).
"""
from __future__ import annotations

import json

from services.blueprint import account_model as am
from services.blueprint.projection import password_rules, project_sign_in, sign_in_policy


def _doc(rules=None) -> dict:
    sign_in = {"password": True}
    if rules is not None:
        sign_in["passwordRules"] = rules
    return {
        "security": {"signIn": sign_in, "signupRole": "ROLE-001"},
        "roles": [{"id": "ROLE-001", "name": "Candidate"}],
        "data": {"entities": [{"id": "ENT-001", "name": "Candidate", "account": True, "fields": [
            {"name": "id", "type": "uuid", "primaryKey": True},
            {"name": "fullName", "type": "string", "required": True},
            {"name": "headline", "type": "string"},
            {"name": "verifyCodeSecret", "type": "string"},
            {"name": "phoneVerifiedAt", "type": "timestamp"},
            {"name": "phoneCodeAttempts", "type": "integer"},
        ]}]},
        "workflows": [], "pages": [],
    }


def test_default_rules_need_eight_characters():
    assert sign_in_policy(_doc())["passwordRules"] == {
        "minLength": 8, "maxLength": 128, "upper": False, "lower": False, "number": False, "symbol": False}


def test_declared_rules_are_projected():
    rules = sign_in_policy(_doc({"minLength": 10, "upper": True, "number": True, "symbol": True}))["passwordRules"]
    assert rules == {"minLength": 10, "maxLength": 128, "upper": True, "lower": False, "number": True, "symbol": True}


def test_lengths_stay_sane():
    assert password_rules({"minLength": 3})["minLength"] == 6
    assert password_rules({"minLength": 20, "maxLength": 10})["maxLength"] == 20


def test_policy_file_carries_the_rules(tmp_path):
    project_sign_in(_doc({"symbol": True}), tmp_path)
    text = (tmp_path / "src/lib/sign-in-policy.ts").read_text()
    assert "passwordRules?: PasswordRules" in text and '"symbol": true' in text


def test_server_written_fields_are_never_asked(tmp_path):
    lib = tmp_path / "src" / "lib"
    lib.mkdir(parents=True)
    (lib / "server-written.ts").write_text(
        'export const SERVER_WRITTEN: Record<string, readonly string[]> = {\n'
        '  candidates: [\n    "verifyCodeSecret", "verifyCodeSecret_encrypted",\n    "phoneVerifiedAt", "phoneCodeAttempts",\n  ],\n'
        '  jobs: ["headline"],\n};\n')
    assert am.server_written(tmp_path, "Candidate") == {
        "verifyCodeSecret", "verifyCodeSecret_encrypted", "phoneVerifiedAt", "phoneCodeAttempts"}
    am.project_account(_doc(), tmp_path)
    text = (lib / "account.ts").read_text()
    account = json.loads(text.split("export const ACCOUNT: ")[1].split("= ", 1)[1].split(";\n\n")[0])
    assert [f["name"] for f in account["fields"]] == ["fullName", "headline"]


def test_an_app_without_a_list_gets_the_empty_one(tmp_path):
    am.project_account(_doc(), tmp_path)
    text = (tmp_path / "src/lib/server-written.ts").read_text()
    assert "SERVER_WRITTEN: Record<string, readonly string[]> = {}" in text
    assert "verifyCodeSecret" in (tmp_path / "src/lib/account.ts").read_text()   # nothing listed, nothing taken out


def test_the_apps_own_list_is_never_overwritten(tmp_path):
    lib = tmp_path / "src" / "lib"
    lib.mkdir(parents=True)
    own = 'export const SERVER_WRITTEN = { Candidate: ["phoneVerifiedAt"] };\n'
    (lib / "server-written.ts").write_text(own)
    am.project_account(_doc(), tmp_path)
    assert (lib / "server-written.ts").read_text() == own
    assert "phoneVerifiedAt" not in (lib / "account.ts").read_text().split("ACCOUNT_INITIAL")[0]
