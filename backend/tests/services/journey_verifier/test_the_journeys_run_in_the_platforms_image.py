"""The platform's image (backend/Dockerfile) has no repository root and no repository `node_modules`: Playwright lives in
`/opt/review-node/node_modules` (`FORGE_PLAYWRIGHT_MODULES`). The journeys are a Playwright TEST file that imports
`@playwright/test` and `postgres`; neither was in the image, and the harness looked only in the repository. Found by
building the image's own Playwright setup, 2026-11-27."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from services.journey_verifier import harness
from services.journey_verifier.emitter import DRIVER_SPEC_TS, PLAYWRIGHT_CONFIG_TS

BACKEND = Path(__file__).resolve().parents[3]


def _fake_modules(root: Path, *, test_package: bool = True) -> Path:
    mods = root / "node_modules"
    (mods / "playwright").mkdir(parents=True)
    (mods / "playwright" / "cli.js").write_text("// cli", encoding="utf-8")
    if test_package:
        (mods / "@playwright" / "test").mkdir(parents=True)
    return mods


def test_the_image_installs_the_test_runner_and_the_database_client_beside_playwright():
    docker = (BACKEND / "Dockerfile").read_text(encoding="utf-8")
    assert "@playwright/test@" in docker and "postgres" in docker.split("/opt/review-node", 1)[1].split("FORGE_PLAYWRIGHT_MODULES", 1)[0]


def test_playwright_is_found_where_the_image_keeps_it_when_the_checkout_has_none(tmp_path, monkeypatch):
    image = _fake_modules(tmp_path / "image")
    monkeypatch.setenv("FORGE_PLAYWRIGHT_MODULES", str(image))
    cmd, via_cmd = harness.playwright_command(tmp_path / "no-repository-here")
    assert cmd[1:] == [str(image / "playwright" / "cli.js"), "test"] and via_cmd is False


@pytest.mark.skipif(os.name == "nt", reason="a link needs a privilege on Windows; a checkout there already has the folder above")
def test_the_journeys_folder_is_given_the_image_s_modules_so_both_imports_resolve(tmp_path, monkeypatch):
    image = _fake_modules(tmp_path / "image")
    monkeypatch.setenv("FORGE_PLAYWRIGHT_MODULES", str(image))
    journeys = tmp_path / "app" / "journeys"
    journeys.mkdir(parents=True)
    harness.link_node_modules(journeys, tmp_path / "no-repository-here")
    assert (journeys / "node_modules").is_symlink() and (journeys / "node_modules" / "@playwright" / "test").exists()


def test_a_machine_that_already_resolves_the_runner_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_PLAYWRIGHT_MODULES", str(_fake_modules(tmp_path / "image")))
    checkout = tmp_path / "checkout"
    _fake_modules(checkout)                                    # the repository's own node_modules, above the app
    journeys = checkout / "output" / "app" / "journeys"
    journeys.mkdir(parents=True)
    harness.link_node_modules(journeys, checkout)
    assert not (journeys / "node_modules").exists()


def test_chrome_in_a_container_is_told_not_to_use_its_small_shared_memory():
    assert '"--disable-dev-shm-usage"' in PLAYWRIGHT_CONFIG_TS
    assert "--disable-dev-shm-usage" in (BACKEND / "scripts" / "page_shots.mjs").read_text(encoding="utf-8")


def test_the_database_names_the_journeys_build_are_quoted():
    assert "const quoted = (name: string)" in DRIVER_SPEC_TS
    assert 'FROM "${child}"' not in DRIVER_SPEC_TS and 'WHERE "${fk}"' not in DRIVER_SPEC_TS


def test_a_failed_journeys_files_go_beside_the_app_not_into_the_folder_the_run_was_started_from():
    # started from `/` with no package.json above the journeys, Playwright wrote to `/test-results` and died on EACCES (Linux test, 2026-11-27)
    assert 'outputDir: path.join(__dirname, "..", "test-results")' in PLAYWRIGHT_CONFIG_TS
