"""After Verify & fix reports broken journeys, a "Fix these" button offers to repair them. Nothing is changed or spent
until it is pressed. Then one failure at a time goes to the model, only the failed journeys run again, a fix counts only when
its journey passes, and after three tries what still fails is put back as it was."""
from __future__ import annotations

import json
import threading

import pytest
from pathlib import Path

from routers import blueprint_generate as router
from services.blueprint import journey_fix as jf
from services.journey_verifier import harness


def _result(web=(), phone=()):
    row = lambda slug, step="Click it", status="failed": {  # noqa: E731
        "slug": slug, "name": slug.title(), "viewport": "desktop", "status": status,
        "failing_step": step, "failure": "Timeoutlocator.click: Timeout 15000ms exceeded."}
    return {"journeys": {"ran": True, "results": [row(s) for s in web]},
            "native": {"ran": True, "results": [row(s) for s in phone]}}


def test_each_broken_journey_is_one_failure_and_the_two_sizes_are_one():
    r = _result(web=["a", "a", "b"], phone=["a"])
    got = [(f["target"], f["slug"]) for f in jf.failures_of(r)]
    assert got == [("web", "a"), ("web", "b"), ("phone", "a")]


def test_a_journey_that_passed_is_not_a_failure():
    r = {"journeys": {"ran": True, "results": [
        {"slug": "ok", "name": "Ok", "viewport": "desktop", "status": "passed", "failing_step": None, "failure": None}]}}
    assert jf.failures_of(r) == []


def test_the_error_is_said_in_plain_words():
    assert "Timeoutlocator" not in jf.plain("Timeoutlocator.click: Timeout 15000ms exceeded.")
    assert jf.plain("") == "it did not work"


def test_failures_wait_on_disk_for_the_answer(tmp_path):
    jf.save(tmp_path, [{"slug": "a"}])
    assert jf.load(tmp_path) == [{"slug": "a"}]
    assert jf.load(tmp_path / "nowhere") == []


def test_the_page_is_found_from_the_step_route(tmp_path):
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "journeys.json").write_text(json.dumps({"journeys": [{"slug": "j", "steps": [
        {"kind": "visit", "route": "/boards/new", "name": "opens"},
        {"kind": "click", "name": "presses", "locator": {"role": "button", "label": "Create"}}]}]}))
    doc = {"pages": [{"id": "P1", "route": "/boards/[id]"}, {"id": "P2", "route": "/boards/new"}]}
    page, step = jf.page_for(doc, tmp_path, {"target": "web", "slug": "j", "step": "presses"})
    assert page["id"] == "P2" and step["kind"] == "click"
    doc2 = {"pages": [{"id": "P1", "route": "/boards/[id]"}]}
    (tmp_path / "journeys" / "journeys.json").write_text(json.dumps({"journeys": [{"slug": "j", "steps": [
        {"kind": "visit", "route": "/boards/abc", "name": "presses"}]}]}))
    assert jf.page_for(doc2, tmp_path, {"target": "web", "slug": "j", "step": "presses"})[0]["id"] == "P1"


def test_the_ask_to_the_model_names_the_step_and_what_was_seen():
    b = jf.brief_for({"name": "J", "step": "presses", "failure": "Timeoutlocator.click: x"},
                     {"kind": "click", "name": "presses", "timeout_ms": 1, "locator": {"label": "Update profile"}})
    assert "presses" in b and "Update profile" in b and "Keep everything else" in b


class _Svc:
    output_dir = "."
    doc: dict = {"pageCode": [], "nativeCode": []}
    lock = threading.Lock()


def _f(slug, target="web"):
    return {"target": target, "slug": slug, "name": slug, "step": "s", "failure": "boom"}


def test_a_fix_counts_only_when_the_journey_passes(monkeypatch, tmp_path):
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: "PAGE-1")
    monkeypatch.setattr(jf, "restore", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing to undo")))
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a")], {}, rerun=lambda todo: [])
    assert [f["slug"] for f in out["fixed"]] == ["a"] and out["left"] == [] and out["tries"] == 1


def test_only_the_failed_journeys_are_run_again(monkeypatch, tmp_path):
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: "PAGE-1")
    monkeypatch.setattr(jf, "restore", lambda *a, **k: None)
    seen = []

    def rerun(todo):
        seen.append([f["slug"] for f in todo])
        return [f for f in todo if f["slug"] == "b"]
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b")], {}, rerun=rerun, tries=3)
    assert seen == [["a", "b"], ["b"], ["b"]]
    assert [f["slug"] for f in out["fixed"]] == ["a"] and [f["slug"] for f in out["left"]] == ["b"]


