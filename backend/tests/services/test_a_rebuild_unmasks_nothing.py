"""Writing an app's sensitive columns again from its Blueprint unmasks nothing.

On a long-lived app the file had drifted from the Blueprint. Written afresh,
DITANS's would have dropped the hand-placed mask on
`Organisation.signatoryConfirmToken`, a column its Blueprint never declared,
and widened readers on 36 columns. Among them, every candidate would have read
the signatory names, emails and ID documents of `OrganisationVerificationRecord`,
because those fields name no readers and fell back to the record's (2026-12-22).

A column the Blueprint does not declare keeps its mask. Readers the record's
readers would widen keep the file's narrower list. A field's own `readers` is a
decision and is followed.
"""
from __future__ import annotations

import json
from pathlib import Path

from services.blueprint.projection import project_sensitive_columns

ROLES = [{"id": "ROLE-001", "name": "Operations", "permissions": ["P-ORG"]},
         {"id": "ROLE-002", "name": "Organisation Admin", "permissions": ["P-ORG"]},
         {"id": "ROLE-003", "name": "Candidate", "permissions": ["P-ORG"]}]
PERMS = [{"id": "P-ORG", "action": "read", "subject": "ENTITY-001"}]


def _doc(readers=None):
    email = {"name": "signatoryEmail", "type": "string", "sensitive": True, "mask": "email"}
    if readers is not None:
        email["readers"] = list(readers)
    return {"roles": ROLES, "permissions": PERMS,
            "data": {"entities": [{"id": "ENTITY-001", "name": "Organisation", "table": "organisations",
                                   "fields": [{"name": "id", "type": "uuid", "primaryKey": True},
                                              {"name": "name", "type": "string"}, email]}]}}


def _write(tmp_path: Path, manifest: dict) -> Path:
    lib = tmp_path / "src" / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    target = lib / "sensitive-columns.ts"
    target.write_text(f"export const SENSITIVE_COLUMNS: Record<string, any> = {json.dumps(manifest)} as const;\n", "utf-8")
    return target


def _manifest(path: Path) -> dict:
    return json.loads(path.read_text("utf-8").split("> = ", 1)[1].rsplit(" as const;", 1)[0])


def test_a_mask_on_a_column_the_blueprint_never_declared_is_kept(tmp_path):
    token = {"mask": "full", "readers": []}
    target = _write(tmp_path, {"Organisation": {"signatoryConfirmToken": token},
                               "organisations": {"signatoryConfirmToken": token,
                                                 "name": {"mask": "full", "readers": []}}})
    result = project_sensitive_columns(_doc(), tmp_path)
    written = _manifest(target)
    assert written["Organisation"]["signatoryConfirmToken"] == token
    assert written["organisations"]["signatoryConfirmToken"] == token
    assert [k for k in result["kept"] if k.endswith(".signatoryConfirmToken")]
    # `name` is declared and the Blueprint masks it no longer: the Blueprint decides, and it is said.
    assert "name" not in written["organisations"]
    assert result["unmasked"] == ["organisations.name"]


def test_readers_only_the_records_readers_would_add_are_held(tmp_path):
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": ["Operations"]}}})
    result = project_sensitive_columns(_doc(), tmp_path)
    assert _manifest(target)["Organisation"]["signatoryEmail"]["readers"] == ["Operations"]
    assert result["readersHeld"] == ["Organisation.signatoryEmail"]
    # The entity's other names were not narrowed by hand, and follow the Blueprint.
    assert "Candidate" in _manifest(target)["organisations"]["signatoryEmail"]["readers"]


def test_a_fields_own_readers_are_followed_even_when_they_widen(tmp_path):
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": ["Operations"]}}})
    result = project_sensitive_columns(_doc(readers=["Operations", "Organisation Admin"]), tmp_path)
    assert _manifest(target)["Organisation"]["signatoryEmail"]["readers"] == ["Operations", "Organisation Admin"]
    assert result["readersHeld"] == [] and result["readersChanged"] == ["Organisation.signatoryEmail"]


def test_a_column_nobody_could_read_gets_its_records_readers(tmp_path):
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": []}}})
    result = project_sensitive_columns(_doc(), tmp_path)
    assert "Operations" in _manifest(target)["Organisation"]["signatoryEmail"]["readers"]
    assert result["readersHeld"] == []


def test_a_rebuild_that_narrows_the_readers_is_followed(tmp_path):
    wide = ["Candidate", "Operations", "Organisation Admin", "Somebody Else"]
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": wide}}})
    result = project_sensitive_columns(_doc(), tmp_path)
    assert "Somebody Else" not in _manifest(target)["Organisation"]["signatoryEmail"]["readers"]
    assert result["readersChanged"] == ["Organisation.signatoryEmail"]


def test_a_first_write_keeps_nothing_and_says_so(tmp_path):
    result = project_sensitive_columns(_doc(), tmp_path)
    assert result["kept"] == [] and result["unmasked"] == [] and result["readersHeld"] == []
    assert "signatoryEmail" in _manifest(tmp_path / "src" / "lib" / "sensitive-columns.ts")["Organisation"]


def test_roles_moved_to_own_readers_leave_the_readers_and_their_own_readers_are_carried(tmp_path, monkeypatch):
    # With #86 the projection takes a field's `ownReaders` out of its `readers`. The app's file
    # still names those roles as readers of every row; the guard follows the narrowing and never
    # puts them back, and `ownReaders` (which the file has never held) is written as projected.
    from services.blueprint import projection
    live = ["Operations", "Organisation Admin"]
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": live}}})
    projected = {"mask": "email", "readers": ["Operations"], "ownReaders": ["Organisation Admin"]}
    monkeypatch.setattr(projection, "sensitive_columns",
                        lambda doc: {"Organisation": {"signatoryEmail": dict(projected)}})
    result = project_sensitive_columns(_doc(), tmp_path)
    assert _manifest(target)["Organisation"]["signatoryEmail"] == projected
    assert result["readersHeld"] == [] and result["readersChanged"] == ["Organisation.signatoryEmail"]


def test_a_held_column_keeps_its_own_readers(tmp_path, monkeypatch):
    from services.blueprint import projection
    target = _write(tmp_path, {"Organisation": {"signatoryEmail": {"mask": "email", "readers": ["Operations"]}}})
    projected = {"mask": "email", "readers": ["Candidate", "Operations"], "ownReaders": ["Organisation Admin"]}
    monkeypatch.setattr(projection, "sensitive_columns",
                        lambda doc: {"Organisation": {"signatoryEmail": dict(projected)}})
    result = project_sensitive_columns(_doc(), tmp_path)
    assert _manifest(target)["Organisation"]["signatoryEmail"] == {
        "mask": "email", "readers": ["Operations"], "ownReaders": ["Organisation Admin"]}
    assert result["readersHeld"] == ["Organisation.signatoryEmail"]
