"""Every app must carry the door that asks Forge who may come in, and the page
a refused person is sent to: without either, a published app lets everyone in
or sends them to a page that is not there."""
from pathlib import Path

from services.smith import sync_app

BACKEND = Path(__file__).resolve().parents[2]


def test_the_door_and_its_page_are_part_of_what_a_sync_places():
    assert "src/lib/forge-door.ts" in sync_app.AUTH_FOUNDATION_FILES
    assert (BACKEND / "templates/app-foundation/src/lib/forge-door.ts").is_file()
    assert "request-access" in str(sync_app.AUTH_ROUTES)
    assert (BACKEND / "templates/runtime/api-auth-request-access/route.ts").is_file()


def test_a_new_app_is_given_the_page_too():
    assert "request-access" in (BACKEND / "services/runtime_injector.py").read_text()