def test_it_stops_after_three_tries_and_puts_the_page_back(monkeypatch, tmp_path):
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: "PAGE-9")
    undone = []
    monkeypatch.setattr(jf, "restore", lambda svc, root, snap, f, pid: undone.append(pid))
    fixes = []
    monkeypatch.setattr(jf, "fix_one", lambda svc, root, f, c, u=None: fixes.append(f["slug"]) or "PAGE-9")
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a")], {}, rerun=lambda todo: list(todo), tries=3)
    assert len(fixes) == 3 and out["tries"] == 3 and undone == ["PAGE-9"]
    assert out["left"][0]["why"].startswith("it still stops")


def test_one_failure_at_a_time_and_a_failure_that_cannot_be_placed_is_not_rerun(monkeypatch, tmp_path):
    order = []
    monkeypatch.setattr(jf, "fix_one", lambda svc, root, f, c, u=None: order.append(f["slug"]))   # None: no page found
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b")], {},
                          rerun=lambda todo: (_ for _ in ()).throw(AssertionError("nothing changed, nothing to run")))
    assert order == ["a", "b"] * 3                      # each try goes through them in turn, one at a time
    assert [f["slug"] for f in out["left"]] == ["a", "b"] and "could not work out" in out["left"][0]["why"]


def test_a_model_that_cannot_be_reached_does_not_stop_the_rest(monkeypatch, tmp_path):
    def fix(svc, root, f, c, u=None):
        if f["slug"] == "a":
            raise ConnectionError("down")
        return "PAGE-2"
    monkeypatch.setattr(jf, "fix_one", fix)
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b")], {}, rerun=lambda todo: [f for f in todo if f["slug"] == "a"])
    assert [f["slug"] for f in out["fixed"]] == ["b"] and "could not be reached" in out["left"][0]["why"]


def test_the_report_says_what_was_fixed_and_what_was_not():
    said = jf.said({"fixed": [{"name": "A"}], "left": [{"name": "B", "why": "it still stops", "screen": "restored"}], "tries": 3})
    assert "A" in said and "Not fixed" in said and "put that screen back" in said and "3 times" in said


def test_a_run_can_be_limited_to_some_journeys(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        raise RuntimeError("stop")
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "driver.spec.ts").write_text("x")
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    try:
        harness.run_journey_suite(tmp_path, base_url="http://x", only=["a-b", "c"])
    except RuntimeError:
        pass
    cmd = seen["cmd"]
    assert cmd[cmd.index("--grep") + 1] == r"(?<![\w-])a\-b\s\u00b7|(?<![\w-])c\s\u00b7"


def test_the_fix_is_offered_not_started():
    assert router._is_fix_consent("Fix these") and router._is_fix_consent("fix these.")
    assert not router._is_fix_consent("fix the colour of the header")
    assert "Fix these" in router._FIX_OPTIONS and "Not now" in router._FIX_OPTIONS


def test_the_page_is_looked_for_in_the_apps_own_folder(monkeypatch, tmp_path):
    """The journeys are written into the app's folder, not the project's: looking in the project's found none and the first real
    fix said it could not tell which page (2026-11-25)."""
    seen = {}

    def fake_page_for(doc, root, failure):
        seen["root"] = root
        return None, None
    monkeypatch.setattr(jf, "page_for", fake_page_for)

    class Svc(_Svc):
        output_dir = "/the/project"
    jf.fix_one(Svc(), tmp_path, _f("a"), {"web": object()})
    assert seen["root"] == tmp_path


