"""A preview runs under a base path, and so does its Data Studio door (found 2026-12-16, with a real app).

Studio called `http://localhost:<port>/api/forge/studio`; the app serves it at
`http://localhost:<port>/api/projects/<short id>/preview/serve/api/forge/studio`. Without the prefix the app answered
its own HTML 404 page, which Studio reported as "does not have Data Studio's door yet" — so no member could ever
see a row of a previewed app.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from services.data_studio import door


@pytest.mark.asyncio
async def test_the_previews_door_is_under_its_base_path():
    project = SimpleNamespace(short_id="ab12cd34", preview_port=3228, name="Expenses")
    url = await door.base_url(None, project, "preview")
    assert url == "http://localhost:3228/api/projects/ab12cd34/preview/serve"


@pytest.mark.asyncio
async def test_a_preview_that_is_not_running_says_so():
    project = SimpleNamespace(short_id="ab12cd34", preview_port=None, name="Expenses")
    with pytest.raises(door.DoorShut, match="not running here"):
        await door.base_url(None, project, "preview")
