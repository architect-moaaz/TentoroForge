"""An app's `.env.local` holds its secrets. Rewriting it, after an integration
save or a switch change, must not make it readable by other accounts on the
host. It was: the writer renamed a fresh file over the old one at the umask,
and a DITANS SSO save on 2026-12-17 turned 0600 into 0644."""
from __future__ import annotations

import os
import stat
import uuid
from types import SimpleNamespace

import pytest


@pytest.fixture(autouse=True)
def _master_secret(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-master-secret-that-is-long-enough-1234567890")


@pytest.fixture(autouse=True)
def _open_umask():
    old = os.umask(0o022)  # the host's: a file made plainly comes out 0644
    yield
    os.umask(old)


def _mode(p) -> int:
    return stat.S_IMODE(p.stat().st_mode)


class _DB:
    def __init__(self, rows):
        self._rows = rows

    async def execute(self, query):
        descs = getattr(query, "column_descriptions", None) or [{}]
        name = getattr(descs[0].get("entity"), "__name__", "")
        rows = [] if name == "PlatformMcpServer" else self._rows
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: rows))


def _row(provider, key, value):
    from services.platform_integrations_crypto import encrypt
    ct, iv = encrypt(provider, value)
    return SimpleNamespace(provider=provider, key=key, value_ct=ct, value_iv=iv)


async def _save(dir_, rows):
    from services.env_writer import write_env_local_from_platform
    return await write_env_local_from_platform(dir_, uuid.uuid4(), _DB(rows))


@pytest.mark.asyncio
async def test_an_integration_save_keeps_a_locked_file_locked(tmp_path):
    env = tmp_path / ".env.local"
    env.write_text("DATABASE_URL=postgres://x\nCRON_SECRET=kept\n")
    env.chmod(0o600)

    res = await _save(tmp_path, [_row("resend", "RESEND_API_KEY", "re_1")])

    assert res["written"] is True
    assert _mode(env) == 0o600
    text = env.read_text()
    assert "RESEND_API_KEY=re_1" in text
    assert text.count("CRON_SECRET=kept") == 1
    assert not (tmp_path / ".env.local.tmp").exists()


@pytest.mark.asyncio
async def test_the_mode_the_file_had_is_the_mode_it_keeps(tmp_path):
    env = tmp_path / ".env.local"
    env.write_text("DATABASE_URL=postgres://x\n")
    env.chmod(0o640)

    await _save(tmp_path, [_row("resend", "RESEND_API_KEY", "re_1")])

    assert _mode(env) == 0o640


@pytest.mark.asyncio
async def test_a_new_file_of_secrets_is_made_for_its_owner_only(tmp_path):
    await _save(tmp_path, [_row("resend", "RESEND_API_KEY", "re_1")])

    assert _mode(tmp_path / ".env.local") == 0o600


def test_a_leftover_temporary_file_does_not_lend_its_mode(tmp_path):
    from services.env_writer import write_secret_file
    env = tmp_path / ".env.local"
    env.write_text("A=1\n")
    env.chmod(0o600)
    stale = tmp_path / ".env.local.tmp"
    stale.write_text("half")
    stale.chmod(0o666)

    write_secret_file(env, "A=2\n")

    assert env.read_text() == "A=2\n"
    assert _mode(env) == 0o600
    assert not stale.exists()


def test_a_switch_change_keeps_the_file_locked(tmp_path):
    from services import app_settings
    (tmp_path / "package.json").write_text("{}")
    env = tmp_path / ".env.local"
    env.write_text("DATABASE_URL=postgres://x\n")
    env.chmod(0o600)

    app_settings.set_mcp(tmp_path, True)  # rewrites the preview's .env.local itself

    text = env.read_text()
    assert "DATABASE_URL=postgres://x" in text and text != "DATABASE_URL=postgres://x\n"
    assert _mode(env) == 0o600