def test_a_try_that_changed_nothing_does_not_run_the_journeys_again(monkeypatch, tmp_path):
    """Each run of the journeys is minutes; the same page gives the same answer."""
    answers = iter(["PAGE-1", None, None])
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: next(answers))
    monkeypatch.setattr(jf, "restore", lambda *a, **k: None)
    runs = []
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a")], {}, rerun=lambda todo: runs.append(1) or list(todo), tries=3)
    assert len(runs) == 1 and out["tries"] == 3 and [f["slug"] for f in out["left"]] == ["a"]


def test_the_ask_lets_the_model_rename_a_button_and_the_page_rules_then_accept_it():
    """The first real fix was refused three rounds in a row: the test pressed "Update profile", the page said "Save profile",
    and the rules took a renamed button for a removed one because the ask never said rename."""
    from services.blueprint.ui_engineer import _dropped_controls
    before = '<Form submitLabel="Save profile" /><Form submitLabel="Save email" />'
    after = '<Form submitLabel="Update profile" /><Form submitLabel="Save email" />'
    step = {"kind": "click", "locator": {"role": "button", "label": "Update profile"}}
    plain_ask = jf.brief_for({"name": "J", "step": "s", "failure": "boom"}, step)
    assert _dropped_controls(before, after, plain_ask) == ["Save profile"]          # what happened
    ask = jf.brief_for({"name": "J", "step": "s", "failure": "boom"}, step, ["Save profile", "Save email"])
    assert "RENAME" in ask and "Save profile" in ask
    assert _dropped_controls(before, after, ask) == []                               # now allowed


def test_a_step_after_arriving_on_a_record_page_is_placed_on_that_page_not_the_one_before(tmp_path):
    """The journey says it reached `/boards/` (a board, without which one). Falling back to the last route it named
    (`/boards/new`) would have the model rewrite the Create Board screen to fix a button on the Board Workspace."""
    (tmp_path / "journeys").mkdir()
    steps = [{"kind": "visit", "route": "/boards/new", "name": "creates"},
             {"kind": "wait_for_route", "route": "/boards/", "name": "Reached /boards/..."},
             {"kind": "click", "name": "adds a task", "locator": {"label": "Add task"}}]
    (tmp_path / "journeys" / "journeys.native.json").write_text(json.dumps({"journeys": [{"slug": "j", "steps": steps}]}))
    doc = {"pages": [{"id": "NEW", "route": "/boards/new"}, {"id": "WORK", "route": "/boards/[id]"}]}
    page, _ = jf.page_for(doc, tmp_path, {"target": "phone", "slug": "j", "step": "adds a task"})
    assert page["id"] == "WORK"
    # two pages with a record under it: not guessed
    doc["pages"].append({"id": "OTHER", "route": "/boards/[id]/settings"})
    assert jf.page_for(doc, tmp_path, {"target": "phone", "slug": "j", "step": "adds a task"})[0] is None


def test_the_phone_screens_buttons_are_listed_for_the_model():
    screen = '<Button variant="accent" onPress={go}>Create board</Button>\n<WorkflowForm submitLabel="Save changes" />'
    assert jf.native_labels(screen) == ["Save changes", "Create board"]
    assert jf.native_labels("<Text>hi</Text>") == []


def test_a_model_account_with_no_credit_stops_the_fix_at_once_and_says_why(monkeypatch, tmp_path):
    """Three refused calls per journey, then 'could not be reached (BadRequestError)': the person was never told the account
    was out of credit (2026-11-26)."""
    calls = []

    def fix(svc, root, f, c, u=None):
        calls.append(f["slug"])
        raise RuntimeError("Error code: 400 - Your credit balance is too low to access the Anthropic API.")
    monkeypatch.setattr(jf, "fix_one", fix)
    monkeypatch.setattr(jf, "restore", lambda *a, **k: (_ for _ in ()).throw(AssertionError("nothing was changed")))
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b")], {},
                          rerun=lambda todo: (_ for _ in ()).throw(AssertionError("no model, nothing to run")))
    assert calls == ["a"]                                   # not b, not a second try
    said = jf.said(out)
    assert "no credit left" in said and "nothing was spent" in said and "Fix these" in said
    assert out["fixed"] == [] and len(out["left"]) == 2


