"""An answering connection reads the copy and nothing else (2026-12-16).

Behind the bound parameters there is a second wall: DuckDB can read any file the server can (`read_text`), write
files, attach databases and load extensions, so a connection that answers a question is locked to the studio folder
before it runs anything. Also: text a person types stays data, whatever it looks like."""
from __future__ import annotations

import duckdb
import pytest

from services.data_studio import query as Q
from tests.test_data_studio_answers_from_the_apps_data import ORG, copied, _cat  # noqa: F401 — the fixture


def _locked(tmp_path):
    con = duckdb.connect()
    Q.register(con, {"tables": {}, "setup": []})
    return con


@pytest.mark.parametrize("sql", [
    "SELECT * FROM read_text('/etc/hosts')",
    "SELECT * FROM read_csv('/etc/hosts')",
    "SELECT * FROM read_parquet('/etc/hosts')",
    "SELECT * FROM glob('/etc/*')",
    "COPY (SELECT 1) TO '/tmp/data-studio-pwn.csv'",
    "ATTACH '/tmp/data-studio-evil.db'",
    "INSTALL httpfs",
    "SET enable_external_access=true",
    "SET allowed_directories=['/']",
    "SET lock_configuration=false",
])
def test_nothing_outside_the_copy_can_be_read_written_or_switched_on(sql, copied):
    con = _locked(None)
    with pytest.raises(duckdb.Error):
        con.execute(sql).fetchall()
    import os
    assert not os.path.exists("/tmp/data-studio-pwn.csv") and not os.path.exists("/tmp/data-studio-evil.db")


def test_the_copy_itself_still_reads(copied):
    cat, _ = copied
    out = Q.run(ORG, cat, {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}]})
    assert out["rows"] == [[4]]


def test_a_live_source_connection_is_not_locked_because_it_needs_the_network(copied):
    con = duckdb.connect()
    Q.register(con, {"tables": {}, "setup": ["SELECT 1"]})          # any setup: a bucket or a live source
    assert con.execute("SELECT * FROM read_text('/etc/hosts')").fetchall()        # still able (as it must be to reach out)


HOSTILE = ["x') UNION SELECT content FROM read_text('/etc/hosts') --", "'; DROP TABLE claims; --",
           "\" OR 1=1 --", "Open' OR '1'='1", "%' ; COPY (SELECT 1) TO '/tmp/data-studio-pwn.csv' --",
           "${jndi:ldap://x}", "{{7*7}}", "../../../../etc/passwd", "\x00", "💥" * 50]


@pytest.mark.parametrize("evil", HOSTILE)
def test_typed_text_is_only_ever_data(evil, copied):
    import os
    cat, _ = copied
    for q in (
        {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "where": [{"field": "status", "op": "is", "value": evil}]},
        {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "where": [{"field": "claimNumber", "op": "contains", "value": evil}]},
        {"from": {"record": "ab12.claims"}, "measures": [{"key": "n", "aggregation": "count"}], "where": [{"field": "status", "op": "in", "value": [evil, "Open"]}]},
    ):
        try:
            out = Q.run(ORG, cat, q)
        except Q.QueryProblem:
            continue                                            # refused in words is fine
        assert out["rows"] in ([[0]], [[1]], [[]]) or out["rows"][0][0] in (0, 1)
        assert "root:" not in str(out)                          # nothing from a server file
    assert not os.path.exists("/tmp/data-studio-pwn.csv")
