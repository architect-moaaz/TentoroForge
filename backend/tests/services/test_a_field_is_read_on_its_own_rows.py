"""A field's `ownReaders` read its value on their own rows only, and are never
also readers of every row. Readers were roles alone: on DITANS anyone who
signed up as an employer or agency read every organisation's signatory name,
email, phone and licence files, because the employer's own admin had to read
its own (2026-12-22). The data engine decides which rows are a reader's own
from the entity's scope rule; the projection only says who asks that question.
"""
from __future__ import annotations

from pathlib import Path

from services.blueprint.projection import project_sensitive_columns, sensitive_columns

ROLES = [{"id": "ROLE-001", "name": "Organisation Admin", "permissions": ["PERM-1"]},
         {"id": "ROLE-002", "name": "Candidate", "permissions": ["PERM-1"]},
         {"id": "ROLE-003", "name": "Operations", "permissions": ["PERM-1"]}]
PERMS = [{"id": "PERM-1", "action": "read", "subject": "ENTITY-001"}]


def _doc(**field):
    return {"roles": ROLES, "permissions": PERMS, "data": {"entities": [{"id": "ENTITY-001", "name": "Organisation",
            "table": "organisations", "fields": [{"name": "signatoryEmail", "type": "string", "mask": "email", **field}]}]}}


def _spec(**field):
    return sensitive_columns(_doc(**field))["Organisation"]["signatoryEmail"]


def test_own_readers_are_named_and_read_no_one_elses_rows():
    spec = _spec(readers=["Operations"], ownReaders=["ROLE-001"])
    assert spec == {"mask": "email", "readers": ["Operations"], "ownReaders": ["Organisation Admin"]}


def test_the_records_readers_standing_in_for_the_field_leave_the_own_readers_out():
    # No `readers` of its own: the record's readers govern, less the roles that read their own rows only.
    spec = _spec(ownReaders=["Organisation Admin"])
    assert spec["readers"] == ["Candidate", "Operations"]
    assert spec["ownReaders"] == ["Organisation Admin"]


def test_a_role_named_in_both_lists_reads_its_own_rows_only():
    spec = _spec(readers=["Operations", "Organisation Admin"], ownReaders=["Organisation Admin"])
    assert spec["readers"] == ["Operations"] and spec["ownReaders"] == ["Organisation Admin"]


def test_own_readers_that_name_no_role_change_nothing():
    assert _spec(readers=["Operations"], ownReaders=["Somebody"]) == {"mask": "email", "readers": ["Operations"]}
    assert "ownReaders" not in _spec(readers=["Operations"])


def test_a_credential_is_read_by_no_one_not_even_on_their_own_rows():
    spec = sensitive_columns({"roles": ROLES, "permissions": PERMS, "data": {"entities": [{"id": "ENTITY-001",
            "name": "Organisation", "table": "organisations", "fields": [{"name": "apiToken", "type": "string",
            "mask": "full", "ownReaders": ["Organisation Admin"]}]}]}})["Organisation"]["apiToken"]
    assert spec == {"mask": "full", "readers": []}


def test_the_manifest_the_engine_imports_carries_own_readers(tmp_path: Path):
    project_sensitive_columns(_doc(readers=["Operations"], ownReaders=["Organisation Admin"]), tmp_path)
    text = (tmp_path / "src" / "lib" / "sensitive-columns.ts").read_text()
    assert '"ownReaders": [\n        "Organisation Admin"\n      ]' in text
    assert "ownReaders?: string[];" in text
