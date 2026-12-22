"""An outside source is an address a person types, and Forge connects to it from inside its own network (2026-12-16).

Found by reading the adapters: nothing stopped an address from aiming Forge at its own machine, at the cloud's
metadata service, or at a unix socket; a database called `x options=-c default_transaction_read_only=off` became a
second setting (so the read-only promise was a suggestion); a web answer of any size was read into memory.
Everything here runs offline: literal addresses, and a stand-in for the web."""
from __future__ import annotations

import pytest

from services.data_studio import sources as S


@pytest.fixture(autouse=True)
def _no_flag(monkeypatch):
    monkeypatch.delenv("FORGE_STUDIO_ALLOW_PRIVATE_SOURCES", raising=False)


@pytest.fixture(autouse=True)
def _stand_in_names(monkeypatch):
    """The stand-in web answers for `*.example.invalid`; so does a stand-in DNS, with a public address (a name
    that does not resolve is refused)."""
    import socket
    real = socket.getaddrinfo

    def resolve(host, *a, **k):
        if str(host).endswith(".example.invalid"):
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]
        return real(host, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", resolve)


METADATA = ["169.254.169.254", "169.254.0.1", "fd00:ec2::254", "0.0.0.0", "224.0.0.1", "::ffff:169.254.169.254", "[fe80::1]"]
PRIVATE = ["127.0.0.1", "localhost", "10.1.2.3", "192.168.0.9", "172.20.0.1", "100.100.100.200", "::1", "::ffff:127.0.0.1"]
NOT_A_HOST = ["", "  ", "/var/run/postgresql", "/tmp", "db.example.com host=evil", "a,b", "db.example.com:5432",
              "x" * 300, "db.example.com\nhost=evil", "-bad.example.com", "db .example.com", "db.example.com;", "'quote"]


@pytest.mark.parametrize("host", METADATA)
def test_metadata_and_link_local_addresses_are_never_reached(host, monkeypatch):
    with pytest.raises(S.SourceProblem):
        S.guard_host(host)
    monkeypatch.setenv("FORGE_STUDIO_ALLOW_PRIVATE_SOURCES", "1")      # not even for a self-hosted Forge
    with pytest.raises(S.SourceProblem):
        S.guard_host(host)


@pytest.mark.parametrize("host", PRIVATE)
def test_the_servers_own_machine_and_private_networks_are_closed_unless_the_operator_opens_them(host, monkeypatch):
    with pytest.raises(S.SourceProblem, match="private network|never connects"):
        S.guard_host(host)
    monkeypatch.setenv("FORGE_STUDIO_ALLOW_PRIVATE_SOURCES", "1")
    assert S.guard_host(host)


@pytest.mark.parametrize("host", NOT_A_HOST)
def test_a_host_is_a_plain_name_or_number_and_nothing_else(host, monkeypatch):
    with pytest.raises(S.SourceProblem):
        S.guard_host(host)
    monkeypatch.setenv("FORGE_STUDIO_ALLOW_PRIVATE_SOURCES", "1")
    with pytest.raises(S.SourceProblem):
        S.guard_host(host)


def test_a_public_address_is_fine():
    assert S.guard_host("8.8.8.8") == "8.8.8.8" and S.guard_host("2001:4860:4860::8888")


@pytest.mark.parametrize("port", ["0", "65536", "-1", "abc", "5432; DROP", "1e3"])
def test_a_port_is_a_number_in_range(port):
    with pytest.raises(S.SourceProblem):
        S.guard_port(port, 5432)


def test_a_missing_port_takes_the_default():
    assert S.guard_port("", 5432) == 5432 and S.guard_port(None, 3306) == 3306 and S.guard_port(" 6543 ", 1) == 6543


# ── connection strings ──────────────────────────────────────────────────────

def _cfg(**kw):
    return {"host": "8.8.8.8", "database": "app", "user": "reader", "password": "pw", **kw}


def test_a_database_name_cannot_become_a_second_setting():
    from psycopg2.extensions import parse_dsn

    evil = "app options=-c default_transaction_read_only=off host=169.254.169.254"
    parsed = parse_dsn(S.Postgres()._dsn(_cfg(database=evil)))
    assert parsed["dbname"] == evil                              # one value, whole
    assert parsed["host"] == "8.8.8.8" and "options" not in parsed
    for field in ("user", "password"):
        parsed = parse_dsn(S.Postgres()._dsn(_cfg(**{field: "a b'c\\d host=evil"})))
        assert parsed["host"] == "8.8.8.8"


def test_a_password_with_spaces_and_quotes_now_connects_as_typed():
    from psycopg2.extensions import parse_dsn

    assert parse_dsn(S.Postgres()._dsn(_cfg(password="it's a pass word\\")))["password"] == "it's a pass word\\"


def test_postgres_refuses_an_inward_host_before_any_connection(monkeypatch):
    import psycopg2

    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: pytest.fail("connected"))
    for host in ("127.0.0.1", "169.254.169.254", "/var/run/postgresql"):
        with pytest.raises(S.SourceProblem):
            S.Postgres().test(_cfg(host=host))


