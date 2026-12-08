"""Outside sources (spec §8): files, folders on a server, databases, buckets
and lakes, spreadsheets and web APIs.

Each kind is an adapter with the same four doors: the form a person fills
(from what IT gave them), `test` (a failure in words, with what to ask IT),
`look` (what is there, with sizes), and `read` (one table as Arrow). Kinds that
can be read in place (databases through DuckDB's own drivers, buckets through
its httpfs) also say how DuckDB reaches them live.

A kind whose driver this server does not have says so plainly when tested —
never a silent empty result.
"""
from __future__ import annotations

import csv
import fnmatch
import hashlib
import io
import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

#: The addresses outside systems see Forge's connections come from, for IT's allowlist.
def egress_addresses() -> list[str]:
    return [a.strip() for a in os.environ.get("FORGE_EGRESS_IPS", "").split(",") if a.strip()]


class SourceProblem(RuntimeError):
    """A connection or a read failed; the message is for the person, with what to do."""


@dataclass
class Table:
    name: str
    rows: int | None = None
    size: int | None = None
    columns: list[dict[str, str]] = field(default_factory=list)
    live_ok: bool = False


def slug(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (name or "").strip()).strip("_").lower()
    return (s or "table")[:60]


# ── reading files ──────────────────────────────────────────────────────────

