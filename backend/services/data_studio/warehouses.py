"""Warehouse and database connectors: SQL Server, Oracle, Snowflake, BigQuery, Databricks (spec §8.1).

Each reads in order to bring a copy in (never live, never writing): it lists the tables and their columns, and reads
one table whole into Arrow. The driver for each is imported only when the kind is used, so a server without it is not
changed: the kind says plainly that it needs its connector, as before. Install the ones you use from
`requirements-warehouses.txt`; a kind lights up as soon as its driver is importable.

NOT VERIFIED AGAINST A REAL ACCOUNT (2026-12-22): these were written to each driver's documented interface and are
tested against stand-ins only. Try each with a real, read-only login before relying on it.
"""
from __future__ import annotations

import importlib.util
import re
from typing import Any

from services.data_studio.sources import (Adapter, SourceProblem, Table, _need, _network_words, guard_host, guard_port,
                                          pinned)

#: Most rows brought in from one table (the same ceiling Postgres uses).
MAX_ROWS = 2_000_000
#: What may name a schema, a dataset or a project in a query (anything else is refused, not escaped).
_NAME = re.compile(r"^[A-Za-z0-9_$#. -]{1,128}$")


def _has(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def _ident(name: Any) -> str:
    n = str(name or "")
    if not _NAME.match(n):
        raise SourceProblem(f"“{n[:40]}” is not a name this connector reads. Names use letters, numbers, spaces and _ - . only.")
    return n


def _scrubbed(problem: SourceProblem, cfg: dict[str, Any]) -> SourceProblem:
    """A driver's message can repeat what was typed in (a connection string with the password). Leave the secrets out."""
    text = str(problem)
    for k, v in cfg.items():
        if v and len(str(v)) >= 3 and any(w in k for w in ("password", "token", "key", "secret", "json")):
            text = text.replace(str(v), "…")
    return SourceProblem(text)


def _to_arrow(names: list[str], rows: list[Any]) -> Any:
    import pyarrow as pa
    from services.data_studio.sync import plain

    return pa.Table.from_pylist([{n: plain(v) for n, v in zip(names, r)} for r in rows])


class Warehouse(Adapter):
    """A SQL source read through a Python driver. `module` is what to import; `pip` is what to install."""
    module = ""
    pip = ""
    live = False

    @property
    def needs(self) -> str | None:                       # type: ignore[override]
        return None if _has(self.module) else self.pip

    def _driver_missing(self) -> None:
        raise SourceProblem(f"Connecting to {self.title} needs its connector ({self.needs or self.pip}) on the Forge server, "
                            "which this server does not have yet. Ask Forge support to add it.")

    def _connect(self, cfg: dict[str, Any]) -> Any:
        raise NotImplementedError

    def _open(self, cfg: dict[str, Any]) -> Any:
        if self.needs:
            self._driver_missing()
        try:
            return self._connect(cfg)
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001 — said in words, never the driver's own text with a login in it
            raise _scrubbed(_network_words(exc, f"The {self.title} server at {cfg.get('host') or cfg.get('account') or cfg.get('project') or 'that address'}"), cfg) from exc

    def _query(self, con: Any, sql: str, params: tuple = ()) -> tuple[list[str], list[Any]]:
        cur = con.cursor()
        try:
            cur.execute(sql, params) if params else cur.execute(sql)
            names = [d[0] for d in (cur.description or [])]
            return names, list(cur.fetchmany(MAX_ROWS))
        finally:
            try:
                cur.close()
            except Exception:  # noqa: BLE001
                pass

    def test(self, cfg):
        con = self._open(cfg)
        try:
            self._query(con, self.ping)
        finally:
            con.close()

    ping = "SELECT 1"

    def _tables(self, con: Any, cfg: dict[str, Any]) -> list[Table]:
        raise NotImplementedError

    def look(self, cfg):
        con = self._open(cfg)
        try:
            return self._tables(con, cfg)
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The {self.title} server") from exc
        finally:
            con.close()

    def _select(self, cfg: dict[str, Any], table: str) -> str:
        raise NotImplementedError

    def read(self, cfg, table):
        con = self._open(cfg)
        try:
            names, rows = self._query(con, self._select(cfg, table))
            return _to_arrow(names, rows), []
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The table {table}") from exc
        finally:
            con.close()


#: The ODBC driver SQL Server connects through. pyodbc alone imports; without this driver every connection fails.
ODBC_DRIVER = "ODBC Driver 18 for SQL Server"


def _odbc_has(driver: str) -> bool:
    try:
        import pyodbc
        return driver in pyodbc.drivers()
    except Exception:  # noqa: BLE001 — no unixODBC, or no pyodbc: the driver is not there
        return False


class SqlServer(Warehouse):
    kind, title, group = "sqlserver", "SQL Server", "Databases"
    module, pip = "pyodbc", "pyodbc and Microsoft's ODBC driver"

    @property
    def needs(self) -> str | None:                       # type: ignore[override]
        # pyodbc is in the image; Microsoft's driver is installed only by accepting Microsoft's licence
        if not _has(self.module):
            return self.pip
        return None if _odbc_has(ODBC_DRIVER) else f"Microsoft's “{ODBC_DRIVER}”"

    fields = [{"key": "host", "label": "Address"}, {"key": "port", "label": "Port", "default": "1433"},
              {"key": "database", "label": "Database"}, {"key": "user", "label": "Login"},
              {"key": "password", "label": "Password", "secret": True}, {"key": "schema", "label": "Schema", "default": "dbo"}]

    def _connect(self, cfg):
        import pyodbc
        _need(cfg, "host", "database", "user")
        host, port = guard_host(cfg["host"]), guard_port(cfg.get("port"), 1433)
        # Connect to the address that was checked. The values go in braces, so a `;` in a password stays part of it.
        brace = lambda v: "{" + str(v).replace("}", "}}") + "}"  # noqa: E731
        conn = (f"DRIVER={{ODBC Driver 18 for SQL Server}};SERVER={pinned(host)},{port};DATABASE={brace(cfg['database'])};"
                f"UID={brace(cfg['user'])};PWD={brace(cfg.get('password') or '')};Encrypt=yes;TrustServerCertificate=no;ApplicationIntent=ReadOnly")
        return pyodbc.connect(conn, timeout=12, readonly=True)

    def _tables(self, con, cfg):
        schema = _ident(cfg.get("schema") or "dbo")
        _, rows = self._query(con, "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_SCHEMA = ? ORDER BY TABLE_NAME", (schema,))
        out = [Table(name=r[0]) for r in rows]
        for t in out[:200]:
            _, cols = self._query(con, "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA = ? AND TABLE_NAME = ? "
                                       "ORDER BY ORDINAL_POSITION", (schema, t.name))
            t.columns = [{"name": a, "type": b} for a, b in cols]
        return out

    def _select(self, cfg, table):
        q = lambda n: "[" + _ident(n).replace("]", "]]") + "]"  # noqa: E731
        return f"SELECT * FROM {q(cfg.get('schema') or 'dbo')}.{q(table)}"


class Oracle(Warehouse):
    kind, title, group = "oracle", "Oracle", "Databases"
    module, pip = "oracledb", "oracledb"
    ping = "SELECT 1 FROM DUAL"
    fields = [{"key": "host", "label": "Address"}, {"key": "port", "label": "Port", "default": "1521"},
              {"key": "service", "label": "Service name"}, {"key": "user", "label": "Login"},
              {"key": "password", "label": "Password", "secret": True}, {"key": "schema", "label": "Schema (default: the login)"}]

    def _connect(self, cfg):
        import oracledb
        _need(cfg, "host", "service", "user")
        host, port = guard_host(cfg["host"]), guard_port(cfg.get("port"), 1521)
        con = oracledb.connect(user=cfg["user"], password=cfg.get("password") or "", host=pinned(host), port=port,
                               service_name=cfg["service"], tcp_connect_timeout=12)
        return con

    def _owner(self, cfg):
        return _ident(cfg.get("schema") or cfg.get("user")).upper()

    def _tables(self, con, cfg):
        owner = self._owner(cfg)
        _, rows = self._query(con, "SELECT table_name, num_rows FROM all_tables WHERE owner = :1 ORDER BY table_name", (owner,))
        out = [Table(name=r[0], rows=int(r[1]) if r[1] is not None else None) for r in rows]
        for t in out[:200]:
            _, cols = self._query(con, "SELECT column_name, data_type FROM all_tab_columns WHERE owner = :1 AND table_name = :2 ORDER BY column_id",
                                  (owner, t.name))
            t.columns = [{"name": a, "type": b} for a, b in cols]
        return out

    def _select(self, cfg, table):
        q = lambda n: '"' + _ident(n).replace('"', '""') + '"'  # noqa: E731
        return f"SELECT * FROM {q(self._owner(cfg))}.{q(table)}"


class Snowflake(Warehouse):
    kind, title, group = "snowflake", "Snowflake", "Warehouses and lakes"
    module, pip = "snowflake.connector", "snowflake-connector-python"
    fields = [{"key": "account", "label": "Account"}, {"key": "warehouse", "label": "Warehouse"}, {"key": "database", "label": "Database"},
              {"key": "schema", "label": "Schema", "default": "PUBLIC"}, {"key": "user", "label": "Login"},
              {"key": "password", "label": "Password", "secret": True}]

    def _connect(self, cfg):
        import snowflake.connector
        _need(cfg, "account", "warehouse", "database", "user")
        account = str(cfg["account"]).strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{2,100}", account):
            raise SourceProblem("The Snowflake account looks like abc12345.eu-west-1 (letters, numbers, dots and dashes).")
        return snowflake.connector.connect(account=account, user=cfg["user"], password=cfg.get("password") or "",
                                           warehouse=cfg["warehouse"], database=cfg["database"], schema=cfg.get("schema") or "PUBLIC",
                                           login_timeout=12, session_parameters={"QUERY_TAG": "forge-data-studio", "READ_ONLY": "TRUE"})

    def _tables(self, con, cfg):
        schema = _ident(cfg.get("schema") or "PUBLIC")
        _, rows = self._query(con, "SELECT table_name, row_count, bytes FROM information_schema.tables WHERE table_schema = %s ORDER BY table_name", (schema,))
        out = [Table(name=r[0], rows=int(r[1] or 0), size=int(r[2] or 0)) for r in rows]
        for t in out[:200]:
            _, cols = self._query(con, "SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = %s AND table_name = %s "
                                       "ORDER BY ordinal_position", (schema, t.name))
            t.columns = [{"name": a, "type": b} for a, b in cols]
        return out

    def _select(self, cfg, table):
        q = lambda n: '"' + _ident(n).replace('"', '""') + '"'  # noqa: E731
        return f"SELECT * FROM {q(cfg['database'])}.{q(cfg.get('schema') or 'PUBLIC')}.{q(table)}"


class BigQuery(Warehouse):
    kind, title, group = "bigquery", "BigQuery", "Warehouses and lakes"
    module, pip = "google.cloud.bigquery", "google-cloud-bigquery"
    fields = [{"key": "project", "label": "Project"}, {"key": "dataset", "label": "Dataset"},
              {"key": "service_account_json", "label": "Service account key", "secret": True, "multiline": True}]

    def _connect(self, cfg):
        import json

        from google.cloud import bigquery
        from google.oauth2 import service_account

        _need(cfg, "project", "dataset", "service_account_json")
        try:
            info = json.loads(cfg["service_account_json"])
        except ValueError:
            raise SourceProblem("The service account key should be the whole JSON file Google gave you. Paste all of it, from { to }.") from None
        creds = service_account.Credentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/bigquery.readonly"])
        return bigquery.Client(project=_ident(cfg["project"]), credentials=creds)

    # BigQuery's client is not a DB-API connection: it lists tables and streams rows itself.
    def test(self, cfg):
        con = self._open(cfg)
        try:
            list(con.list_tables(_ident(cfg["dataset"]), max_results=1))
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, "BigQuery") from exc
        finally:
            con.close()

    def _tables(self, con, cfg):
        out = []
        for t in list(con.list_tables(_ident(cfg["dataset"])))[:500]:
            full = con.get_table(t.reference)
            out.append(Table(name=t.table_id, rows=int(full.num_rows or 0), size=int(full.num_bytes or 0),
                             columns=[{"name": f.name, "type": f.field_type} for f in full.schema]))
        return out

    def read(self, cfg, table):
        con = self._open(cfg)
        try:
            ref = f"{_ident(cfg['project'])}.{_ident(cfg['dataset'])}.{_ident(table)}"
            rows = con.list_rows(ref, max_results=MAX_ROWS)
            return rows.to_arrow(), []
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The table {table}") from exc
        finally:
            con.close()