def test_both_providers_wordings_for_no_credit_are_recognised():
    anthropic = RuntimeError("Error code: 400 - Your credit balance is too low to access the Anthropic API.")
    kimi = RuntimeError("Error code: 429 - Your account is suspended due to insufficient balance, please recharge "
                        "(exceeded_current_quota_error)")
    assert jf._no_credit(anthropic) and jf._no_credit(kimi)
    assert not jf._no_credit(RuntimeError("Connection reset by peer"))


def test_the_fix_stops_before_a_call_that_would_pass_the_budget(monkeypatch, tmp_path):
    spent = {"now": 0.0}
    calls = []

    def fix(svc, root, f, c, u=None):
        calls.append(f["slug"])
        spent["now"] += 0.40                                    # each rewrite costs forty cents
        return "PAGE-1"
    monkeypatch.setattr(jf, "fix_one", fix)
    monkeypatch.setattr(jf, "restore", lambda *a, **k: None)
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b"), _f("c")], {}, rerun=lambda todo: list(todo),
                          budget_usd=1.00, spent=lambda: spent["now"])
    assert calls == ["a", "b"]                                   # 0.80 spent; a third at 0.40 would pass $1.00
    assert "stopped at the budget" in out["over_budget"] and out["spent"] == 0.80
    assert "stopped at the budget" in jf.said(out) and "cost about $0.80" in jf.said(out)
    assert any("budget was reached" in f["why"] for f in out["left"])


def test_what_was_changed_before_the_stop_is_still_checked_and_only_that(monkeypatch, tmp_path):
    spent = {"now": 0.0}
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: spent.__setitem__("now", spent["now"] + 0.60) or "PAGE-1")
    monkeypatch.setattr(jf, "restore", lambda *a, **k: None)
    ran = []
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a"), _f("b")], {}, rerun=lambda todo: ran.append([f["slug"] for f in todo]) or [],
                          budget_usd=1.00, spent=lambda: spent["now"])
    assert ran == [["a"]]                                        # b was never rewritten: not run again
    assert [f["slug"] for f in out["fixed"]] == ["a"] and [f["slug"] for f in out["left"]] == ["b"]


def test_no_budget_set_means_no_ceiling(monkeypatch, tmp_path):
    monkeypatch.setattr(jf, "fix_one", lambda *a, **k: "PAGE-1")
    out = jf.fix_failures(_Svc(), tmp_path, [_f("a")], {}, rerun=lambda todo: [], budget_usd=0.0, spent=lambda: 999.0)
    assert out["over_budget"] == "" and [f["slug"] for f in out["fixed"]] == ["a"]


def test_the_ledger_spend_is_counted_for_this_application_since_the_start(monkeypatch):
    from services import build_usage
    rows = [{"ts": "100", "project": "app1", "est_cost_usd": "0.50"},
            {"ts": "200", "project": "app1", "est_cost_usd": "0.25"},
            {"ts": "200", "project": "other", "est_cost_usd": "9.00"},
            {"ts": "50", "project": "app1", "est_cost_usd": "7.00"}]
    monkeypatch.setattr(build_usage, "read_ledger", lambda: rows)
    assert jf.spent_since("app1", 90) == 0.75


def test_the_default_ceiling_is_a_dollar():
    import config
    assert config.FORGE_FIX_BUDGET_USD == 1.0


# ── copies of an app's data left by a killed review ─────────────────────────────────────────────────

def _note(dirpath, copy, pid, age=0.0, container=""):
    import time as _t
    dirpath.mkdir(parents=True, exist_ok=True)
    (dirpath / f"{copy}.json").write_text(json.dumps({"copy": copy, "container": container, "pid": pid,
                                                      "ts": _t.time() - age}))


def test_a_copy_whose_review_died_is_dropped_and_one_still_running_is_not(monkeypatch, tmp_path):
    from services.blueprint import page_review as pr
    monkeypatch.setattr(pr, "_copies_dir", lambda: tmp_path)
    dropped = []
    monkeypatch.setattr(pr, "_drop_database", lambda container, copy: dropped.append(copy))
    monkeypatch.setattr(pr, "_pid_running", lambda pid: pid == 111)
    _note(tmp_path, "app_x_review_dead01", pid=222)               # its process is gone
    _note(tmp_path, "app_x_review_live01", pid=111)               # its process is alive and young
    _note(tmp_path, "app_x_review_old001", pid=111, age=5 * 3600) # alive but older than any review runs
    got = pr.reap_copies()
    assert sorted(got) == ["app_x_review_dead01", "app_x_review_old001"] == sorted(dropped)
    assert [f.name for f in tmp_path.glob("*.json")] == ["app_x_review_live01.json"]


