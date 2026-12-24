"""A field's `maskWhere` masks it only on the rows whose columns hold one of the
named values, and a rule's `visitorsWhere` keeps signed-out visitors to the rows
in the named states. Readers were per column and visitor reads lifted a rule
for every row: on DITANS a confidential employer's name was either masked for
every employer on the public job board or shown for the confidential ones too,
and a signed-out read of a job returned drafts and their agency fees
(2026-12-24). The data engine decides per row; the projection carries the words.
"""
from __future__ import annotations

from pathlib import Path

from services.blueprint.projection import (
    _sealed_fields, ownership_rules, project_ownership_rules, project_sensitive_columns, sensitive_columns,
)

ROLES = [{"id": "ROLE-001", "name": "Organisation Admin", "permissions": ["PERM-1"]},
         {"id": "ROLE-002", "name": "Candidate", "permissions": ["PERM-1"]},
         {"id": "ROLE-003", "name": "Operations", "permissions": ["PERM-1"]}]
PERMS = [{"id": "PERM-1", "action": "read", "subject": "ENTITY-001"}]


def _doc(**name_field):
    return {"roles": ROLES, "permissions": PERMS, "data": {"entities": [{"id": "ENTITY-001", "name": "Organisation",
            "table": "organisations", "fields": [
                {"name": "name", "type": "string", "mask": "full", "readers": ["Operations"], **name_field},
                {"name": "taxId", "type": "string", "mask": "last4", "readers": ["Operations"]},
                {"name": "alwaysConfidential", "type": "boolean"}]}]}}


def test_a_field_masked_on_some_rows_carries_its_condition():
    spec = sensitive_columns(_doc(maskWhere={"alwaysConfidential": True}, ownReaders=["Organisation Admin"]))["Organisation"]["name"]
    assert spec == {"mask": "full", "readers": ["Operations"], "ownReaders": ["Organisation Admin"],
                    "maskWhere": {"alwaysConfidential": True}}


def test_a_field_without_one_is_masked_on_every_row_as_before():
    assert "maskWhere" not in sensitive_columns(_doc())["Organisation"]["name"]
    assert "maskWhere" not in sensitive_columns(_doc(maskWhere={}))["Organisation"]["name"]


def test_a_credential_is_masked_on_every_row_whatever_its_condition():
    doc = {"roles": ROLES, "permissions": PERMS, "data": {"entities": [{"id": "ENTITY-001", "name": "Organisation",
           "table": "organisations", "fields": [{"name": "apiToken", "type": "string", "mask": "full",
                                                 "maskWhere": {"alwaysConfidential": True}}]}]}}
    assert sensitive_columns(doc)["Organisation"]["apiToken"] == {"mask": "full", "readers": []}


def test_a_field_masked_on_some_rows_is_not_sealed():
    # Read in the clear on most rows, searched and sorted by: a seal would make it unfindable everywhere.
    doc = _doc(maskWhere={"alwaysConfidential": True})
    entity = doc["data"]["entities"][0]
    assert _sealed_fields(entity, doc) == {"taxId"}
    assert _sealed_fields(entity, _doc()) == {"name", "taxId"}


def test_the_manifest_the_engine_imports_carries_the_condition(tmp_path: Path):
    project_sensitive_columns(_doc(maskWhere={"alwaysConfidential": True}), tmp_path)
    text = (tmp_path / "src" / "lib" / "sensitive-columns.ts").read_text()
    assert '"maskWhere": {\n        "alwaysConfidential": true\n      }' in text
    assert "maskWhere?: Record<string, unknown>;" in text


def test_a_rebuild_says_a_condition_changed(tmp_path: Path):
    project_sensitive_columns(_doc(), tmp_path)
    res = project_sensitive_columns(_doc(maskWhere={"alwaysConfidential": True}), tmp_path)
    assert "Organisation.name" in res["readersChanged"]
    assert not res["unmasked"]


def _rules(**rule):
    return {"data": {"entities": [{"id": "ENTITY-002", "name": "Job", "table": "jobs", "fields": [
        {"name": "organisationId", "type": "uuid"}, {"name": "status", "type": "string"}]}]},
        "security": {"ownershipRules": [{"entity": "Job", "column": "organisationId", "scope": "user", **rule}]}}


def test_a_rule_that_lets_visitors_read_carries_what_they_read():
    rule = ownership_rules(_rules(reads="visitors", visitorsWhere={"status": ["live"]}))["job"][0]
    assert rule["reads"] == "visitors" and rule["visitorsWhere"] == {"status": ["live"]}
    rule = ownership_rules(_rules(reads="everyone", visitorsWhere={"status": "live"}))["job"][0]
    assert rule["visitorsWhere"] == {"status": "live"}


def test_a_rule_that_lets_no_visitor_in_carries_no_visitor_states():
    assert "visitorsWhere" not in ownership_rules(_rules(visitorsWhere={"status": ["live"]}))["job"][0]
    assert "visitorsWhere" not in ownership_rules(_rules(reads="visitors"))["job"][0]


def test_the_rules_the_engine_imports_say_what_visitors_read(tmp_path: Path):
    project_ownership_rules(_rules(reads="visitors", visitorsWhere={"status": ["live"]}), tmp_path)
    text = (tmp_path / "src" / "lib" / "ownership-rules.ts").read_text()
    assert '"visitorsWhere": {' in text
    assert "visitorsWhere?: Record<string, string | string[]>;" in text
