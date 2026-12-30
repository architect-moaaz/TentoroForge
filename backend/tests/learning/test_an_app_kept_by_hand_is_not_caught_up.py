"""An app kept by hand is not written out again when the platform changes (2026-12-30).

`sync_app.catch_up` writes an app out again once per platform version: the engine, the SDK, the platform's pages. It ran
at the start of any Smith turn on the app and whenever one of its business rules was saved, and it did not ask
`learning.events.kept_by_hand`, so the marker stopped Forge's learning but not this. Now it does, and leaves the app's
stamp as it was, so the day the marker goes the app catches up as any other. A publish still brings a kept app to the
current platform: its keepers publish it on purpose, and their scripts are built on that.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from services.blueprint.service import BlueprintService
from services.learning import events
from services.smith import sync_app


def _app(tmp_path: Path, *, kept: bool, stamp: str = "an-older-platform") -> Path:
    BlueprintService.create(output_dir=tmp_path, app_id="t", name="Shop", domain="retail").save()
    (tmp_path / "app").mkdir(exist_ok=True)
    (tmp_path / "app" / "package.json").write_text("{}")
    (tmp_path / ".forge" / sync_app.STAMP_FILE).write_text(stamp)
    if kept:
        (tmp_path / events.KEPT_BY_HAND).write_text("published from its own scripts")
    return tmp_path


@pytest.fixture
def syncs(monkeypatch):
    done: list[str] = []
    monkeypatch.setattr(sync_app, "sync", lambda svc, root: done.append(root) or
                        {"changed": ["src/sdk/i18n.tsx"], "added": [], "removed": []})
    monkeypatch.setitem(sync_app._STAMP, "v", "the-current-platform")
    return done


def _stamp(out: Path) -> str:
    return (out / ".forge" / sync_app.STAMP_FILE).read_text()


def test_a_smith_turn_does_not_write_a_kept_app_out_again(tmp_path, syncs):
    from services.smith4.handle import _engine_current
    out = _app(tmp_path, kept=True)
    assert _engine_current(str(out)) == []
    assert syncs == [], "nothing of the app is written"
    assert _stamp(out) == "an-older-platform", "its stamp is left as it is"


def test_saving_a_rule_does_not_write_a_kept_app_out_again(tmp_path, syncs, monkeypatch):
    from services import business_rules
    from services.blueprint import projection
    out = _app(tmp_path, kept=True)
    monkeypatch.setattr(projection, "project_business_rules", lambda doc, app: {"files": ["src/rules/rules.json"]})
    files = business_rules._project(SimpleNamespace(output_dir=str(out), doc={}))
    assert files == ["src/rules/rules.json"], "the rule the person saved is still written"
    assert syncs == [] and _stamp(out) == "an-older-platform", "but the app is not caught up"


def test_an_app_not_kept_by_hand_is_caught_up_as_before(tmp_path, syncs, monkeypatch):
    from services import business_rules
    from services.blueprint import projection
    from services.smith4.handle import _engine_current
    out = _app(tmp_path, kept=False)
    assert _engine_current(str(out)) == ["src/sdk/i18n.tsx"]
    assert _stamp(out) == "the-current-platform"
    (out / ".forge" / sync_app.STAMP_FILE).write_text("an-older-platform")
    monkeypatch.setattr(projection, "project_business_rules", lambda doc, app: {"files": []})
    business_rules._project(SimpleNamespace(output_dir=str(out), doc={}))
    assert len(syncs) == 2, "a Smith turn and a saved rule each catch it up"


def test_the_marker_gone_the_app_catches_up(tmp_path, syncs):
    out = _app(tmp_path, kept=True)
    assert sync_app.catch_up(str(out)) == []
    (out / events.KEPT_BY_HAND).unlink()
    assert sync_app.catch_up(str(out)) == ["src/sdk/i18n.tsx"]
    assert _stamp(out) == "the-current-platform"


def test_an_unreadable_marker_keeps_the_app_alone(tmp_path, syncs):
    out = _app(tmp_path, kept=False)
    (out / events.KEPT_BY_HAND).mkdir()                  # there, but not a file it can read
    assert sync_app.catch_up(str(out)) == [] and syncs == []


def test_a_publish_still_brings_a_kept_app_to_the_current_platform(tmp_path, monkeypatch):
    from services.deploy import vercel_provider as V
    out = _app(tmp_path, kept=True)
    refreshed: list[str] = []
    monkeypatch.setattr(sync_app, "refresh_frame", lambda root, doc: refreshed.append("frame") or [])
    monkeypatch.setattr(sync_app, "refresh_engine", lambda root, doc: refreshed.append("engine") or [])
    V._refresh_platform_files(out / "app")
    assert refreshed == ["frame", "engine"], "a publish refreshes the engine and frame whatever the marker says"
    assert (out / "app" / "src" / "sdk" / "i18n.tsx").is_file(), "and the platform's files it always copies"


@pytest.mark.parametrize("kept", [True, False])
def test_preparing_the_data_studio_door_leaves_a_kept_app_s_files_alone(tmp_path, monkeypatch, kept):
    from services import app_settings
    from services.data_studio import doorway
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "x" * 32)
    out = _app(tmp_path, kept=kept)
    refreshed: list[str] = []
    envs: list[str] = []
    monkeypatch.setattr(sync_app, "refresh_engine", lambda root, doc, complete=True: refreshed.append(str(root)) or [])
    monkeypatch.setattr(app_settings, "write_preview_env", lambda output_dir: envs.append(str(output_dir)))
    doorway.prepare(out, {})
    assert app_settings.studio_key(out, make=False), "the app gets its key either way"
    assert envs == [str(out)], "and the preview's environment"
    assert refreshed == ([] if kept else [str(out / "app")]), \
        "a kept app's engine, SDK and pages are not written over; its door comes with its next publish"
