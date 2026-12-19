"""An app's door, in words, and the one button that makes it ready (2026-12-16).

Only owners and admins see the door's state and can prepare it; a member sees neither. A missing key or file is
said as what it means (only admins see rows until it's fixed), never a bare error."""
from __future__ import annotations

import pytest

from services.data_studio import doorway
from tests.routers.test_data_studio_saved_items_and_sharing import studio  # noqa: F401 — the fixture


def test_state_says_what_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "x" * 32)
    from services import app_settings

    assert doorway.state(None)["ready"] is False
    nothing = doorway.state(tmp_path)
    assert nothing == {**nothing, "key": False, "file": False, "ready": False} and "Not ready" in nothing["say"]

    app_settings.studio_key(tmp_path)                         # the key alone
    keyed = doorway.state(tmp_path)
    assert keyed["key"] and not keyed["file"] and not keyed["ready"] and "not the door yet" in keyed["say"]

    door = tmp_path / doorway.DOOR_FILE                       # key and file: ready
    door.parent.mkdir(parents=True)
    door.write_text("x")
    assert doorway.state(tmp_path)["ready"] is True


def test_state_never_contains_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "x" * 32)
    from services import app_settings

    key = app_settings.studio_key(tmp_path)
    assert key and key not in repr(doorway.state(tmp_path))


def test_prepare_refuses_in_words_when_the_platform_cannot_keep_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("FORGE_INTEGRATIONS_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="cannot keep secrets"):
        doorway.prepare(tmp_path, None)


@pytest.mark.asyncio
async def test_an_admin_sees_the_state_and_a_member_does_not(studio):
    seen = (await studio.owner.get(studio.base)).json()
    app = next(a for a in seen["apps"] if a["short_id"] == "ab12")
    assert app["door"]["ready"] is False and "Not ready" in app["door"]["say"]
    mine = (await studio.member.get(studio.base)).json()
    assert all(a.get("door") is None for a in mine["apps"])   # a member is not told how the app is wired


@pytest.mark.asyncio
async def test_only_admins_prepare_and_it_says_what_happened(studio, monkeypatch, tmp_path):
    from services.data_studio import org as O
    o, m, b = studio.owner, studio.member, studio.base
    assert (await m.post(f"{b}/apps/ab12/prepare")).status_code == 403
    assert (await o.post(f"{b}/apps/nope/prepare")).status_code == 404

    # an app with no files here cannot be prepared: said in words, not a crash
    nofiles = await o.post(f"{b}/apps/ab12/prepare")
    assert nofiles.status_code == 409 and "no files" in nofiles.json()["detail"]

    real = O.apps_catalogue

    async def with_files(db, org):
        cat, found = await real(db, org)
        for p in found:
            p.output_dir = str(tmp_path)
        return cat, found

    monkeypatch.setattr(O, "apps_catalogue", with_files)
    asked = []

    def ok(output_dir, doc):
        asked.append(output_dir)
        return {"changed": ["src/app/api/forge/studio/route.ts"], "state": {"key": True, "file": True, "ready": True, "say": "Ready"},
                "note": "The preview picks the key up when it restarts."}

    monkeypatch.setattr(doorway, "prepare", ok)
    done = await o.post(f"{b}/apps/ab12/prepare")
    assert done.status_code == 200 and done.json()["state"]["ready"] is True and asked

    def cannot(output_dir, doc):
        raise RuntimeError("The platform cannot keep secrets yet.")

    monkeypatch.setattr(doorway, "prepare", cannot)
    refused = await o.post(f"{b}/apps/ab12/prepare")
    assert refused.status_code == 409 and "cannot keep secrets" in refused.json()["detail"]
