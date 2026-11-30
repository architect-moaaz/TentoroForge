"""An independent review of the branch (2026-11-30) found, in the "Fix these" loop: a page-check finding could never be fixed (no writer
was named for it), the money cap read one name for the spend and the calls were recorded under another, a call whose rewrite did not
compile was paid for and never counted, a page shared by two journeys was rolled back past a fix one of them depends on, and two
"Fix these" runs for one app could run at once."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from services.blueprint import journey_fix as jf


def _svc(doc=None):
    return SimpleNamespace(lock=threading.RLock(), doc=doc or {}, output_dir="out")


def test_a_page_check_finding_is_written_by_the_websites_writer(monkeypatch):
    # `fix_one` used to look the writer up by the failure's own target ("page") and find none: KeyError, said as "could not be reached".
    monkeypatch.setattr(jf, "page_for", lambda doc, root, failure: (None, None))
    clients = {"web": object(), "phone": object()}
    page = {"target": "page", "slug": "/boards", "name": "/boards", "step": "", "failure": "x", "route": "/boards"}
    assert jf.fix_one(_svc(), Path("."), page, clients) is None            # no KeyError: it got as far as looking for the page


def test_the_spend_is_read_under_every_name_it_may_be_recorded_under(monkeypatch):
    from services import build_usage

    rows = [{"ts": 10, "project": "folder-id", "cost": 0.04}, {"ts": 10, "project": "blueprint-id", "cost": 0.05},
            {"ts": 10, "project": "someone-else", "cost": 9.0}, {"ts": 1, "project": "folder-id", "cost": 7.0}]
    monkeypatch.setattr(build_usage, "read_ledger", lambda: rows)
    monkeypatch.setattr(build_usage, "_entry_cost", lambda row: row["cost"])
    assert jf.spent_since("folder-id", 5) == pytest.approx(0.04)
    assert jf.spent_since({"folder-id", "blueprint-id"}, 5) == pytest.approx(0.09)
    assert jf.spent_since({"", "folder-id"}, 5) == pytest.approx(0.04)      # an empty name matches nothing


def test_a_call_whose_rewrite_did_not_compile_still_counts_toward_the_cap(monkeypatch):
    from services.blueprint import ui_engineer

    doc = {"pageCode": [{"page": "PAGE-1", "status": "ACTIVE", "load": "", "view": "<button>Go</button>"}]}
    monkeypatch.setattr(jf, "page_for", lambda d, r, f: ({"id": "PAGE-1", "route": "/x"}, {"kind": "click"}))

    def never_compiles(*a, **k):
        raise ui_engineer.CompileError("view.tsx: type error")

    monkeypatch.setattr(ui_engineer, "compose_page", never_compiles)
    unrecorded: list[float] = []
    token = jf._UNRECORDED.set(unrecorded)
    try:
        failure = {"target": "web", "slug": "s", "name": "S", "step": "Go", "failure": "x"}
        assert jf.fix_one(_svc(doc), Path("."), failure, object()) is None
    finally:
        jf._UNRECORDED.reset(token)
    assert unrecorded == [jf.FIRST_CALL_ESTIMATE_USD]


def test_a_page_two_journeys_share_is_not_rolled_back_past_the_fix_one_of_them_passes_on(monkeypatch):
    fixes = {"a": "PAGE-3", "b": "PAGE-3"}
    monkeypatch.setattr(jf, "fix_one", lambda svc, root, f, client, usage=None: fixes[f["slug"]])
    undone = []
    monkeypatch.setattr(jf, "restore", lambda svc, root, snap, f, pid: undone.append((f["slug"], pid)))
    a = {"target": "web", "slug": "a", "name": "A", "step": "s", "failure": "x"}
    b = {"target": "web", "slug": "b", "name": "B", "step": "s", "failure": "x"}

    out = jf.fix_failures(_svc(), Path("."), [a, b], object(), rerun=lambda todo: [f for f in todo if f["slug"] == "b"], tries=1)

    assert [f["slug"] for f in out["fixed"]] == ["a"] and [f["slug"] for f in out["left"]] == ["b"]
    assert undone == []                                              # PAGE-3 stays as journey A needs it
    assert "left it as it is" in out["left"][0]["why"]


def test_a_page_only_the_failing_journeys_touched_is_still_put_back(monkeypatch):
    monkeypatch.setattr(jf, "fix_one", lambda svc, root, f, client, usage=None: "PAGE-9")
    undone = []
    monkeypatch.setattr(jf, "restore", lambda svc, root, snap, f, pid: undone.append((f["slug"], pid)))
    only = {"target": "web", "slug": "only", "name": "Only", "step": "s", "failure": "x"}
    out = jf.fix_failures(_svc(), Path("."), [only], object(), rerun=lambda todo: list(todo), tries=1)
    assert undone == [("only", "PAGE-9")] and [f["slug"] for f in out["left"]] == ["only"]


def test_two_fixes_for_one_app_do_not_run_at_once_and_the_lock_is_let_go(tmp_path):
    with jf.single_flight(tmp_path):
        with pytest.raises(jf.AlreadyRunning):
            with jf.single_flight(tmp_path):
                pass
    with jf.single_flight(tmp_path):                                  # let go after the first: a new run may start
        pass
    assert not (tmp_path / ".forge" / "verify" / "fix.lock").exists()


def test_a_lock_left_by_a_run_that_died_is_taken_over(tmp_path):
    lock = tmp_path / ".forge" / "verify" / "fix.lock"
    lock.parent.mkdir(parents=True)
    lock.write_text("123")
    old = time.time() - 3 * 3600
    os.utime(lock, (old, old))
    with jf.single_flight(tmp_path, stale_s=60):
        assert lock.exists()


def test_the_chat_says_so_when_a_fix_is_already_running(monkeypatch, tmp_path):
    from routers import blueprint_generate as bg

    monkeypatch.setattr(jf, "load", lambda d: [{"target": "web", "slug": "s", "name": "S", "step": "", "failure": "x"}])
    said = []
    with jf.single_flight(tmp_path):
        bg._run_fix_review(str(tmp_path), str(tmp_path), emit=lambda kind, data: said.append((kind, data)))
    assert any("already fixing" in str(d.get("text", "")) for k, d in said)
    assert not any(k == "review" for k, d in said)                    # nothing was started
