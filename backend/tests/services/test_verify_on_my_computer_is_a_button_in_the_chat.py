"""The chat's "Verify on my computer": the button, the command the person is given, and the report.

The run itself (the doors, the runner) is `test_a_run_can_be_walked_from_the_persons_own_computer`;
this is what the person sees in the chat around it.
"""
from __future__ import annotations

import threading

import pytest

from routers import blueprint_generate as bg
from services import remote_verify


class _Chat:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def __call__(self, kind, data):
        self.events.append((kind, data))

    def messages(self) -> list[dict]:
        return [d for k, d in self.events if k == "message"]

    def done(self) -> dict:
        return next(d for k, d in self.events if k == "review" and d.get("phase") == "done")


def _run(status="ready", results=None, claimed=True):
    run = remote_verify.RemoteRun(token="TOK123", output_dir=None, app_root=None)  # type: ignore[arg-type]
    run.status = status
    run.results = results
    run.ready.set()
    if claimed:
        run.claimed.set()
    run.finished.set()
    return run


# ── the button ───────────────────────────────────────────────────────────────

def test_the_offer_has_the_button_and_declining_is_still_last():
    assert bg.REMOTE_VERIFY_OPTION in bg._VERIFY_OFFER_OPTIONS
    assert bg._VERIFY_OFFER_OPTIONS[0] == "Verify & fix" and bg._VERIFY_OFFER_OPTIONS[-1] == "Not now"


@pytest.mark.parametrize("text", ["Verify on my computer", "verify on my pc.", "  Verify  on my computer ", "test on my computer"])
def test_the_button_and_its_typed_phrasings_start_the_run_on_the_persons_computer(text):
    assert bg._is_remote_verify_consent(text) is True
    assert bg._is_verify_consent(text) is False        # never also the run on the server


@pytest.mark.parametrize("text", ["Verify & fix", "verify", "did you verify it on my computer?", "Not now", "run it on my computer please maybe"])
def test_nothing_else_is_mistaken_for_the_button(text):
    assert bg._is_remote_verify_consent(text) is False


# ── the command card ─────────────────────────────────────────────────────────

def test_the_card_gives_the_download_the_command_and_what_is_needed(monkeypatch):
    import config
    monkeypatch.setattr(config, "FORGE_PUBLIC_URL", "https://forge.example.com")
    card = bg._runner_card("TOK123")
    assert "https://forge.example.com/api/remote-verify/runner.mjs" in card
    assert "node forge_runner.mjs https://forge.example.com TOK123" in card
    assert "Node 18" in card and "150 MB" in card and "copy of your data" in card


# ── the run, as the chat tells it ────────────────────────────────────────────

def test_a_finished_run_ends_in_the_same_kind_of_report_and_says_what_it_did_not_cover(monkeypatch):
    rows = [{"slug": "make-board", "name": "Make a board", "viewport": "desktop", "status": "passed",
             "failing_step": None, "failure": None}]
    monkeypatch.setattr(remote_verify, "start", lambda out, root: _run(status="running", results={"ran": True, "error": None, "results": rows}))
    chat = _Chat()
    bg._run_remote_review("out", "root", emit=chat)
    texts = [m["text"] for m in chat.messages()]
    assert any("TOK123" in t and "node forge_runner.mjs" in t for t in texts)          # the command was given
    assert any("connected" in t for t in texts)
    report = texts[-1]
    assert "Make a board" in report and "I haven't changed anything" in report
    assert "Not covered by this run" in report and "phone app's screens" in report     # honest about the rest
    assert chat.done() == {"phase": "done", "skipped": False, "converged": True, "recomposed": [],
                           "remaining": [], "refused": [], "unrepaired": []}


def test_a_journey_that_failed_means_the_run_did_not_converge(monkeypatch):
    rows = [{"slug": "make-board", "name": "Make a board", "viewport": "desktop", "status": "failed",
             "failing_step": "Press Save", "failure": "no button"}]
    monkeypatch.setattr(remote_verify, "start", lambda out, root: _run(status="running", results={"ran": True, "error": None, "results": rows}))
    chat = _Chat()
    bg._run_remote_review("out", "root", emit=chat)
    assert chat.done()["converged"] is False
    assert "Press Save" in chat.messages()[-1]["text"]