def test_postgres_live_attach_quotes_names():
    setup, ref = S.Postgres().duck(_cfg(schema='pu"blic'), 'ord"ers', "a1")
    assert ref == 'a1."pu""blic"."ord""ers"'
    assert any(st.startswith("ATTACH") and "READ_ONLY" in st for st in setup)


def test_mysql_live_attach_refuses_values_that_would_become_more_settings():
    ok = S.MySQL().duck(_cfg(), "t", "m1")
    assert "host=8.8.8.8" in ok[0][-1]
    for bad in ({"password": "a b"}, {"user": "u host=evil"}, {"database": "d'x"}, {"password": "p;q"}):
        with pytest.raises(S.SourceProblem):
            S.MySQL().duck(_cfg(**bad), "t", "m1")
    with pytest.raises(S.SourceProblem):
        S.MySQL().duck(_cfg(host="127.0.0.1"), "t", "m1")


def _driver(monkeypatch, name, **attrs):
    """A stand-in for a driver this machine may not have: any attempt to connect fails the test."""
    import sys
    import types

    mod = types.ModuleType(name)
    for k in attrs:
        setattr(mod, k, lambda *a, **kw: pytest.fail(f"{name}.{k} was used: connected"))
    monkeypatch.setitem(sys.modules, name, mod)


def test_mysql_refuses_an_inward_host_before_connecting(monkeypatch):
    _driver(monkeypatch, "pymysql", connect=1)
    with pytest.raises(S.SourceProblem):
        S.MySQL().test(_cfg(host="10.0.0.5"))


@pytest.mark.parametrize("uri", ["mongodb://u:p@169.254.169.254/db", "mongodb://u:p@127.0.0.1:27017/db", "mongodb://ok.example.com,127.0.0.1/db",
                                 "mongodb+srv://u:p@localhost/db", "http://169.254.169.254/", "mongodb://u:p@/tmp/mongo.sock", "nonsense"])
def test_mongo_refuses_inward_or_odd_connection_strings(uri, monkeypatch):
    _driver(monkeypatch, "pymongo", MongoClient=1)
    with pytest.raises(S.SourceProblem):
        S.Mongo().test({"uri": uri, "database": "db"})


def test_sftp_refuses_an_inward_host(monkeypatch):
    _driver(monkeypatch, "paramiko", Transport=1)
    with pytest.raises(S.SourceProblem):
        S.SFTP().test({"host": "127.0.0.1", "user": "u", "password": "p"})


# ── the web ─────────────────────────────────────────────────────────────────

def _mock(handler):
    import httpx
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("url", ["http://169.254.169.254/latest/meta-data/iam/security-credentials/", "http://127.0.0.1:6500/api/auth/me",
                                 "http://localhost/", "http://[::1]/", "file:///etc/passwd", "ftp://example.com/x", "gopher://x/", "//evil.example.com", "not a url", ""])
def test_a_web_source_cannot_be_aimed_inward(url):
    with pytest.raises(S.SourceProblem):
        S.http_get(url, transport=_mock(lambda r: pytest.fail("a request was made")))


