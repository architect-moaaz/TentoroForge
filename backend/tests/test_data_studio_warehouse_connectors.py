"""Warehouse connectors (spec §8.1): SQL Server, Oracle, Snowflake, BigQuery, Databricks.

NOT TESTED AGAINST A REAL ACCOUNT. Each driver is stood in by a fake that answers as the real one documents; what is
proven here is what is ours: a server without the driver says so as before, a server with it lists and reads tables,
every name is checked, the address is checked before any connection, nothing is ever written, and a login typed in never
comes back in a message."""
from __future__ import annotations

import importlib.machinery
import sys
import types

import pytest

from services.data_studio import sources as S


def _module(monkeypatch, dotted: str, **attrs):
    """Put a fake module (and its parents) where `import` and `find_spec` find it."""
    parts = dotted.split(".")
    for i in range(len(parts)):
        name = ".".join(parts[: i + 1])
        if name not in sys.modules:
            m = types.ModuleType(name)
            m.__spec__ = importlib.machinery.ModuleSpec(name, None)
            m.__path__ = []
            monkeypatch.setitem(sys.modules, name, m)
    mod = sys.modules[dotted]
    if dotted == "pyodbc":                  # the stand-in server has Microsoft's driver, as a ready one would
        attrs.setdefault("drivers", lambda: ["ODBC Driver 18 for SQL Server"])
    for k, v in attrs.items():
        setattr(mod, k, v)
    if len(parts) > 1:
        setattr(sys.modules[".".join(parts[:-1])], parts[-1], mod)
    return mod


class Cur:
    def __init__(self, con): self.con, self.description, self.rows = con, None, []

    def execute(self, sql, params=()):
        self.con.log.append((sql, params))
        for needle, (names, rows) in self.con.answers.items():
            if needle in sql:
                self.description, self.rows = [(n,) for n in names], list(rows)
                return
        self.description, self.rows = [("x",)], [(1,)]

    def fetchmany(self, n): return self.rows[:n]
    def close(self): pass


class Con:
    def __init__(self, answers): self.answers, self.log, self.closed = answers, [], False
    def cursor(self): return Cur(self)
    def close(self): self.closed = True


def _tables(log):
    return " ".join(q for q, _ in log)


SQLSERVER = {"host": "93.184.216.34", "database": "d", "user": "u", "password": "p;w}d"}
WH_CASES = [
    ("sqlserver", "pyodbc", "connect", SQLSERVER),
    ("oracle", "oracledb", "connect", {"host": "93.184.216.34", "service": "S", "user": "scott", "password": "tiger99"}),
    ("snowflake", "snowflake.connector", "connect", {"account": "abc12345.eu-west-1", "warehouse": "W", "database": "D", "user": "u", "password": "pw12345"}),
    ("databricks", "databricks.sql", "connect", {"host": "93.184.216.34", "http_path": "/sql/1.0/w/1", "token": "dapi-secret"}),
]


@pytest.fixture(autouse=True)
def _public_addresses(monkeypatch):
    monkeypatch.setattr(S.socket, "getaddrinfo", lambda host, *a, **k: [(2, 1, 6, "", ("127.0.0.1" if host == "localhost" else "93.184.216.34", 0))])


def test_a_server_without_the_driver_says_so_and_is_not_ready():
    for kind in ("sqlserver", "oracle", "snowflake", "bigquery", "databricks"):
        a = S.adapter(kind)
        if a.needs is None:
            continue                      # this machine happens to have it
        with pytest.raises(S.SourceProblem, match="needs its connector"):
            a.test({"host": "93.184.216.34", "database": "d", "user": "u"})
        assert next(k for k in S.catalogue_of_kinds() if k["kind"] == kind)["ready"] is False


@pytest.mark.parametrize("kind,module,fn,cfg", WH_CASES)
def test_with_the_driver_it_is_ready_tests_lists_and_reads_one_table(monkeypatch, kind, module, fn, cfg):
    con = Con({"INFORMATION_SCHEMA.TABLES": (["TABLE_NAME"], [("orders",), ("guests",)]),
               "information_schema.tables": (["table_name", "row_count", "bytes"], [("orders", 3, 100)]),
               "all_tables": (["table_name", "num_rows"], [("ORDERS", 3)]),
               "SHOW TABLES": (["database", "tableName"], [("d", "orders")]),
               "COLUMN": (["c", "t"], [("id", "int"), ("email", "text")]),
               "column": (["c", "t"], [("id", "int"), ("email", "text")]),
               "DESCRIBE": (["col_name", "data_type"], [("id", "int"), ("email", "string")]),
               "SELECT *": (["id", "email"], [(1, "a@x.com"), (2, "b@x.com")])})
    seen = {}
    _module(monkeypatch, module, **{fn: lambda *a, **k: (seen.update(args=a, kwargs=k), con)[1]})
    a = S.adapter(kind)
    assert a.needs is None and next(k for k in S.catalogue_of_kinds() if k["kind"] == kind)["ready"] is True
    a.test(cfg)
    assert con.closed
    tables = a.look(cfg)
    assert tables and tables[0].columns[0]["name"] in ("id", "col_name") or tables[0].columns
    arrow, _ = a.read(cfg, "orders")
    assert arrow.num_rows == 2 and arrow.column_names == ["id", "email"]
    assert a.live is False and "SELECT *" in _tables(con.log)
    assert not any(w in _tables(con.log).upper() for w in ("INSERT ", "UPDATE ", "DELETE ", "DROP ", "ALTER "))