def test_a_copy_nobody_comes_for_is_let_go_and_the_person_can_try_again(monkeypatch):
    run = _run(status="ready", claimed=False)
    run.finished.clear()
    monkeypatch.setattr(remote_verify, "start", lambda out, root: run)
    monkeypatch.setattr(remote_verify, "READY_TTL_S", 0.05)
    chat = _Chat()
    bg._run_remote_review("out", "root", emit=chat)
    last = chat.messages()[-1]
    assert "shut the copy down" in last["text"] and bg.REMOTE_VERIFY_OPTION in last["options"]
    assert run.status == "expired" and run.finished.is_set()      # the copy comes down
    assert chat.done()["skipped"] is True


def test_a_copy_that_could_not_start_says_so_and_changes_nothing(monkeypatch):
    run = _run(status="failed")
    run.error = "no docker"
    monkeypatch.setattr(remote_verify, "start", lambda out, root: run)
    chat = _Chat()
    bg._run_remote_review("out", "root", emit=chat)
    assert "no docker" in chat.messages()[-1]["text"] and "Nothing was changed" in chat.messages()[-1]["text"]
    assert chat.done()["skipped"] is True


def test_a_runner_that_never_reports_back_leaves_no_report_to_invent(monkeypatch):
    monkeypatch.setattr(remote_verify, "start", lambda out, root: _run(status="running", results=None))
    chat = _Chat()
    bg._run_remote_review("out", "root", emit=chat)
    assert "never sent its results" in chat.messages()[-1]["text"]
    assert chat.done()["skipped"] is True


# ── one runner per run ───────────────────────────────────────────────────────

def test_a_second_computer_with_the_same_key_gets_nothing():
    run = remote_verify.RemoteRun(token="t", output_dir=None, app_root=None)  # type: ignore[arg-type]
    run.status, run.port, run.files = "ready", 1, {"journeys.json": b"{}"}
    remote_verify.manifest(run)
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.manifest(run)


def test_abandoning_a_run_lets_its_copy_go():
    run = remote_verify.RemoteRun(token="t", output_dir=None, app_root=None)  # type: ignore[arg-type]
    run.status = "ready"
    remote_verify.abandon(run, "no one came")
    assert run.status == "expired" and run.finished.is_set()



# ── a server with two workers (the platform's image runs `uvicorn --workers 2`) ─────────────────────────────────────────

def test_a_server_with_several_workers_says_so_instead_of_handing_out_a_run_it_cannot_follow(monkeypatch):
    import multiprocessing

    from routers import blueprint_generate as bg
    from services import remote_verify

    started = []
    monkeypatch.setattr(remote_verify, "start", lambda *a, **k: started.append(1))
    monkeypatch.setattr(multiprocessing, "parent_process", lambda: object())          # a worker started by a supervisor
    monkeypatch.delenv("FORGE_REMOTE_VERIFY", raising=False)
    assert remote_verify.multi_worker() is True

    events = []
    bg._run_remote_review("out", "app", emit=lambda kind, data: events.append((kind, data)))
    text = " ".join(d["text"] for k, d in events if k == "message")
    assert not started and "more than one worker" in text and "Nothing was started or changed" in text
    assert ("review", {"phase": "done", "skipped": True, "converged": False,
                       "recomposed": [], "remaining": [], "refused": [], "unrepaired": []}) in events


def test_one_worker_or_the_switch_lets_a_run_start(monkeypatch):
    import multiprocessing

    from services import remote_verify

    monkeypatch.setattr(multiprocessing, "parent_process", lambda: None)
    monkeypatch.delenv("FORGE_REMOTE_VERIFY", raising=False)
    assert remote_verify.multi_worker() is False
    monkeypatch.setattr(multiprocessing, "parent_process", lambda: object())
    monkeypatch.setenv("FORGE_REMOTE_VERIFY", "on")
    assert remote_verify.multi_worker() is False
