"""A card kept to charge later (`save_payment_method`, `charge_payment_method`,
`remove_payment_method`): the steps are catalog nodes the engine runs, an app
is given the library, its return route and its table, a gateway that keeps
cards declares the events a process listens for, and the author is refused a
save nobody records or a charge with no card and no amount.

The runtime's own behaviour is pinned by
`templates/runtime/__tests__/a-saved-card-is-charged-only-as-stripe-says.test.mts`
and `the-saved-card-steps-check-what-they-are-given.test.mts`.
"""
from __future__ import annotations

import types
import uuid

import pytest

from services.blueprint.agent_contract import AgentResult, ArtifactProposal, InvalidTrigger, check_workflow_triggers
from services.blueprint.service import BlueprintService
from services.catalog import workflow_nodes
from services.payments import app_payments as AP
from services.payments import need as N
from services.payments import providers as P

STEPS = ("save_payment_method", "charge_payment_method", "remove_payment_method")


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("FORGE_INTEGRATIONS_SECRET", "test-secret-for-payment-gateways-0123")


def test_the_steps_are_catalog_nodes_with_their_keys():
    cat = workflow_nodes()
    assert set(STEPS) <= set(cat.action_types)
    assert cat.step_errors({"key": "s", "type": "action", "config": {"actionType": "save_payment_method"}}), \
        "a save names the record the card is for"
    assert cat.step_errors({"key": "c", "type": "action", "config": {"actionType": "charge_payment_method",
                                                                     "reference": {"entity": "Org", "id": "x"}}}), \
        "a charge names how much"
    assert cat.step_errors({"key": "c", "type": "action", "config": {"actionType": "charge_payment_method",
                                                                     "methodId": "m", "amount": 5}}) == []
    from services.node_config_specs import NODE_CONFIG_SPECS
    assert all(NODE_CONFIG_SPECS[s] == NODE_CONFIG_SPECS["take_payment"] for s in STEPS), "the same keys as a payment"


def test_an_app_is_given_the_library_its_return_and_its_table(tmp_path):
    root = tmp_path / "app"
    (root / "src" / "db" / "schema").mkdir(parents=True)
    (root / "package.json").write_text("{}")
    (root / "src" / "db" / "schema" / "index.ts").write_text('export * from "./orders";\n')
    changed = AP.install_runtime(root, {"payments": {"needed": True, "models": ["one_time"], "gateways": []}})
    for rel in ("src/lib/payments/methods.ts", "src/app/api/pay/method-return/route.ts", "src/db/schema/_forge_payment_methods.ts"):
        assert rel in changed and (root / rel).is_file(), rel
    barrel = (root / "src" / "db" / "schema" / "index.ts").read_text()
    assert 'export { forgePaymentMethods } from "./_forge_payment_methods";' in barrel
    assert "forge_payment_methods" in (root / "src/db/schema/_forge_payment_methods.ts").read_text()
    # An app that has the payments table already still gets the cards' table.
    (root / "src/db/schema/index.ts").write_text('export { forgePayments } from "./_forge_payments";\n')
    AP.install_runtime(root, None)
    assert "_forge_payment_methods" in (root / "src/db/schema/index.ts").read_text()


def _row(provider: str, currencies=("USD",)):
    return types.SimpleNamespace(id=uuid.uuid4(), provider=provider, label=provider.title(), coverage="both", home_country=None,
                                 currencies=list(currencies), deleted_at=None, checks={}, is_default=False,
                                 test_ct=None, test_iv=None, live_ct=None, live_iv=None)


