"""An independent review of the verify-and-fix branch (2026-11-30): the control that OPENS a dialog was hidden with it, a model that could not be
asked was remembered as "no answer" for ever, a run could be started on a server whose workers cannot follow it, the copy's database could be
asked for the server's own files, and the phone app's proxy listened on every network interface."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from services import remote_verify
from services.journey_verifier import control_resolver as cr
from services.journey_verifier.spec import Journey, Locator, Step

SHADCN = '''
export default function View() {
  return (
    <div>
      <Dialog>
        <DialogTrigger asChild><Button>Add task</Button></DialogTrigger>
        <DialogContent><Button>Save in the dialog</Button></DialogContent>
      </Dialog>
      <Popover><PopoverTrigger><Button>Filter</Button></PopoverTrigger><PopoverContent><Button>Apply filter</Button></PopoverContent></Popover>
      <Sheet visible={open}><Button>Inside a native sheet</Button></Sheet>
      <Button>Plain</Button>
    </div>
  );
}
'''


def test_the_button_that_opens_a_dialog_stays_and_what_is_inside_it_goes():
    names = sorted(c.label for c in cr.controls_in(cr.hide_overlays(SHADCN)))
    assert names == ["Add task", "Filter", "Plain"]                  # the openers stay; the dialog's, popover's and sheet's insides go


def test_a_model_that_could_not_be_asked_is_asked_again_next_time(tmp_path):
    doc = {"workflows": [{"id": "FLOW-3", "name": "Edit Task", "purpose": "x"}],
           "nativeCode": [{"page": "PAGE-3", "screen": '<Button onPress={a}>Open</Button><Sheet visible={o}><WorkflowForm workflow={workflows.editTask} submitLabel="Save"/></Sheet>'}]}
    path = tmp_path / "controls.json"
    step = lambda: Journey(slug="j", name="J", actor="A", steps=[Step(kind="click", name="edits it", workflow="FLOW-3", page="PAGE-3",  # noqa: E731
                                                                       locator=Locator(role="button", label="Edit task"), confirms=True)])

    def down(system, user):
        raise RuntimeError("the model's account has no credit left")

    cr.set_asker(down)
    try:
        first = cr.resolve_controls(doc, [step()], "native", cache_path=path)
        assert first["unresolved"] and not path.exists()              # nothing was remembered
        cr.set_asker(lambda s, u: json.dumps({"label": "Open"}))        # the account is topped up
        again = step()
        second = cr.resolve_controls(doc, [again], "native", cache_path=path)
    finally:
        cr.set_asker(None)
    assert second["model"] and again.steps[0].locator.label == "Open"


@pytest.mark.parametrize("sql", [
    "SELECT pg_read_file('/var/lib/postgresql/data/PG_VERSION')", "select pg_sleep(1000000)", "SELECT lo_import('/etc/passwd')",
    "SELECT * FROM dblink('host=elsewhere', 'select 1') AS t(x int)", "SELECT set_config('a.b', 'c', false)", "SELECT pg_ls_dir('.')"])
def test_the_copy_cannot_be_asked_for_the_servers_files_or_to_wait_for_ever(sql):
    with pytest.raises(remote_verify.RemoteRunError):
        remote_verify.check_query(sql)


def test_a_row_count_and_a_column_lookup_are_still_allowed():
    assert remote_verify.check_query('SELECT COUNT(*)::int AS n FROM "tasks" WHERE "board_id"::text = $1')
    assert remote_verify.check_query("SELECT column_name FROM information_schema.columns WHERE table_name = $1")
    assert remote_verify.check_query('SELECT "board_id"::text AS id, COUNT(*)::int AS n FROM "tasks" GROUP BY 1 ORDER BY 2 DESC LIMIT 1')


def test_the_phone_apps_proxy_listens_on_this_machine_only():
    src = (Path(__file__).resolve().parents[2] / "scripts" / "native_proxy.cjs").read_text(encoding="utf-8")
    assert '.listen(Number(listen), "127.0.0.1"' in src



def test_a_question_that_cannot_become_the_limited_account_is_refused_not_asked_as_the_administrator(monkeypatch):
    import types

    import psycopg2

    monkeypatch.setattr(remote_verify, "_role_ready", {"localhost:5432"})              # the role is there

    class Cur:
        description = [("n",)]
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def execute(self, sql, args=None):
            if sql.startswith("SET ROLE"):
                raise RuntimeError("permission denied to set role")
            raise AssertionError("the question must not run as the administrator")
        def fetchall(self): return []

    class Con:
        def set_session(self, **kw): pass
        def cursor(self, **kw): return Cur()
        def close(self): pass

    monkeypatch.setattr(psycopg2, "connect", lambda url, **kw: Con())
    run = remote_verify.RemoteRun(token="t", output_dir=None, app_root=None)  # type: ignore[arg-type]
    run.app = types.SimpleNamespace(clone=("c", "copy", "postgresql://u:p@localhost:5432/copy"))
    with pytest.raises(RuntimeError, match="permission denied"):
        remote_verify.query(run, "SELECT 1", [])