def fingerprint(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_file(name: str, data: bytes) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A file's tables as Arrow, and the rows set aside (with why).
    CSV rows with the wrong number of columns are set aside, never dropped silently."""
    import pyarrow as pa

    low = name.lower()
    aside: list[dict[str, Any]] = []
    if low.endswith((".csv", ".tsv", ".txt")):
        text = data.decode("utf-8-sig", errors="replace")
        dialect = csv.excel_tab if low.endswith(".tsv") else csv.excel
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|") if not low.endswith(".tsv") else dialect
        except csv.Error:
            pass
        rows = list(csv.reader(io.StringIO(text), dialect))
        if not rows:
            return {}, []
        head = [h.strip() or f"column_{i + 1}" for i, h in enumerate(rows[0])]
        good = []
        for n, r in enumerate(rows[1:], start=2):
            if not any(c.strip() for c in r):
                continue
            if len(r) != len(head):
                aside.append({"row": dict(zip(head, r)), "reason": f"Line {n} has {len(r)} values; the file has {len(head)} columns."})
                continue
            good.append(r)
        cols = {h: [r[i] for r in good] for i, h in enumerate(head)}
        return {_stem(name): pa.table({h: pa.array(_typed(v)) for h, v in cols.items()})}, aside
    if low.endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        out = {}
        for ws in wb.worksheets:
            vals = [list(r) for r in ws.iter_rows(values_only=True)]
            vals = [r for r in vals if any(c not in (None, "") for c in r)]
            if len(vals) < 1:
                continue
            head = [str(h).strip() if h not in (None, "") else f"column_{i + 1}" for i, h in enumerate(vals[0])]
            body = [r + [None] * (len(head) - len(r)) for r in vals[1:]]
            out[slug(ws.title)] = pa.table({h: pa.array(_typed([_cell(r[i]) for r in body])) for i, h in enumerate(head)})
        return out, aside
    if low.endswith(".json"):
        doc = json.loads(data.decode("utf-8-sig"))
        recs = _records(doc, "")
        return ({_stem(name): pa.Table.from_pylist([_flat(r) for r in recs])} if recs else {}), aside
    if low.endswith(".parquet"):
        import pyarrow.parquet as pq
        return {_stem(name): pq.read_table(io.BytesIO(data))}, aside
    raise SourceProblem(f"{name}: Data Studio reads CSV, Excel, JSON and Parquet files.")


def _stem(name: str) -> str:
    return slug(os.path.splitext(os.path.basename(name))[0])


def _cell(v: Any) -> Any:
    import datetime as dt
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    return v


def _typed(values: list[Any]) -> list[Any]:
    """A column of text as numbers when every filled value is a number."""
    filled = [v for v in values if v not in (None, "")]
    if filled and all(isinstance(v, (int, float)) for v in filled):
        return [None if v in (None, "") else float(v) for v in values]
    if filled and all(isinstance(v, str) and re.fullmatch(r"-?\d+(\.\d+)?", v.replace(",", "")) for v in filled):
        return [None if v in (None, "") else float(str(v).replace(",", "")) for v in values]
    return [None if v in (None, "") else str(v) for v in values]


def _records(doc: Any, path: str) -> list[dict[str, Any]]:
    """The list of records in a JSON answer — at `path` ("data.items"), or the first list found."""
    if path:
        for part in path.split("."):
            doc = doc.get(part) if isinstance(doc, dict) else None
    if isinstance(doc, list):
        return [d for d in doc if isinstance(d, dict)]
    if isinstance(doc, dict):
        for v in doc.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def _flat(r: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for k, v in r.items():
        if isinstance(v, dict):
            for k2, v2 in v.items():
                if not isinstance(v2, (dict, list)):
                    out[f"{k}_{k2}"] = v2
        elif not isinstance(v, list):
            out[k] = v
    return out


def columns_of(t: Any) -> list[dict[str, str]]:
    return [{"name": f.name, "type": str(f.type)} for f in t.schema]


# ── adapters ───────────────────────────────────────────────────────────────

class Adapter:
    kind = ""
    title = ""
    group = ""
    fields: list[dict[str, Any]] = []
    live = False
    needs: str | None = None         # the driver this kind needs when the server lacks it

    def test(self, cfg: dict[str, Any]) -> None:
        raise NotImplementedError

    def look(self, cfg: dict[str, Any]) -> list[Table]:
        raise NotImplementedError

    def read(self, cfg: dict[str, Any], table: str) -> tuple[Any, list[dict[str, Any]]]:
        raise NotImplementedError

    def duck(self, cfg: dict[str, Any], table: str, alias: str) -> tuple[list[str], str]:
        """Statements that let DuckDB reach the table in place, and the table reference."""
        raise SourceProblem(f"{self.title} cannot be read live; bring in a copy instead.")


def _need(cfg: dict[str, Any], *keys: str) -> None:
    missing = [k for k in keys if not str(cfg.get(k) or "").strip()]
    if missing:
        raise SourceProblem("Still needed: " + ", ".join(missing).replace("_", " ") + ".")


def _network_words(exc: Exception, what: str) -> SourceProblem:
    text = str(exc).lower()
    if any(w in text for w in ("translate host name", "nodename nor servname", "name or service not known",
                               "getaddrinfo", "no address associated", "name resolution")):
        host = what.rsplit(" at ", 1)[-1] if " at " in what else "that address"
        return SourceProblem(f"There is no server at {host}. Check the address with IT — it may be spelled differently.")
    ips = egress_addresses()
    allow = (" Ask IT to allow these addresses: " + ", ".join(ips) + ".") if ips else " Ask IT to allow connections from Forge."
    if any(w in text for w in ("timeout", "timed out", "could not connect", "connection refused", "no route", "unreachable", "name or service")):
        return SourceProblem(f"{what} does not accept connections from Forge.{allow}")
    if any(w in text for w in ("password", "authentication", "access denied", "login failed", "permission denied", "invalid credentials", "403", "401", "signature")):
        return SourceProblem(f"{what} turned the login down. Check the username and password (or key) with IT.")
    if "does not exist" in text or "unknown database" in text or "nosuchbucket" in text:
        return SourceProblem(f"{what} was reached, but the database or bucket named does not exist there.")
    if "ssl" in text:
        return SourceProblem(f"{what} needs a secure (SSL) connection setting that does not match. Ask IT which one to use.")
    return SourceProblem(f"{what} could not be reached: {str(exc).splitlines()[0][:160]}")


class Postgres(Adapter):
    kind, title, group, live = "postgres", "Postgres", "Databases", True
    fields = [{"key": "host", "label": "Address"}, {"key": "port", "label": "Port", "default": "5432"},
              {"key": "database", "label": "Database"}, {"key": "user", "label": "Login"},
              {"key": "password", "label": "Password", "secret": True},
              {"key": "sslmode", "label": "Secure connection", "default": "prefer",
               "choices": ["require", "prefer", "disable"]}, {"key": "schema", "label": "Schema", "default": "public"}]

    def _dsn(self, cfg: dict[str, Any]) -> str:
        _need(cfg, "host", "database", "user")
        return " ".join(f"{k}={v}" for k, v in (("host", cfg["host"]), ("port", cfg.get("port") or 5432),
                                                 ("dbname", cfg["database"]), ("user", cfg["user"]),
                                                 ("password", cfg.get("password") or ""),
                                                 ("sslmode", cfg.get("sslmode") or "prefer")))

    def _con(self, cfg: dict[str, Any]):
        import psycopg2
        try:
            return psycopg2.connect(self._dsn(cfg), connect_timeout=12, options="-c default_transaction_read_only=on")
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The {self.title} database at {cfg.get('host')}") from exc

    def test(self, cfg):
        self._con(cfg).close()

    def look(self, cfg):
        con = self._con(cfg)
        try:
            with con.cursor() as cur:
                cur.execute("""SELECT c.relname, c.reltuples::bigint, pg_total_relation_size(c.oid)
                               FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                               WHERE n.nspname = %s AND c.relkind IN ('r','v','m','p') ORDER BY c.relname""",
                            (cfg.get("schema") or "public",))
                tables = [Table(name=r[0], rows=max(0, int(r[1] or 0)), size=int(r[2] or 0), live_ok=True) for r in cur.fetchall()]
                for t in tables[:200]:
                    cur.execute("SELECT column_name, data_type FROM information_schema.columns "
                                "WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position",
                                (cfg.get("schema") or "public", t.name))
                    t.columns = [{"name": a, "type": b} for a, b in cur.fetchall()]
            return tables
        finally:
            con.close()

    def read(self, cfg, table):
        import pyarrow as pa
        from psycopg2 import sql
        con = self._con(cfg)
        try:
            with con.cursor(name="studio_read") as cur:
                cur.itersize = 5000
                cur.execute(sql.SQL("SELECT * FROM {}.{}").format(sql.Identifier(cfg.get("schema") or "public"), sql.Identifier(table)))
                rows = cur.fetchmany(2_000_000)
                names = [d[0] for d in cur.description]
            from services.data_studio.sync import plain
            return pa.Table.from_pylist([{n: plain(v) for n, v in zip(names, r)} for r in rows]), []
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The table {table}") from exc
        finally:
            con.close()

    def duck(self, cfg, table, alias):
        dsn = self._dsn(cfg).replace("'", "''")
        return (["INSTALL postgres", "LOAD postgres", f"ATTACH IF NOT EXISTS '{dsn}' AS {alias} (TYPE postgres, READ_ONLY)"],
                f'{alias}."{(cfg.get("schema") or "public")}"."{table}"')


class Redshift(Postgres):
    kind, title, group = "redshift", "Amazon Redshift", "Warehouses and lakes"
    fields = [dict(f, default="5439") if f["key"] == "port" else dict(f, default="require") if f["key"] == "sslmode" else f
              for f in Postgres.fields]


class MySQL(Adapter):
    kind, title, group, live = "mysql", "MySQL", "Databases", True
    fields = [{"key": "host", "label": "Address"}, {"key": "port", "label": "Port", "default": "3306"},
              {"key": "database", "label": "Database"}, {"key": "user", "label": "Login"},
              {"key": "password", "label": "Password", "secret": True}]

    def _con(self, cfg):
        _need(cfg, "host", "database", "user")
        import pymysql
        try:
            return pymysql.connect(host=cfg["host"], port=int(cfg.get("port") or 3306), user=cfg["user"],
                                   password=cfg.get("password") or "", database=cfg["database"], connect_timeout=12,
                                   read_timeout=600)
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The MySQL database at {cfg.get('host')}") from exc

    def test(self, cfg):
        self._con(cfg).close()

    def look(self, cfg):
        con = self._con(cfg)
        try:
            with con.cursor() as cur:
                cur.execute("SELECT table_name, table_rows, data_length FROM information_schema.tables WHERE table_schema = %s",
                            (cfg["database"],))
                tables = [Table(name=r[0], rows=int(r[1] or 0), size=int(r[2] or 0), live_ok=True) for r in cur.fetchall()]
                for t in tables[:200]:
                    cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = %s "
                                "AND table_name = %s ORDER BY ordinal_position", (cfg["database"], t.name))
                    t.columns = [{"name": a, "type": b} for a, b in cur.fetchall()]
            return tables
        finally:
            con.close()

    def read(self, cfg, table):
        import pyarrow as pa
        from services.data_studio.sync import plain
        con = self._con(cfg)
        try:
            with con.cursor() as cur:
                cur.execute(f"SELECT * FROM `{table.replace('`', '')}`")
                names = [d[0] for d in cur.description]
                return pa.Table.from_pylist([{n: plain(v) for n, v in zip(names, r)} for r in cur.fetchmany(2_000_000)]), []
        finally:
            con.close()

    def duck(self, cfg, table, alias):
        _need(cfg, "host", "database", "user")
        conn = (f"host={cfg['host']} port={cfg.get('port') or 3306} user={cfg['user']} "
                f"passwd={cfg.get('password') or ''} db={cfg['database']}").replace("'", "''")
        return (["INSTALL mysql", "LOAD mysql", f"ATTACH IF NOT EXISTS '{conn}' AS {alias} (TYPE mysql, READ_ONLY)"],
                f'{alias}."{table}"')


class Mongo(Adapter):
    kind, title, group = "mongodb", "MongoDB", "Databases"
    fields = [{"key": "uri", "label": "Connection string", "secret": True}, {"key": "database", "label": "Database"}]

    def _client(self, cfg):
        _need(cfg, "uri", "database")
        import pymongo
        try:
            c = pymongo.MongoClient(cfg["uri"], serverSelectionTimeoutMS=12000)
            c.admin.command("ping")
            return c
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, "The MongoDB server") from exc

    def test(self, cfg):
        self._client(cfg).close()

    def look(self, cfg):
        c = self._client(cfg)
        try:
            db = c[cfg["database"]]
            return [Table(name=n, rows=db[n].estimated_document_count()) for n in sorted(db.list_collection_names())]
        finally:
            c.close()

    def read(self, cfg, table):
        import pyarrow as pa
        c = self._client(cfg)
        try:
            docs = [_flat({k: (str(v) if k == "_id" else v) for k, v in d.items()}) for d in c[cfg["database"]][table].find().limit(2_000_000)]
            return pa.Table.from_pylist(docs), []
        finally:
            c.close()


class Bucket(Adapter):
    """Amazon S3, and Google Cloud Storage through its S3-compatible door (HMAC keys)."""
    kind, title, group, live = "s3", "Amazon S3", "Warehouses and lakes", True
    endpoint = None
    fields = [{"key": "bucket", "label": "Bucket"}, {"key": "prefix", "label": "Folder (optional)"},
              {"key": "region", "label": "Region", "default": "us-east-1"},
              {"key": "access_key_id", "label": "Access key ID"},
              {"key": "secret_access_key", "label": "Secret access key", "secret": True}]

    def _s3(self, cfg):
        _need(cfg, "bucket", "access_key_id", "secret_access_key")
        import boto3
        return boto3.client("s3", region_name=cfg.get("region") or "us-east-1", endpoint_url=self.endpoint,
                            aws_access_key_id=cfg["access_key_id"], aws_secret_access_key=cfg["secret_access_key"])

    def _objects(self, cfg):
        try:
            pages = self._s3(cfg).get_paginator("list_objects_v2").paginate(Bucket=cfg["bucket"], Prefix=cfg.get("prefix") or "")
            return [o for p in pages for o in p.get("Contents") or []][:5000]
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The bucket {cfg.get('bucket')}") from exc

    def test(self, cfg):
        self._objects(cfg)

    def look(self, cfg):
        groups: dict[str, Table] = {}
        for o in self._objects(cfg):
            key = o["Key"]
            low = key.lower()
            if not low.endswith((".csv", ".parquet", ".json", ".xlsx", ".tsv")):
                continue
            folder = os.path.dirname(key)
            # a folder of parquet files (a lake table) is one table; any other file is its own
            name = folder if low.endswith(".parquet") and folder else key
            t = groups.setdefault(name, Table(name=name, size=0, live_ok=low.endswith((".parquet", ".csv"))))
            t.size = (t.size or 0) + int(o.get("Size") or 0)
        return sorted(groups.values(), key=lambda t: t.name)

    def read(self, cfg, table):
        import pyarrow as pa
        s3 = self._s3(cfg)
        keys = [o["Key"] for o in self._objects(cfg) if o["Key"] == table or os.path.dirname(o["Key"]) == table]
        parts, aside = [], []
        for k in keys:
            if not k.lower().endswith((".csv", ".parquet", ".json", ".xlsx", ".tsv")):
                continue
            data = s3.get_object(Bucket=cfg["bucket"], Key=k)["Body"].read()
            got, bad = parse_file(k, data)
            parts.extend(got.values())
            aside.extend(bad)
        if not parts:
            raise SourceProblem(f"Nothing readable at {table}.")
        return pa.concat_tables(parts, promote_options="default") if len(parts) > 1 else parts[0], aside

    def duck(self, cfg, table, alias):
        _need(cfg, "bucket", "access_key_id", "secret_access_key")
        esc = lambda s: str(s).replace("'", "''")  # noqa: E731
        endpoint = f", ENDPOINT '{esc(self.endpoint.split('://')[-1])}'" if self.endpoint else ""
        secret = (f"CREATE OR REPLACE SECRET {alias}_s (TYPE S3, KEY_ID '{esc(cfg['access_key_id'])}', "
                  f"SECRET '{esc(cfg['secret_access_key'])}', REGION '{esc(cfg.get('region') or 'us-east-1')}'{endpoint})")
        path = f"s3://{cfg['bucket']}/{table}"
        ref = (f"read_parquet('{esc(path)}/*.parquet')" if not table.lower().endswith((".parquet", ".csv"))
               else f"read_parquet('{esc(path)}')" if table.lower().endswith(".parquet") else f"read_csv_auto('{esc(path)}')")
        return ["INSTALL httpfs", "LOAD httpfs", secret], ref


class GCS(Bucket):
    kind, title = "gcs", "Google Cloud Storage"
    endpoint = "https://storage.googleapis.com"
    fields = [{"key": "bucket", "label": "Bucket"}, {"key": "prefix", "label": "Folder (optional)"},
              {"key": "access_key_id", "label": "HMAC access ID"},
              {"key": "secret_access_key", "label": "HMAC secret", "secret": True}]


class SFTP(Adapter):
    kind, title, group = "sftp", "SFTP folder", "Folders on a server"
    fields = [{"key": "host", "label": "Address"}, {"key": "port", "label": "Port", "default": "22"},
              {"key": "user", "label": "Login"}, {"key": "password", "label": "Password", "secret": True},
              {"key": "private_key", "label": "Private key (instead of a password)", "secret": True, "multiline": True},
              {"key": "folder", "label": "Folder", "default": "/"},
              {"key": "pattern", "label": "Files named like", "default": "*.csv"}]

    def _open(self, cfg):
        _need(cfg, "host", "user")
        import paramiko
        try:
            t = paramiko.Transport((cfg["host"], int(cfg.get("port") or 22)))
            t.banner_timeout = 15
            if cfg.get("private_key"):
                key = None
                for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
                    try:
                        key = cls.from_private_key(io.StringIO(cfg["private_key"]))
                        break
                    except Exception:  # noqa: BLE001
                        continue
                if key is None:
                    raise SourceProblem("That private key could not be read. Paste the whole key, including its first and last lines.")
                t.connect(username=cfg["user"], pkey=key)
            else:
                t.connect(username=cfg["user"], password=cfg.get("password") or "")
            return t, paramiko.SFTPClient.from_transport(t)
        except SourceProblem:
            raise
        except Exception as exc:  # noqa: BLE001
            raise _network_words(exc, f"The SFTP server at {cfg.get('host')}") from exc

    def files(self, cfg) -> list[Any]:
        t, s = self._open(cfg)
        try:
            folder = cfg.get("folder") or "/"
            return sorted([a for a in s.listdir_attr(folder) if fnmatch.fnmatch(a.filename, cfg.get("pattern") or "*")],
                          key=lambda a: a.st_mtime or 0)
        finally:
            s.close()
            t.close()

    def fetch(self, cfg, filename: str) -> bytes:
        t, s = self._open(cfg)
        try:
            with s.open(f"{(cfg.get('folder') or '/').rstrip('/')}/{filename}", "rb") as f:
                return f.read()
        finally:
            s.close()
            t.close()

    def test(self, cfg):
        self.files(cfg)

    def look(self, cfg):
        files = self.files(cfg)
        pattern = cfg.get("pattern") or "*"
        return [Table(name=slug(pattern.replace("*", "files")), rows=None, size=sum(int(a.st_size or 0) for a in files),
                      columns=[])] if files else []

    def read(self, cfg, table, seen: set[str] | None = None):
        """Every matching file not read before, appended — each file once, even if uploaded twice."""
        import pyarrow as pa
        parts, aside, new_seen = [], [], set()
        for a in self.files(cfg):
            data = self.fetch(cfg, a.filename)
            fp = fingerprint(data)
            if seen is not None and fp in seen:
                continue
            new_seen.add(fp)
            got, bad = parse_file(a.filename, data)
            parts.extend(got.values())
            aside.extend({**b, "file": a.filename} for b in bad)
        self.last_seen = new_seen
        if not parts:
            return None, aside
        return pa.concat_tables(parts, promote_options="default") if len(parts) > 1 else parts[0], aside


class Upload(Adapter):
    kind, title, group = "file", "CSV, Excel, JSON or Parquet file", "Files"
    fields = []

    def test(self, cfg):
        return None

    def look(self, cfg):
        return [Table(name=t["name"], rows=t.get("rows"), columns=t.get("columns") or []) for t in cfg.get("uploaded") or []]

    def read(self, cfg, table):
        raise SourceProblem("An uploaded file is read when it is uploaded; upload it again to replace it.")


class GoogleSheet(Adapter):
    kind, title, group = "google_sheets", "Google Sheets", "Apps and APIs"
    fields = [{"key": "url", "label": "Link to the sheet (shared as “anyone with the link can view”)"}]

    def _csv_url(self, cfg):
        _need(cfg, "url")
        m = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", cfg["url"])
        if not m:
            raise SourceProblem("That does not look like a Google Sheets link.")
        gid = re.search(r"[#&?]gid=(\d+)", cfg["url"])
        return f"https://docs.google.com/spreadsheets/d/{m.group(1)}/export?format=csv" + (f"&gid={gid.group(1)}" if gid else "")

    def _get(self, cfg) -> bytes:
        import httpx
        try:
            r = httpx.get(self._csv_url(cfg), timeout=30, follow_redirects=True)
        except httpx.HTTPError as exc:
            raise _network_words(exc, "Google Sheets") from exc
        if r.status_code != 200 or "text/html" in r.headers.get("content-type", ""):
            raise SourceProblem("Google would not share that sheet. In the sheet, choose Share → “Anyone with the link can view”.")
        return r.content

    def test(self, cfg):
        self._get(cfg)

    def look(self, cfg):
        t, _ = parse_file("sheet.csv", self._get(cfg))
        tab = t.get("sheet")
        return [Table(name="sheet", rows=tab.num_rows if tab is not None else 0, columns=columns_of(tab) if tab is not None else [])]

    def read(self, cfg, table):
        t, aside = parse_file("sheet.csv", self._get(cfg))
        return t.get("sheet"), aside


class WebAPI(Adapter):
    kind, title, group = "web_api", "Any web API", "Apps and APIs"
    fields = [{"key": "url", "label": "Address (returns JSON)"}, {"key": "header_name", "label": "Key header name", "default": "Authorization"},
              {"key": "header_value", "label": "Key", "secret": True}, {"key": "records_path", "label": "Where the records are (e.g. data.items)"}]

    def _get(self, cfg):
        _need(cfg, "url")
        import httpx
        headers = {cfg.get("header_name") or "Authorization": cfg["header_value"]} if cfg.get("header_value") else {}
        try:
            r = httpx.get(cfg["url"], headers=headers, timeout=30)
        except httpx.HTTPError as exc:
            raise _network_words(exc, "That web address") from exc
        if r.status_code in (401, 403):
            raise SourceProblem("The API turned the key down. Check the key with whoever gave it to you.")
        if r.status_code >= 400:
            raise SourceProblem(f"The API answered {r.status_code}.")
        try:
            return r.json()
        except ValueError as exc:
            raise SourceProblem("The API did not answer with JSON.") from exc

    def test(self, cfg):
        if not _records(self._get(cfg), cfg.get("records_path") or ""):
            raise SourceProblem("The API answered, but no list of records was found. Say where they are (e.g. data.items).")

    def look(self, cfg):
        recs = _records(self._get(cfg), cfg.get("records_path") or "")
        return [Table(name="records", rows=len(recs), columns=[{"name": k, "type": type(v).__name__} for k, v in _flat(recs[0]).items()] if recs else [])]

    def read(self, cfg, table):
        import pyarrow as pa
        return pa.Table.from_pylist([_flat(r) for r in _records(self._get(cfg), cfg.get("records_path") or "")]), []


class NeedsDriver(Adapter):
    """A kind this server has no driver for: it says so when tested, plainly."""
    def __init__(self, kind: str, title: str, group: str, needs: str, fields: list[dict[str, Any]]):
        self.kind, self.title, self.group, self.needs, self.fields = kind, title, group, needs, fields

    def _say(self):
        raise SourceProblem(f"Connecting to {self.title} needs its connector ({self.needs}) on the Forge server, "
                            "which this server does not have yet. Ask Forge support to add it.")

    def test(self, cfg):
        self._say()

    def look(self, cfg):
        self._say()

    def read(self, cfg, table):
        self._say()


def _has(module: str) -> bool:
    import importlib.util
    return importlib.util.find_spec(module) is not None


ADAPTERS: dict[str, Adapter] = {a.kind: a for a in (
    Upload(), SFTP(), Postgres(), MySQL(), Mongo(), Redshift(), Bucket(), GCS(), GoogleSheet(), WebAPI(),
    NeedsDriver("sqlserver", "SQL Server", "Databases", "pyodbc and Microsoft's ODBC driver",
                [{"key": "host", "label": "Address"}, {"key": "database", "label": "Database"}, {"key": "user", "label": "Login"},
                 {"key": "password", "label": "Password", "secret": True}]),
    NeedsDriver("oracle", "Oracle", "Databases", "oracledb",
                [{"key": "host", "label": "Address"}, {"key": "service", "label": "Service name"}, {"key": "user", "label": "Login"},
                 {"key": "password", "label": "Password", "secret": True}]),
    NeedsDriver("snowflake", "Snowflake", "Warehouses and lakes", "snowflake-connector-python",
                [{"key": "account", "label": "Account"}, {"key": "warehouse", "label": "Warehouse"}, {"key": "database", "label": "Database"},
                 {"key": "user", "label": "Login"}, {"key": "password", "label": "Password", "secret": True}]),
    NeedsDriver("bigquery", "BigQuery", "Warehouses and lakes", "google-cloud-bigquery",
                [{"key": "project", "label": "Project"}, {"key": "dataset", "label": "Dataset"},
                 {"key": "service_account_json", "label": "Service account key", "secret": True, "multiline": True}]),
    NeedsDriver("databricks", "Databricks", "Warehouses and lakes", "databricks-sql-connector",
                [{"key": "host", "label": "Server hostname"}, {"key": "http_path", "label": "HTTP path"},
                 {"key": "token", "label": "Access token", "secret": True}]),
    NeedsDriver("azure_blob", "Azure Data Lake", "Warehouses and lakes", "azure-storage-blob",
                [{"key": "account", "label": "Storage account"}, {"key": "container", "label": "Container"},
                 {"key": "key", "label": "Account key", "secret": True}]),
)}


def catalogue_of_kinds() -> list[dict[str, Any]]:
    """What can be connected, for the "Pick the kind" screen — logos, not protocols."""
    return [{"kind": a.kind, "title": a.title, "group": a.group, "live": a.live, "ready": a.needs is None,
             "fields": [{k: v for k, v in f.items()} for f in a.fields]} for a in ADAPTERS.values()]


def adapter(kind: str) -> Adapter:
    a = ADAPTERS.get(kind)
    if a is None:
        raise SourceProblem(f"Data Studio does not know how to connect to “{kind}”.")
    return a


def split(kind: str, cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """(settings safe to show, secrets to seal) for a kind's form."""
    secret_keys = {f["key"] for f in adapter(kind).fields if f.get("secret")}
    known = {f["key"] for f in adapter(kind).fields}
    shown = {k: v for k, v in (cfg or {}).items() if k in known and k not in secret_keys}
    hidden = {k: v for k, v in (cfg or {}).items() if k in secret_keys and v}
    return shown, hidden


# ── the AI: a pasted message into a form; tables described in words ────────

PASTE_SYSTEM = """You read what IT sent a person — an email, a connection string, notes from a screenshot — and fill a connection form.

Reply with ONE JSON object: {"fields": {"<key>": "<value>", ...}, "missing": ["<key>", ...]}.
Use only the keys of the form you are given. Copy values exactly as written. Leave out anything the text does not say. "missing" lists the form's keys the text does not give."""


def fill_from_text(kind: str, text: str, complete: Any = None) -> dict[str, Any]:
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    a = adapter(kind)
    form = [{"key": f["key"], "label": f["label"]} for f in a.fields]
    reply = complete(system=PASTE_SYSTEM, messages=[{"role": "user", "content":
                     f"# The form ({a.title})\n{json.dumps(form)}\n\n# What IT sent\n{(text or '')[:6000]}"}], max_tokens=800)
    try:
        got = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
    except ValueError:
        return {"fields": {}, "missing": [f["key"] for f in a.fields]}
    keys = {f["key"] for f in a.fields}
    fields = {k: str(v) for k, v in (got.get("fields") or {}).items() if k in keys and v not in (None, "")}
    # what is still needed, in the form's own words — never a field that has a default or is optional
    missing = [f["label"] for f in a.fields if f["key"] not in fields and not f.get("default")
               and "optional" not in f["label"].lower() and "instead of" not in f["label"].lower()]
    return {"fields": fields, "missing": missing}


DESCRIBE_SYSTEM = """You describe tables to a person who is not technical, so they can choose which to use.
For each table write one short sentence saying what it seems to hold and roughly how much, in plain words.
Reply with ONE JSON object {"<table name>": "<sentence>"}."""


def describe_tables(tables: list[Table], complete: Any = None) -> dict[str, str]:
    if not tables:
        return {}
    if complete is None:
        from services import llm_client
        complete = llm_client.complete
    brief = [{"name": t.name, "rows": t.rows, "columns": [c["name"] for c in t.columns][:30]} for t in tables[:80]]
    try:
        reply = complete(system=DESCRIBE_SYSTEM, messages=[{"role": "user", "content": json.dumps(brief)}], max_tokens=2500)
        got = json.loads(reply[reply.index("{"): reply.rindex("}") + 1])
        return {str(k): str(v)[:240] for k, v in got.items()}
    except Exception:  # noqa: BLE001 — a description is never worth failing the look for
        return {}


def suggest_mode(t: Table, kind: str) -> tuple[str, str]:
    """Read live or bring in a copy — and why, in words."""
    big = (t.size or 0) > 2_000_000_000 or (t.rows or 0) > 5_000_000
    if big and t.live_ok:
        return "live", "Read live: it is large, so nothing is copied."
    if kind in ("sftp", "file", "google_sheets", "web_api", "mongodb"):
        return "copy", "Bring in a copy: refreshed on a schedule or when a file lands."
    return "copy", "Bring in a copy: quick to ask about, and it can be joined with your apps’ data."