def test_a_copy_that_could_not_be_dropped_keeps_its_note_for_the_next_sweep(monkeypatch, tmp_path):
    from services.blueprint import page_review as pr
    monkeypatch.setattr(pr, "_copies_dir", lambda: tmp_path)
    monkeypatch.setattr(pr, "_pid_running", lambda pid: False)
    monkeypatch.setattr(pr, "_drop_database", lambda c, n: (_ for _ in ()).throw(OSError("db down")))
    _note(tmp_path, "app_x_review_a00001", pid=5)
    assert pr.reap_copies() == [] and (tmp_path / "app_x_review_a00001.json").exists()


def test_nothing_to_sweep_is_not_an_error(monkeypatch, tmp_path):
    from services.blueprint import page_review as pr
    monkeypatch.setattr(pr, "_copies_dir", lambda: tmp_path / "none")
    assert pr.reap_copies() == []


def test_a_copy_is_noted_when_made_and_forgotten_when_dropped(monkeypatch, tmp_path):
    from services.blueprint import page_review as pr
    monkeypatch.setattr(pr, "_copies_dir", lambda: tmp_path)
    pr._note_copy(("", "app_x_review_b00002", "url"))
    assert (tmp_path / "app_x_review_b00002.json").exists()
    pr._forget_copy("app_x_review_b00002")
    assert not list(tmp_path.glob("*.json"))


def test_the_sweep_does_not_ask_the_os_to_signal_a_process_on_windows():
    """`os.kill(pid, 0)` ends the process on Windows; the check must not use it there."""
    import inspect
    from services.blueprint import page_review as pr
    src = inspect.getsource(pr._pid_running)
    assert 'os.name == "nt"' in src and "tasklist" in src


# ── page-check problems are fixed too ───────────────────────────────────────────────────────────────

def test_a_page_the_check_found_broken_is_a_failure_of_its_own():
    r = _result()
    r["pages"] = {"ran": True, "findings": {"/boards": ["the page errors as it loads: TypeError: x is undefined",
                                                         'the button "Save" does nothing when pressed']}}
    got = [f for f in jf.failures_of(r) if f["target"] == "page"]
    assert [f["slug"] for f in got] == ["/boards"] and "TypeError" in got[0]["failure"] and "Save" in got[0]["failure"]


def test_a_dropped_connection_is_not_the_pages_fault():
    from services.blueprint.verify_run import is_environmental
    assert is_environmental("with no data the page errors: navigation: page.goto: net::ERR_CONNECTION_RESET at http://x/boards")
    assert not is_environmental("the page errors as it loads: TypeError: x is undefined")
    r = _result()
    r["pages"] = {"ran": True, "findings": {"/boards": ["navigation: page.goto: net::ERR_CONNECTION_RESET at http://x"]}}
    assert [f for f in jf.failures_of(r) if f["target"] == "page"] == []


def test_a_page_failure_is_placed_by_its_route_and_asked_about_in_plain_findings():
    doc = {"pages": [{"id": "P1", "route": "/boards"}, {"id": "P2", "route": "/account"}]}
    f = {"target": "page", "slug": "/account", "route": "/account", "name": "/account", "step": "x",
         "failure": "the page errors as it loads: boom\nthe button \"Save\" does nothing when pressed"}
    page, _ = jf.page_for(doc, ".", f)
    assert page["id"] == "P2"
    ask = jf.brief_for(f, None, ["Save profile"])
    assert "found broken" in ask and "- the page errors as it loads: boom" in ask and "Do not remove any button" in ask
    assert jf._section("page") == "pageCode"