def test_only_a_gateway_that_keeps_cards_says_a_card_was_saved(tmp_path):
    assert P.PROVIDERS["stripe"].saves_cards and not P.PROVIDERS["tamara"].saves_cards
    svc = BlueprintService.create(output_dir=tmp_path, app_id="a", name="App", domain="d", description="Agency fees, card on file.")
    svc.doc.setdefault("product", {})["currency"] = "AED"
    svc.validate()
    svc.save()
    AP.choose(BlueprintService.load(output_dir=tmp_path), gateways=[_row("stripe", ["AED", "USD"]), _row("tamara", ["AED"])],
              needed=True, models=["one_time"], output_dir=str(tmp_path))
    rows = {r["provider"]: r for r in BlueprintService.load(output_dir=tmp_path).doc["integrations"] if r.get("serves") == "take_payment"}
    assert set(AP.METHOD_EVENTS) <= set(rows["stripe"]["inbound"]["events"])
    assert not set(AP.METHOD_EVENTS) & set(rows["tamara"]["inbound"]["events"])
    assert {"payment_intent.succeeded", "payment_intent.payment_failed"} <= set(AP.WEBHOOK_EVENTS["stripe"])


def test_the_workflow_agents_are_told_how_a_card_is_kept():
    doc = {"payments": {"needed": True, "models": ["one_time"], "gateways": [], "decidedBy": "person"}}
    note = AP.agent_note(doc, "workflows")
    assert "save_payment_method" in note and "payment_method.saved" in note and "needs_payer" in note
    assert "save_payment_method" in AP.agent_note({"payments": {"needed": False, "decidedBy": "person"}}, "workflows"), \
        "an app that takes no money is told not to write one"
    took = N.signals({"workflows": [{"id": "FLOW-1", "name": "Charge the fee", "status": "APPROVED",
                                     "steps": [{"key": "c", "type": "action", "config": {"actionType": "charge_payment_method"}}]}]})
    assert took["checkout"] == ["Charge the fee"], "a process that charges a saved card takes money"


DOC = {"roles": [{"id": "ROLE-001", "name": "Agency Admin"}], "data": {"entities": [{"id": "ENTITY-001", "name": "Organisation"}]},
       "integrations": [{"id": "INT-001", "name": "Stripe", "status": "APPROVED", "serves": "take_payment",
                         "secretRefs": ["STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET"],
                         "inbound": {"events": ["payment.succeeded", *AP.METHOD_EVENTS], "verify": "provider",
                                     "signingSecretRef": "STRIPE_WEBHOOK_SECRET"}}],
       "workflows": [{"id": "FLOW-002", "name": "Record the card on file", "status": "APPROVED",
                      "trigger": {"kind": "webhook", "integration": "INT-001", "event": "payment_method.saved"}, "steps": []}]}


def _flow(action: str, cfg: dict) -> AgentResult:
    return AgentResult(task_id="T", agent="workflow", proposals=[ArtifactProposal(
        section="workflows", natural_key="Card", body={"name": "Card", "trigger": {"kind": "manual"},
        "steps": [{"key": "s", "name": "Card", "type": "action", "config": {"actionType": action, **cfg}}]})])


def test_a_save_that_names_its_record_passes_when_something_records_it():
    check_workflow_triggers(_flow("save_payment_method", {"reference": {"entity": "Organisation", "id": "{{orgId}}"}}), DOC)
    check_workflow_triggers(_flow("charge_payment_method", {"reference": {"entity": "Organisation", "id": "{{orgId}}"}, "amount": "{{fee}}"}), DOC)
    check_workflow_triggers(_flow("charge_payment_method", {"methodId": "{{org.cardMethodId}}", "amount": 10}), DOC)


@pytest.mark.parametrize("action,cfg,doc,said", [
    ("save_payment_method", {}, DOC, "names the record the card is for"),
    ("save_payment_method", {"reference": {"entity": "Organisation", "id": "x"}}, {**DOC, "workflows": []}, "nothing listens for `payment_method.saved`"),
    ("save_payment_method", {"reference": {"entity": "Organisation", "id": "x"}}, {**DOC, "integrations": []}, "no integration `serves: take_payment`"),
    ("charge_payment_method", {"amount": 5}, DOC, "names the card"),
    ("charge_payment_method", {"methodId": "m"}, DOC, "says how much"),
])
def test_a_card_step_nobody_can_settle_is_refused(action, cfg, doc, said):
    with pytest.raises(InvalidTrigger, match=said):
        check_workflow_triggers(_flow(action, cfg), doc)
