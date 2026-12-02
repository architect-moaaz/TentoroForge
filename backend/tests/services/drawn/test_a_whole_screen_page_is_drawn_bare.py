"""A signed-in page that says it is its own whole screen is shown without its
portal's sidebar and top bar, whether or not the design drew it — DITANS's
onboarding steps added after the design (mobile, verification) came out with
the dashboard menu beside an unfinished sign-up (RT-01/RT-05, 2026-12-01)."""
from services.drawn.project import bare_routes


def _doc(**extra):
    return {"pages": [
        {"id": "PAGE-1", "route": "/onboarding/mobile", "wholeScreen": True, **extra},
        {"id": "PAGE-2", "route": "/home"},
        {"id": "PAGE-3", "route": "/onboarding/old", "wholeScreen": True, "status": "DEPRECATED"},
        {"id": "PAGE-4", "route": "/settings", "wholeScreen": False},
    ], "drawnViews": []}


def test_a_whole_screen_page_is_bare(tmp_path):
    assert bare_routes(_doc(), tmp_path) == ["/onboarding/mobile"]


def test_a_page_that_does_not_say_so_keeps_its_frame(tmp_path):
    routes = bare_routes(_doc(), tmp_path)
    assert "/home" not in routes and "/settings" not in routes and "/onboarding/old" not in routes
