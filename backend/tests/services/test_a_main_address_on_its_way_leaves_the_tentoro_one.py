"""DITANS (wzml1sa6, 2026-12-18): app.ditans.health was named the main address
while its DNS still pointed elsewhere ("waiting"). Every publish then pinned
sign-in (NEXTAUTH_URL) to wzml1sa6.vercel.app, so Google, Microsoft and
LinkedIn were sent to a callback nobody registered, and the Stripe webhook was
registered at an address that only redirects. People were using the live
Tentoro address, ditans-health.apps.tentoro.ai, all along. The domain watch
already fell back to it (`DomainService.main_address`); the publish now does too.
"""
from __future__ import annotations

import json

from services.deploy.sign_in_address import main_domain, published_address, stable_address

SSO = {"signIn": {"sso": [{"id": "google", "name": "Google"}]}}


def _app(tmp_path, domains):
    (tmp_path / ".forge" / "blueprint").mkdir(parents=True)
    (tmp_path / ".forge" / "blueprint" / "current.json").write_text(
        json.dumps({"security": SSO, "deployment": {"domains": domains}}))
    app = tmp_path / "app"
    app.mkdir()
    return app


TENTORO = {"name": "ditans-health.apps.tentoro.ai", "kind": "tentoro", "main": False, "status": "live"}
OWN_WAITING = {"name": "app.ditans.health", "kind": "subdomain", "main": True, "status": "waiting"}
OWN_LIVE = {**OWN_WAITING, "status": "live"}


def test_a_main_address_on_its_way_leaves_the_tentoro_one_in_charge(tmp_path):
    app = _app(tmp_path, [TENTORO, OWN_WAITING])
    assert main_domain(app) == "https://ditans-health.apps.tentoro.ai"
    assert published_address(app, "wzml1sa6") == "https://ditans-health.apps.tentoro.ai"
    assert stable_address(app, "wzml1sa6") == "https://ditans-health.apps.tentoro.ai"


def test_the_main_address_wins_once_it_is_live(tmp_path):
    app = _app(tmp_path, [TENTORO, OWN_LIVE])
    assert published_address(app, "wzml1sa6") == "https://app.ditans.health"


def test_with_no_live_address_a_provider_still_gets_the_alias(tmp_path):
    app = _app(tmp_path, [{**TENTORO, "status": "waiting"}, OWN_WAITING])
    assert main_domain(app) == ""
    assert published_address(app, "wzml1sa6") == "https://wzml1sa6.vercel.app"


def test_the_payment_webhook_asks_the_same_question():
    import routers.deployments as d
    src = open(d.__file__).read()
    assert "main_domain(project.output_dir) or production_alias(slug)" in src