def test_a_page_the_server_dropped_is_opened_again_before_it_is_held_against_the_page(monkeypatch, tmp_path):
    from services.blueprint import page_review, verify_run
    calls = []

    class Svc:
        output_dir = str(tmp_path)
        doc = {"pages": [{"id": "P1", "route": "/boards", "pattern": "dashboard"}]}
        lock = threading.Lock()

    def shoot(app, doc, ids, out_dir, **kw):
        calls.append(list(ids))
        if len(calls) == 1:
            return [{"id": "P1", "errors": ["navigation: page.goto: net::ERR_CONNECTION_RESET at http://x"]}]
        return [{"id": "P1", "errors": []}]
    monkeypatch.setattr(page_review, "shoot", shoot)
    monkeypatch.setattr(verify_run, "_pages_to_check", lambda doc, routes: doc["pages"])
    out = verify_run._check_pages(Svc(), object(), None)
    assert calls == [["P1"], ["P1"]] and out["findings"] == {}


# ── waiting in line, and measuring what a run costs ─────────────────────────────────────────────────

def test_someone_waiting_for_a_place_is_told_and_told_again_each_minute(monkeypatch, tmp_path):
    from services import dev_servers
    told = []
    clock = {"t": 0.0}
    monkeypatch.setattr(dev_servers, "DIR", tmp_path)
    monkeypatch.setattr(dev_servers.time, "monotonic", lambda: clock["t"])

    def sleep(s):
        clock["t"] += 30                                       # thirty seconds pass per look
    monkeypatch.setattr(dev_servers.time, "sleep", sleep)
    monkeypatch.setattr(dev_servers, "_try_lock", lambda fh: False)       # every place is taken
    slot = dev_servers.TrialSlot(wait_s=130, slots=2, on_wait=lambda places, waited: told.append((places, round(waited))))
    with pytest.raises(dev_servers.SlotUnavailable):
        slot.acquire()
    assert told == [(2, 0), (2, 60), (2, 120)]                  # at once, then each minute


def test_a_free_place_is_taken_without_saying_anything(monkeypatch, tmp_path):
    from services import dev_servers
    told = []
    monkeypatch.setattr(dev_servers, "DIR", tmp_path)
    slot = dev_servers.TrialSlot(wait_s=5, slots=1, on_wait=lambda *a: told.append(a))
    try:
        assert slot.acquire() == 0 and told == []
    finally:
        slot.release()


def test_the_chat_says_it_is_waiting_in_plain_words():
    from services.blueprint import verify_run
    sent = []
    verify_run.waiting_notice(lambda k, d: sent.append((k, d)))(2, 0)
    verify_run.waiting_notice(lambda k, d: sent.append((k, d)))(2, 130)
    assert "all 2 places are in use" in sent[0][1]["text"] and "waiting 2 min so far" in sent[1][1]["text"]
    assert verify_run.waiting_notice(None) is None             # nobody listening: nothing to say


def test_each_run_leaves_a_line_of_what_it_took(monkeypatch, tmp_path):
    from services import dev_servers
    from services.blueprint import page_review as pr
    monkeypatch.setattr(dev_servers, "DIR", tmp_path)
    app = pr.RunningApp(tmp_path / "app1234" / "app")
    app.peak_mb = 3100
    app._record_run()
    line = json.loads((tmp_path / "runs.jsonl").read_text().splitlines()[0])
    assert line["app"] == "app1234" and line["peak_mb"] == 3100 and line["places"] == dev_servers.MAX_TRIALS


def test_memory_is_measured_for_the_record_and_never_restarts_anything_on_what_it_reads():
    import inspect
    from services.blueprint import page_review as pr
    watch = inspect.getsource(pr.RunningApp._watch)
    assert "self._rss_now()" in watch and "self.rss_mb()" in watch    # two readings: record, and the old limit
    assert watch.index("self._rss_now()") < watch.index("ceiling")    # recorded before any limit is looked at


# ── what the first real run after the fixes found ───────────────────────────────────────────────────