def test_sql_server_connects_by_the_checked_address_read_only_and_keeps_a_semicolon_in_a_password(monkeypatch):
    seen = {}
    _module(monkeypatch, "pyodbc", connect=lambda conn, **k: (seen.update(conn=conn, k=k), Con({}))[1])
    monkeypatch.setattr(S.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    S.adapter("sqlserver").test({**SQLSERVER, "host": "db.example.com"})
    assert "SERVER=93.184.216.34,1433" in seen["conn"] and "ApplicationIntent=ReadOnly" in seen["conn"]
    assert "PWD={p;w}}d}" in seen["conn"] and seen["k"]["readonly"] is True


@pytest.mark.parametrize("kind,module,cfg", [(k, m, c) for k, m, _, c in WH_CASES if k in ("sqlserver", "oracle", "databricks")])
def test_an_inward_address_is_refused_before_any_connection(monkeypatch, kind, module, cfg):
    _module(monkeypatch, module, connect=lambda *a, **k: pytest.fail("connected to an inward address"))
    for bad in ("127.0.0.1", "169.254.169.254", "10.0.0.5", "localhost"):
        with pytest.raises(S.SourceProblem):
            S.adapter(kind).test({**cfg, "host": bad})


def test_a_table_or_schema_name_is_checked_never_pasted_into_a_query(monkeypatch):
    con = Con({})
    _module(monkeypatch, "pyodbc", connect=lambda *a, **k: con)
    a = S.adapter("sqlserver")
    for bad in ('x]; DROP TABLE y;--', "a'b", 'a"b', "a\nb"):
        with pytest.raises(S.SourceProblem, match="not a name"):
            a.read(SQLSERVER, bad)
        with pytest.raises(S.SourceProblem, match="not a name"):
            a.look({**SQLSERVER, "schema": bad})
    assert not [q for q, _ in con.log if "DROP" in q]


def test_a_login_typed_in_never_comes_back_in_a_message(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("login failed for tiger99 using password tiger99 on server")

    _module(monkeypatch, "oracledb", connect=boom)
    cfg = {"host": "93.184.216.34", "service": "S", "user": "scott", "password": "tiger99"}
    with pytest.raises(S.SourceProblem) as e:
        S.adapter("oracle").test(cfg)
    assert "tiger99" not in str(e.value)


def test_bigquery_lists_and_reads_with_a_read_only_key(monkeypatch):
    import json
    import pyarrow as pa

    class Ref:  # noqa: D401
        table_id = "orders"

    class Tbl:
        num_rows, num_bytes = 2, 50
        schema = [types.SimpleNamespace(name="id", field_type="INTEGER")]

    class Rows:
        def to_arrow(self): return pa.table({"id": [1, 2]})

    seen = {}

    class Client:
        def __init__(self, project=None, credentials=None): seen.update(project=project)
        def list_tables(self, ds, max_results=None): return [types.SimpleNamespace(table_id="orders", reference=Ref())]
        def get_table(self, ref): return Tbl()
        def list_rows(self, ref, max_results=None): seen["ref"] = ref; return Rows()
        def close(self): pass

    _module(monkeypatch, "google.cloud.bigquery", Client=Client)
    _module(monkeypatch, "google.oauth2.service_account", Credentials=types.SimpleNamespace(
        from_service_account_info=lambda info, scopes=None: seen.update(scopes=scopes) or object()))
    cfg = {"project": "p1", "dataset": "d1", "service_account_json": json.dumps({"type": "service_account"})}
    a = S.adapter("bigquery")
    a.test(cfg)
    assert a.look(cfg)[0].name == "orders" and a.read(cfg, "orders")[0].num_rows == 2
    assert seen["ref"] == "p1.d1.orders" and seen["scopes"] == ["https://www.googleapis.com/auth/bigquery.readonly"]
    with pytest.raises(S.SourceProblem, match="whole JSON file"):
        a.test({**cfg, "service_account_json": "not json"})


def test_azure_data_lake_still_says_it_needs_its_connector():
    with pytest.raises(S.SourceProblem, match="needs its connector"):
        S.adapter("azure_blob").test({})