class Databricks(Warehouse):
    kind, title, group = "databricks", "Databricks", "Warehouses and lakes"
    module, pip = "databricks.sql", "databricks-sql-connector"
    fields = [{"key": "host", "label": "Server hostname"}, {"key": "http_path", "label": "HTTP path"},
              {"key": "catalog", "label": "Catalog", "default": "main"}, {"key": "schema", "label": "Schema", "default": "default"},
              {"key": "token", "label": "Access token", "secret": True}]

    def _connect(self, cfg):
        from databricks import sql
        _need(cfg, "host", "http_path", "token")
        host = guard_host(cfg["host"])
        return sql.connect(server_hostname=host, http_path=str(cfg["http_path"]), access_token=cfg["token"],
                           catalog=_ident(cfg.get("catalog") or "main"), schema=_ident(cfg.get("schema") or "default"))

    def _tables(self, con, cfg):
        names, rows = self._query(con, f"SHOW TABLES IN {self._q(cfg.get('catalog') or 'main')}.{self._q(cfg.get('schema') or 'default')}")
        col = names.index("tableName") if "tableName" in names else 1
        out = [Table(name=r[col]) for r in rows]
        for t in out[:200]:
            _, cols = self._query(con, f"DESCRIBE TABLE {self._q(cfg.get('catalog') or 'main')}.{self._q(cfg.get('schema') or 'default')}.{self._q(t.name)}")
            t.columns = [{"name": c[0], "type": c[1]} for c in cols if c[0] and not str(c[0]).startswith("#")]
        return out

    @staticmethod
    def _q(n: Any) -> str:
        return "`" + _ident(n).replace("`", "``") + "`"

    def _select(self, cfg, table):
        return f"SELECT * FROM {self._q(cfg.get('catalog') or 'main')}.{self._q(cfg.get('schema') or 'default')}.{self._q(table)}"


def adapters() -> list[Adapter]:
    return [SqlServer(), Oracle(), Snowflake(), BigQuery(), Databricks()]


# Registered here, not in `sources`: by now both modules are whole, whichever was imported first.
from services.data_studio import sources as _sources  # noqa: E402

_sources.ADAPTERS.update({a.kind: a for a in adapters()})