def test_a_redirect_to_an_inward_address_is_stopped_at_the_hop():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        # the request goes to the address that was checked; the site's own name stays in the Host header
        if request.headers["host"] == "data.example.invalid":
            return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data/"})
        pytest.fail(f"followed to {request.url}")

    with pytest.raises(S.SourceProblem):
        S.http_get("https://data.example.invalid/feed", follow=True, transport=_mock(handler))


def test_a_redirect_is_not_followed_unless_asked_for():
    import httpx

    got = S.http_get("https://data.example.invalid/x", transport=_mock(lambda r: httpx.Response(302, headers={"location": "http://127.0.0.1/"})))
    assert got.status_code == 302


def test_an_answer_that_is_too_big_is_cut_off_not_held_in_memory(monkeypatch):
    import httpx

    monkeypatch.setattr(S, "MAX_FETCH_BYTES", 10_000)
    big = httpx.Response(200, content=b"x" * 50_000)
    with pytest.raises(S.SourceProblem, match="larger than"):
        S.http_get("https://data.example.invalid/big", transport=_mock(lambda r: big))


def test_an_ordinary_json_answer_still_reads():
    import httpx

    got = S.http_get("https://data.example.invalid/ok", {"Authorization": "k"},
                     transport=_mock(lambda r: httpx.Response(200, json={"data": {"items": [{"a": 1}]}}, headers={"x": r.headers.get("authorization", "")})))
    assert got.status_code == 200 and got.json() == {"data": {"items": [{"a": 1}]}}


def test_the_web_api_adapter_goes_through_the_guard(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("a client was made"))
    with pytest.raises(S.SourceProblem):
        S.WebAPI().test({"url": "http://169.254.169.254/latest/meta-data/"})


# ── 2026-12-19 review: a name checked once can answer differently when Forge connects ──

def test_a_name_that_does_not_resolve_is_refused_not_waved_through(monkeypatch):
    """It passed unchecked: a name with no answer at check time, then a private one at connect time."""
    import socket

    def nothing(*a, **k):
        raise socket.gaierror("no such name")
    monkeypatch.setattr(socket, "getaddrinfo", nothing)
    with pytest.raises(S.SourceProblem, match="cannot find a server"):
        S.guard_host("db.example.com")


def test_a_mongo_srv_name_has_every_server_it_lists_checked(monkeypatch):
    """Only the +srv name was checked; the servers pymongo connects to are its SRV record's targets."""
    import socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(0, 0, 0, "", ("10.0.0.5" if host == "inside.example.com" else "8.8.8.8", 0))])
    monkeypatch.setattr(S, "_srv_targets", lambda name: ["shard-00.example.com", "inside.example.com"])
    with pytest.raises(S.SourceProblem, match="private network"):
        S.Mongo()._client({"uri": "mongodb+srv://u:p@cluster.example.com/db", "database": "db"})


# ── DNS rebinding: the address that was checked is the address that is used ─────────────────────

def test_a_name_that_turns_private_after_the_first_look_is_refused(monkeypatch):
    import httpx

    answers = iter(["93.184.216.34", "127.0.0.1", "127.0.0.1"])  # public first, then the machine itself
    monkeypatch.setattr(S.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", (next(answers), 0))])
    with pytest.raises(S.SourceProblem):
        S.http_get("https://rebind.example/feed", transport=_mock(lambda r: pytest.fail("a request was made")))


def test_a_web_fetch_connects_by_the_checked_address_and_keeps_the_sites_name(monkeypatch):
    import httpx

    monkeypatch.setattr(S.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        return httpx.Response(200, content=b"ok")

    assert S.http_get("https://site.example/feed", transport=_mock(handler)).status_code == 200
    assert seen == [("93.184.216.34", "site.example", "site.example")]


def test_a_database_is_reached_by_the_address_that_was_checked(monkeypatch):
    monkeypatch.setattr(S.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("93.184.216.34", 0))])
    assert S.pinned("db.example.com") == "93.184.216.34"
    dsn = S.Postgres()._dsn({"host": "db.example.com", "database": "d", "user": "u", "password": "p"})
    assert "hostaddr=93.184.216.34" in dsn and "host=db.example.com" in dsn
