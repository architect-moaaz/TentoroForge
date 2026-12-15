"""A run of ONE journey opens that journey's pages first, not every journey's: the warm-up used to spend its time on pages nobody was
about to use and meet the chosen page cold (taskMate /account, 2026-12-02: the first try timed out at 369 s after saving its change,
and the retry judged the app by the data the first try had changed)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from services.journey_verifier import harness

JOURNEYS = {"journeys": [
    {"slug": "create-board", "steps": [{"kind": "login_as", "email": "a@x", "password": "p"}, {"kind": "visit", "route": "/boards"},
                                       {"kind": "visit", "route": "/boards/new"}]},
    {"slug": "update-profile", "steps": [{"kind": "login_as", "email": "a@x", "password": "p"}, {"kind": "visit", "route": "/account"}]},
]}


def _serve():
    seen: list[str] = []

    class H(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append(self.path)
            body = json.dumps({"csrfToken": "t"}).encode() if self.path.startswith("/api/auth/csrf") else b"<html></html>"
            self.send_response(200); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)

        do_POST = do_GET  # noqa: N815

        def log_message(self, *a):  # noqa: D401
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, seen


def _pages(tmp_path, only):
    (tmp_path / "journeys.json").write_text(json.dumps(JOURNEYS), encoding="utf-8")
    srv, seen = _serve()
    try:
        out = harness.warm_up(f"http://127.0.0.1:{srv.server_port}", tmp_path, "journeys.json", only=only)
    finally:
        srv.shutdown()
    return out, [p for p in seen if not p.startswith("/api/")]


def test_a_chosen_journey_has_only_its_own_pages_opened(tmp_path):
    out, pages = _pages(tmp_path, ["update-profile"])
    assert pages == ["/login", "/account"] and out["pages"] == 2


def test_no_choice_still_opens_every_page(tmp_path):
    _, pages = _pages(tmp_path, None)
    assert pages == ["/login", "/boards", "/boards/new", "/account"]


def test_the_warm_up_has_time_for_a_cold_page_on_a_busy_computer():
    assert harness.WARM_TOTAL_S >= 300


def test_the_suite_hands_the_chosen_journeys_to_the_warm_up():
    import inspect
    assert "warm_up(base_url, journeys_dir" in inspect.getsource(harness.run_journey_suite)
    assert "only=only)" in inspect.getsource(harness.run_journey_suite).split("warm_up(base_url")[1].split("\n")[0]
