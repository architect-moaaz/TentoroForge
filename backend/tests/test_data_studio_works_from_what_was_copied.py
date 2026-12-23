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


def test_a_design_field_kept_in_created_at_is_copied_under_its_own_name(tmp_path, monkeypatch):
    """An app names `createdAt`, stored in `created_at`. The copy held only `created_at`,
    the catalogue dropped `createdAt`, and five board tiles said "has no field createdAt"
    (forge-v3, 2026-12-23). The column is copied under both names now."""
    from services.data_studio import catalogue as C, org as O, store, sync
    from tests.test_data_studio_answers_from_the_apps_data import _doc, _reader

    monkeypatch.setenv("FORGE_STUDIO_DIR", str(tmp_path))
    doc = _doc()
    doc["data"]["entities"][0]["fields"].append({"name": "createdAt", "type": "timestamp"})
    build = lambda: C.build([("ab12", "Claimsdesk", "/x", doc)])           # noqa: E731
    pairs = sync.columns_to_copy(build().record("ab12.claims"), ["id", "claim_number", "created_at"])
    assert ("created_at", "created_at") in pairs and ("created_at", "createdAt") in pairs
    sync.copy_all(ORG, build(), {"ab12": ("postgres://stand-in", "preview")}, reader=_reader)
    assert "createdAt" in store.manifest(ORG)["apps"]["ab12"]["tables"]["claims"]["fields"]

    cat = O.only_what_was_copied(build(), store.manifest(ORG))
    assert cat.record("ab12.claims").field("createdAt") is not None
    out = Q.run(ORG, cat, {"from": CLAIMS, "measures": [{"key": "n", "aggregation": "count"}],
                           "dimensions": [{"field": "createdAt", "bucket": "month"}]})
    from tests.test_data_studio_answers_from_the_apps_data import CLAIMS as CLAIM_ROWS
    assert [r[-1] for r in out["rows"]] == [len(CLAIM_ROWS)]                  # every claim, in the one month it was made

