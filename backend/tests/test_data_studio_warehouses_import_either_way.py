"""Either Data Studio connector module can be imported first (forge-v3 smoke, 2026-12-23): importing `warehouses`
before `sources` used to stop on a half-made module, and the warehouse kinds were registered only one way round."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
KINDS = ("sqlserver", "oracle", "snowflake", "bigquery", "databricks")


@pytest.mark.parametrize("first", ["services.data_studio.warehouses", "services.data_studio.sources"])
def test_the_warehouse_kinds_are_there_whichever_module_comes_first(first):
    code = (f"import {first}\nfrom services.data_studio import sources as S\n"
            f"print(sorted(k for k in {KINDS!r} if k in S.ADAPTERS))")
    got = subprocess.run([sys.executable, "-c", code], cwd=BACKEND, capture_output=True, text=True, timeout=120)
    assert got.returncode == 0, got.stderr[-800:]
    assert got.stdout.strip() == str(sorted(KINDS))


def test_sql_server_is_ready_only_with_microsofts_driver(monkeypatch):
    from services.data_studio import warehouses as W
    monkeypatch.setattr(W, "_has", lambda m: True)
    monkeypatch.setattr(W, "_odbc_has", lambda d: False)
    assert "ODBC Driver 18" in W.SqlServer().needs
    monkeypatch.setattr(W, "_odbc_has", lambda d: d == W.ODBC_DRIVER)
    assert W.SqlServer().needs is None
