"""Smith changes how the emails look, through the module the designer saves with."""
from __future__ import annotations

import json
from types import SimpleNamespace

from services.smith import email_design_change as E


def _svc(tmp_path):
    from services.blueprint.service import BlueprintService
    svc = BlueprintService.create(output_dir=str(tmp_path), app_id="t1", name="Shop", domain="retail")
    svc.doc["workflows"] = [{"id": "FLOW-001", "name": "Orders", "trigger": {"kind": "manual"}, "steps": [
        {"key": "mail", "name": "Tell the customer", "type": "action",
         "config": {"actionType": "send_email", "to": "{{record.email}}", "subject": "Shipped", "body": "On its way"}}]}]
    svc.validate()
    svc.save()
    return svc


class _Client:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.asked: list[dict] = []

    def __call__(self, *, system, user, schema):
        self.asked.append({"system": system, "user": user, "schema": schema})
        return SimpleNamespace(text=json.dumps(self.answers.pop(0)))


def test_the_owner_says_it_and_the_design_and_a_step_change(tmp_path):
    svc = _svc(tmp_path)
    (tmp_path / "app").mkdir()
    answer = {"themeAll": True, "theme": {"brandColor": "#0f766e", "header": "band"},
              "templates": [{"key": "custom_shipping", "name": "Shipping", "blocks": [
                  {"id": "h", "type": "heading", "text": "Good news"}, {"id": "c", "type": "content"},
                  {"id": "b", "type": "button", "text": "Track it", "href": "{{link}}"}]}],
              "steps": [{"workflowId": "FLOW-001", "step": "mail", "template": "custom_shipping"}],
              "note": "Teal emails, and the shipping email has a Track it button."}
    client = _Client(answer)
    out = E.design_email(svc, str(tmp_path), change="teal emails, and a track button on the shipping email",
                         app_root=tmp_path / "app", client=client)
    assert out["applied"], out
    assert "Teal emails" in out["diff_summary"] and "App settings → Emails" in out["diff_summary"]
    assert svc.doc["emails"]["theme"]["brandColor"] == "#0f766e"
    assert svc.doc["workflows"][0]["steps"][0]["config"]["template"] == "custom_shipping"
    assert (tmp_path / "app" / "src" / "contracts" / "email-design.ts").is_file()
    # the model saw where the words come from, and the kinds it may design
    assert "FLOW-001" in client.asked[0]["user"] and "sign_in_code" in client.asked[0]["user"]


def test_a_design_naming_a_step_that_is_not_there_is_asked_again_then_refused(tmp_path):
    svc = _svc(tmp_path)
    v = svc.doc["version"]
    wrong = {"theme": {}, "templates": [{"key": "custom_x", "blocks": []}],
             "steps": [{"workflowId": "FLOW-404", "step": "nope", "template": "custom_x"}], "note": ""}
    out = E.design_email(svc, str(tmp_path), change="use x for the missing step", client=_Client(wrong, wrong))
    assert not out["applied"] and "nothing has changed" in out["reason"]
    from services.blueprint.service import BlueprintService
    assert BlueprintService.load(output_dir=str(tmp_path)).doc["version"] == v
    assert "emails" not in BlueprintService.load(output_dir=str(tmp_path)).doc


def test_a_step_may_only_use_a_design_that_exists(tmp_path):
    svc = _svc(tmp_path)
    bad = {"theme": {}, "templates": [], "steps": [{"workflowId": "FLOW-001", "step": "mail", "template": "custom_ghost"}], "note": ""}
    good = {"theme": {"footer": "Thanks"}, "templates": [], "steps": [], "note": "Footer changed."}
    client = _Client(bad, good)
    out = E.design_email(svc, str(tmp_path), change="friendlier footer", client=client)
    assert out["applied"]
    assert "custom_ghost" in client.asked[1]["user"]           # told why the first answer was refused
    assert "template" not in svc.doc["workflows"][0]["steps"][0]["config"]


def test_the_verb_is_registered_everywhere_smith_looks():
    from services.smith import capabilities, verbs
    from services.smith4.verbs import PERFORM
    assert verbs.REQUIRED_BY_VERB["design_email"] == {"change"}
    assert "design_email" in verbs.VERB_HELP and verbs.VERB_EXAMPLES["design_email"]
    assert "design_email" in PERFORM
    assert any("design_email" in group[2] for group in capabilities.GROUPS)
