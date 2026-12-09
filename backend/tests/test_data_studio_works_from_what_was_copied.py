"""Data Studio works only from fields its copy holds (forge-v3, 2026-12-09).

An app's design named a label field its database never had; a report grouped by
a link to that record, and Your data, failed with "not in the copy yet — press
Refresh" — which no refresh could fix. Fields the copy lacks are no longer
offered or joined to, and a database error is said as what it is.
"""
from __future__ import annotations

import pytest

from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG

CLAIMS = {"record": "ab12.claims"}


def test_a_field_the_database_lacks_is_never_offered_nor_joined_to(tmp_path, monkeypatch):
    from services.data_studio import catalogue as C, org as O, store, sync
    from tests.test_data_studio_answers_from_the_apps_data import _doc, _reader

    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    doc = _doc()
    carrier = doc["data"]["entities"][1]
    carrier["fields"].append({"name": "fullName", "type": "string"})      # in the design, not in the database
    carrier["labelField"] = "fullName"
    build = lambda: C.build([("ab12", "Claimsdesk", "/x", doc)])           # noqa: E731
    sync.copy_all(ORG, build(), {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)

    raw = build()                                                          # as it was: the join reads a missing column
    with pytest.raises(Q.QueryProblem) as e:
        Q.run(ORG, raw, {"from": CLAIMS, "dimensions": [{"field": "carrierId"}]})
    assert "Refresh" not in str(e.value) and "Full name" in str(e.value)

    cat = O.only_what_was_copied(build(), store.manifest(ORG))            # what Data Studio now works from
    assert cat.record("ab12.carriers").field("fullName") is None
    assert cat.record("ab12.claims").field("claimantBankAccount").sensitive   # sensitive fields stay, locked
    out = Q.run(ORG, cat, {"from": CLAIMS, "dimensions": [{"field": "carrierId"}], "sort": {"by": "carrierId", "order": "asc"}})
    assert sorted(r[0] for r in out["rows"]) == ["DB Schenker", "MSC", "Maersk Line"]    # names, from the next label field