def test_the_time_a_run_may_take_grows_with_its_journeys(tmp_path):
    """A fixed ten minutes killed a run of four longer journeys at two sizes and lost every result."""
    (tmp_path / "journeys.json").write_text(json.dumps({"journeys": [{"slug": str(i)} for i in range(4)]}))
    web = harness.suite_timeout_s(tmp_path, "web")
    assert web == harness.BASE_S + 4 * 2 * harness.PER_JOURNEY_S and web > 600
    (tmp_path / "journeys.native.json").write_text(json.dumps({"journeys": [{"slug": "a"}]}))
    assert harness.suite_timeout_s(tmp_path, "native") == max(600, harness.BASE_S + harness.PER_JOURNEY_S)
    assert harness.suite_timeout_s(tmp_path / "nowhere", "web") == 600       # unreadable: what it always was
    (tmp_path / "journeys.json").write_text(json.dumps({"journeys": [{}] * 500}))
    assert harness.suite_timeout_s(tmp_path, "web") == harness.MAX_SUITE_S   # and there is a ceiling


def test_the_suite_is_run_with_that_limit(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen["timeout"] = kw["timeout"]
        raise RuntimeError("stop")
    (tmp_path / "journeys").mkdir()
    (tmp_path / "journeys" / "driver.spec.ts").write_text("x")
    (tmp_path / "journeys" / "journeys.json").write_text(json.dumps({"journeys": [{}] * 6}))
    monkeypatch.setattr(harness, "_wait_for_boot", lambda *a, **k: True)
    monkeypatch.setattr(harness.check_browsers, "run", fake_run)
    with pytest.raises(RuntimeError):
        harness.run_journey_suite(tmp_path, base_url="http://x")
    assert seen["timeout"] == harness.BASE_S + 6 * 2 * harness.PER_JOURNEY_S


def test_the_page_checks_sign_in_as_the_address_a_journey_changed_the_account_to(tmp_path):
    from services.blueprint import page_review as pr
    (tmp_path / "journeys").mkdir()
    assert pr.admin_emails(tmp_path) == [pr.ADMIN_EMAIL]                       # nothing changed
    (tmp_path / "journeys" / ".test-credentials.json").write_text(json.dumps({pr.ADMIN_EMAIL: "journey@example.com"}))
    assert pr.admin_emails(tmp_path) == ["journey@example.com", pr.ADMIN_EMAIL]  # the new one first, the original after


def test_the_page_check_script_tries_each_address_and_uses_the_one_that_worked():
    script = (Path(__file__).resolve().parents[2] / "scripts" / "page_shots.mjs").read_text(encoding="utf-8")
    assert "cfg.emails" in script and "for (const email of signInEmails)" in script
    assert "signedInAs = email" in script and "fill(signedInAs," in script


# ── a server that stopped answering is not a screen to rewrite (taskMate phone app, 2026-11-27) ─────────────────────────

def test_a_journey_stopped_by_the_server_dying_is_not_offered_for_fixing():
    dead = {"slug": "p", "name": "P", "viewport": "mobile", "status": "failed", "failing_step": "Sign in",
            "failure": "Error: page.goto: net::ERR_CONNECTION_REFUSED at http://localhost:58977/login"}
    real = {"slug": "q", "name": "Q", "viewport": "mobile", "status": "failed", "failing_step": "Click it",
            "failure": "TimeoutError: locator.click: Timeout 15000ms exceeded."}
    got = jf.failures_of({"native": {"ran": True, "results": [dead, real]}})
    assert [(f["target"], f["slug"]) for f in got] == [("phone", "q")]


def test_the_phone_apps_proxy_keeps_serving_when_a_connection_drops_mid_answer():
    src = (Path(__file__).resolve().parents[2] / "scripts" / "native_proxy.cjs").read_text(encoding="utf-8")
    assert "uncaughtException" in src                     # an error is noted, the process does not exit
    assert "headersSent" in src                           # no second status code after the answer has begun


def test_the_buttons_listed_for_the_model_include_one_named_only_by_its_aria_label_and_no_class_names():
    view = ('<button type="button" aria-label="Move to\u2026" title="Move to\u2026" className="x">'
            '<ArrowRightLeft className="h-3.5 w-3.5" /><span className="text-micro">Move to\u2026</span></button>'
            '<button type="button" aria-label="Edit task"><Pencil className="mr-1 h-4 w-4" /></button>'
            '<Button>Save changes</Button>')
    got = jf.web_labels(view)
    assert "Edit task" in got and "Save changes" in got and any(s.startswith("Move to") for s in got)
    assert not any("h-4" in s or "mr-1" in s for s in got)
