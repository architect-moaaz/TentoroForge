"""The platform's backend is told where the SAML bridge is, and a host without one still starts.

`services/sso/jackson_client.py` reads JACKSON_URL and JACKSON_API_KEY from the backend's own environment, and the
backend container gets only the names `docker-compose.prod.yml` lists for it. Before this, the bridge could run
(`--profile sso`) while the backend was never told: every SAML connection said "the bridge is not hosted here".
"""
from __future__ import annotations

from pathlib import Path

import yaml

COMPOSE = Path(__file__).resolve().parents[3] / "docker-compose.prod.yml"


def _services() -> dict:
    return yaml.safe_load(COMPOSE.read_text("utf-8"))["services"]


def test_the_backend_is_given_the_bridge_settings():
    env = _services()["backend"]["environment"]
    for name in ("JACKSON_URL", "JACKSON_API_KEY", "JACKSON_EXTERNAL_URL", "JACKSON_SAML_AUDIENCE"):
        assert name in env, name


def test_the_issuer_apps_are_given_is_the_bridges_public_address():
    # The issuer an app signs in with is JACKSON_URL (register_connection), and apps run on other hosts: it must
    # be the address the bridge is reached at from outside, the same one the bridge itself is told it lives at.
    services = _services()
    assert services["backend"]["environment"]["JACKSON_URL"] == "${JACKSON_EXTERNAL_URL:-}"
    assert services["jackson"]["environment"]["EXTERNAL_URL"] == "${JACKSON_EXTERNAL_URL:-}"


def test_no_bridge_setting_is_required():
    # Compose checks every service's variables on every command; a required one would stop a host with no bridge.
    env = _services()["backend"]["environment"]
    for name, value in env.items():
        if name.startswith("JACKSON_"):
            assert ":?" not in str(value), name


def test_the_bridge_reports_nothing_to_its_vendor():
    # Jackson sends anonymous analytics to BoxyHQ by default ("Anonymous analytics enabled" at start-up).
    env = _services()["jackson"]["environment"]
    assert str(env.get("DO_NOT_TRACK")) == "1" and str(env.get("BOXYHQ_NO_ANALYTICS")) == "1"
