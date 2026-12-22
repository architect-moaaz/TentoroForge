# Payment gateways: set up once, chosen per app, built in when an app takes money

Builds on what already takes money in a generated app: the ledger
(`forge_payments`), hosted checkout through `create_checkout`, signed webhooks
at `/api/webhooks/<integration>`, and the stand-in that takes a payment before
any key is set. That was one provider (Stripe), one-time payments only, keys
typed into a long list under Settings → Integrations, and nothing that asked
the owner which account an app should be paid into.

## What the owner gets

| Stage | What happens |
|---|---|
| **Settings → Integrations → Payments** (organisation) | Add as many gateways as the business uses: Stripe, Razorpay, PayPal. Each has a name, where it takes money (domestic, international or both, with a home country), its currencies, and two sets of keys: **test** (for previews and the test version) and **live** (for production). Keys are checked against the gateway the moment they are saved: the card says *Verified — Acme Pvt Ltd, test mode* or exactly what is wrong. One is the default. |
| **While an app is being made** | Forge works out from the request and the definition whether the app takes money, and how: one-time payments (an order, a booking, a fee), subscriptions (memberships, plans), or both. It says why in a sentence. |
| **"Build app"** | When the app takes money, a dialog asks which gateway(s) it should be paid into, before anything is built. The best choice is already ticked: the default gateway, or a domestic and an international one together. Subscriptions show their plans (name, price, every month/year), editable there. Choices: build with these, or build without payments. With no gateway set up yet, the dialog says so and offers to set one up (opens Settings, comes back ticked) or to build now with test payments and connect later. |
| **The built app** | A payer is sent to the gateway's own secure page (no card ever touches the app). With two gateways the app routes each payer automatically: the domestic gateway for payers in its home country or currency, the international one for everyone else. Subscriptions get a pricing page, a billing page (current plan, next charge, cancel), and access that follows the subscription. |
| **Publish** | Test keys go to the test version and live keys to production; never the other way. Forge registers the app's webhook with Stripe and PayPal itself; for Razorpay it shows the exact address, secret and events to paste once. Payments confirm even before a webhook arrives (see Robustness). |
| **Later** | Every app has a **Payments** panel: turn payments on, change gateways, edit plans. Smith notices when a change makes an app take money ("add a premium plan", "charge for bookings") and asks which gateway, with the same choices. |

## Design

**Gateways are the organisation's; an app references them.**
- Table `payment_gateways` (one row per connected account): provider, label,
  coverage (`domestic` / `international` / `both`), home country, currencies,
  default flag, test and live credentials (encrypted with the platform's
  integrations key, per-row subkey), what each verification found (account
  name, mode, when), soft delete. Admin-only. Values are never returned; a
  key is shown as its last four characters.
- Verification is one read-only call per provider and mode, through one
  module (`services/payments/gateways.py`). A key in the wrong slot (a live key
  saved as test) is refused with that sentence.

**The Blueprint records the decision (`payments`).**
`needed`, `models` (`one_time`, `subscription`), `reason`, `decidedBy`
(`forge` / `person` / `smith`), `gateways` (platform gateway id, provider,
label, coverage, currencies), `routing` (`auto`), `plans` (id, name, interval,
price, currency, trial days, features, highlighted), `access` (`app`: an
active subscription is needed to use the app beyond pricing and billing;
`none`: plans are offered, nothing is locked). One integration row per chosen
provider (`serves: take_payment`) is derived from it, so the existing checks,
`connected.ts` and the workflow agent's `create_checkout` keep working.

**Deciding whether an app takes money** (`services/payments/need.py`): the
person's words first ("no payments", "free"), then a model reading the
request, requirements and product model against a fixed JSON contract
(needed, models, reason, plans, access), checked against deterministic
signals (a `create_checkout` step, a Plan/Subscription/Order record with a
price, words like subscribe/membership/checkout/fee). Without a model it falls
back to the signals alone. Decided once at the product-model review and
recorded; re-decided when the definition changes, never over a person's own
choice.

**The app's runtime.**
- `payments/` gains Razorpay and PayPal adapters beside Stripe, subscription
  methods on each (plan provisioning, subscribe, retrieve, cancel), a
  `confirm` that asks the gateway for the truth, and a router that picks the
  gateway per payer.
- `billing/`: plans projected from the Blueprint, `forge_subscriptions` and
  `forge_plan_refs` (a plan's id at each gateway, created once, reused; keyed
  by the account a key belongs to, so new keys for another account make their
  own plans), and routes: subscribe, return, cancel, status, access, manage.
  One runtime page, `/billing` (plans, the current plan, its next charge or
  end, cancel), the same in every app, styled by the app's tokens; `/pay/*`
  hosts Razorpay's checkout window and the stand-in.
- `access: "app"` is a gate in the app's middleware: a signed-in person
  without a plan reaches only signing in, billing and paying (pages redirect
  to `/billing`, APIs answer 402 `SUBSCRIPTION_REQUIRED`); the app's operators
  are not asked. It reads a short-lived `forge_access` cookie signed with the
  app's secret, and checks the subscription itself when the cookie is missing
  or expired.
- `access: "none"` (the app stays open) locks nothing, so the frame shows the
  way to a plan instead: a "Choose a plan" button above every signed-in page
  (`PlanPrompt`, one of the frame files) for anyone the app says holds none,
  never on `/billing` or `/pay/*`. Before it, the plans were only in the
  account menu and a new member never learned they existed.

**How a subscription ends**
- Cancel at the period's end (the default): access stays until the end paid
  for; asking again sends nothing. Cancel now: access ends at once, even
  after an earlier "at the period's end". A plan that is ending cannot be
  taken again until it ends (it would be charged twice for one period).
- The end is the gateway's own: Stripe's and Razorpay's `ended_at` for one
  cancelled now; PayPal reports no next billing time once cancelled, so a
  known end is never erased by an unknown one.
- A plan or subscription the gateway no longer knows (archived, or the keys
  now point at another account) does not block anyone: the plan is made
  again once and the payer goes on; a cancel ends the subscription here,
  keeping what was paid for until its end. An outage is still an error to
  try again.
- Refunds name their amount and currency (PayPal refunds everything when no
  amount is sent); a partial refund whose currency cannot be known is
  refused. A refund step whose amount resolves to nothing, zero or text
  refuses (never "refund it all"); a part never goes past what is left; the
  same refund asked twice carries one idempotency key. The ledger adds
  refunds up by the gateway's refund id, so two halves are refunded in full.
- A failed renewal's grace (3 days) runs from the failed charge, not the
  period's end (Stripe moves the end on even when the charge fails). A plan
  resumed in Stripe's own portal is resumed here. A plan the gateway still
  charges can be cancelled whatever its grace.
- One checkout per plan at a time (two tabs made two subscriptions); a free
  trial only for someone who never held a plan.

**The live app never takes money for free**
- Every side is told which it is (`FORGE_PAYMENTS_SIDE`: local, test,
  production; Vercel's own `VERCEL_ENV` for an app published before). In
  production a gateway without live keys refuses the payment ("Payments are
  not switched on in this app yet") — the stand-in, whose "Paid" button
  charges nobody, runs only in previews and the test version.
- The app's Payments tab and the publish dialog say, before anyone publishes,
  which chosen gateways cannot take live money (no live keys, refused keys,
  live keys never confirmed, removed) — `readiness` on GET /payments.
- Preparing a publish's payment keys never fails open: an error removes every
  payment variable of an app whose payments are Settings → Integrations → Payments'.

**What the review round (5 Nov 2026) closed**
- The payment question is asked in `_run_dag` for every build door (the
  design-language answer, a resumed build and Smith's "build" went past it).
- Razorpay's webhook signing secret is shown to admins only; a member is told
  it must be pasted. Only the gateways the app uses now are listed.
- A Gallery template taken by another organisation carries what the app sells
  and its plans, never the other organisation's gateways or "you chose".
- "No payments"/"free" in a brief decides only when nothing else takes money
  ("free to browse; members pay ₹999 a month" asks); money paid offline
  ("pay at the front desk") is not money the app takes.
- A price that cannot be charged is said, never dropped: not a number, not
  above zero, finer than its currency (none for JPY, three for KWD).
  Razorpay is never asked to bill more often than weekly.
- Smith turns payments off only when asked to (not on "don't forget to add a
  Pro plan"), never chooses a gateway whose keys were refused, and matches
  gateway names as whole words.
- New keys for a gateway mark its apps' webhooks to be registered again at the
  next publish; a Stripe endpoint is made anew only when Stripe says 404; one
  publish at a time registers an app's webhooks (an advisory lock).
- A Razorpay payer's own notes cannot name another order: an event settles the
  order it is about. A payment settled but not yet told to the app is told
  again (the webhook answers 500 until it is).
- After a plan switch the plan shown and cancelled is the new one; an old
  return address revisited does not end the new plan.
- A payment still clearing waits on `/pay/confirming` (never the cancel page);
  `/billing` puts "confirming" and "not confirmed yet" before "Choose a plan"
  and offers no second payment while it waits.
- The gate: a role people choose at sign-up is never an operator who skips
  the plan; an API read whose access token ran out is renewed through
  `/api/billing/access?api=1`; the cookie is compared in constant time and
  never outlives an ending plan's end.
- Billing POSTs are refused from another site (`Sec-Fetch-Site`/`Origin`).
- `amount_minor` is a bigint (IDR 25,000,000 is past 32 bits).
- An agent never declares a payment service in an app whose payments are
  Settings → Integrations → Payments' (`apply_agent_result` sets it aside): "take payments
  for the memberships" had an agent add Razorpay on its own. An owner's
  choice retires every payment service they did not choose, "test payments"
  included. A change Smith makes before the app is modelled ends with the
  same payment question and button as one after.

**Robustness**
- A payment is believed only from the gateway: its signed webhook, or a
  server-side read of the payment when the person returns (Stripe session,
  Razorpay payment link + signature, PayPal capture). So payments work in a
  local preview, where no webhook can arrive, and before Razorpay's webhook is
  pasted in.
- Every outcome is settled once (ledger state machine; the app's events
  carry a dedupe key per payment, outcome and refund); a late or repeated
  event never moves a payment backwards.
- Amounts in minor units at the gateway, zero-decimal currencies respected.
- Subscription access is read from the app's own table; when the period has
  passed with no renewal heard, the gateway is asked before access is denied.
- Test keys never reach production and live keys never reach a preview or
  the test version.

## One place for payments, and the plan in every app (11 Nov 2026)

- **Gateways are the Payments group of Settings → Integrations**, beside every
  other service an app is wired to; there is no Payments tab (its address
  opens Integrations at `#payments`). A member sees the gateways they may
  choose; keys stay an admin's.
- **Stripe is set up once.** The six `STRIPE_*` values typed under
  Integrations before gateways are not a card of their own: while any is set
  they show in the Payments group with the apps built before gateways that
  still read them, and **Make them a gateway** (`POST …/payment-gateways/
  from-older-keys`) turns them into a Stripe gateway checked with Stripe, each
  key filed by its own prefix. The older values stay until the admin clears them.
- **The frame shows the person's plan** (`(dashboard)/PlanPrompt.tsx`, a frame
  file): asked once per page load from `/api/billing/status`. A holder is
  marked as a member (gold ring and crown, the plan's name beside the name);
  the account menu says the plan and its date — *Pro · renews 3 Dec*, *Free
  trial of Pro · until 20 Nov*, *Pro · ends 3 Dec*, *Pro · payment due*.
  Someone without a plan sees **Choose a plan**. The billing page says a trial
  as a trial.
- **A payments save that changes the app's schema pushes it**, and the
  engine refresh merges the users table instead of copying the template over
  it (`schema_builder.merge_user_schema`).

## Build order
1. Migration + model + service + router for gateways; verification per provider.
2. Settings → Integrations → Payments page.
3. Blueprint `payments` section (Zod, JSON contract) + need detection + gate payload.
4. Runtime adapters (Razorpay, PayPal), subscriptions, routing, pages; injector + sync.
5. The dialog at "Build app" and the server-side gate; projection into the app.
6. Env for preview / test / production; webhook registration at publish.
7. Smith: set up payments, sense the need, the Payments panel.

## Tests
- Unit: crypto round trip, masking, every verification answer (valid, invalid,
  wrong mode, gateway down) through a mocked transport, the auth matrix
  (admin, member, other organisation), need detection over a set of app
  briefs, Blueprint validation, env per side.
- Runtime (vitest): each adapter's requests against the gateways' documented
  shapes, signature verification with real HMACs (valid, tampered, stale),
  normalised events, routing, the subscription state machine, duplicate and
  out-of-order webhooks.
- End to end: a local gateway emulator speaking the documented Stripe,
  Razorpay and PayPal endpoints; a built app pays and subscribes through each
  and renews, fails and cancels by signed webhook.
- Browser: settings (add, verify, wrong key, default, delete), the dialog on
  a real Kimi build of a subscription app and of an app that takes no money.
- The full backend suite, tsc and vitest, compared with the baseline.

## Where it lives
- Platform: `backend/services/payments/` (`providers` catalog + key checks, `gateways` store, `need` decision,
  `app_payments` Blueprint record / agent notes / app files / env by side / build question / Smith sensing,
  `webhooks` registration), `backend/routers/payment_gateways.py`, migration `pg1030_payment_gateways`,
  Smith verb `set_up_payments` (`services/smith/payments_setup.py`).
- App runtime: `backend/templates/runtime/payments/` (`stripe`, `razorpay`, `paypal`, `stand-in`, `routing`,
  `units`, `billing`), `api-billing/*`, `api-pay/{return,confirm,stand-in}`, `pages/billing`, `pages/pay/*`,
  `db/forge-billing.schema.ts`. Installed by `app_payments.install_runtime` (build, Smith's sync, publish).
- Frontend: the Payments group of Settings → Integrations (`components/payments/GatewaysSection.tsx`, drawn by `app/org/[orgId]/settings/integrations`; the old `/settings/payments` address redirects there), the build dialog and the app's Payments
  tab (`components/payments/*`), the shared rule (`lib/payment-gateways.ts`).

## Testing locally without gateway accounts
`backend/scripts/payments_emulator.py` answers the Stripe, Razorpay, PayPal and Tamara endpoints Forge and the apps
call, serves stand-ins for their checkout pages and signs webhooks as they do. Run it, then set
`FORGE_PAYMENTS_EMULATOR=http://127.0.0.1:6599` for the backend and `FORGE_PAY_EMULATOR=http://127.0.0.1:6599`
in an app's `.env.local`. Any key works except one containing "bad". Never set either in production. Its
state is in memory: after a restart it knows none of the subscriptions it made, as a gateway would for
another account's.

Checked end to end on 4 November 2026 against a built app (Task Board) and its own Postgres: subscribe,
renew, fail, cancel at the end and now through each of the three gateways; webhooks (unreturned payer,
renewal, past due, replayed, tampered, stale, wrong secret); the gate; one-time payments through Razorpay
and Stripe (forged and swapped signatures refused, paid once, cancelled); refunds; the billing page in a
browser through a subscribe and a cancel.

Tests: `tests/routers/test_payment_gateways_api.py`, `tests/services/test_an_app_takes_money_the_way_its_owner_chose.py`,
`tests/services/test_tamara_lets_gulf_payers_pay_later.py`, `templates/runtime/__tests__/run-payment-tests.sh`, `frontend/src/__tests__/a-payer-goes-to-the-right-gateway.test.ts`.

## Tamara: pay later in the Gulf (7 Dec 2026)
Tamara is the fourth gateway: buy now, pay later in Saudi Arabia, the UAE, Kuwait, Bahrain and Oman
(SAR, AED, KWD, BHD, OMR). It differs from the card gateways in four ways, and each is built in:

- **One-time payments only.** Tamara holds no subscriptions. `choose` refuses an app that sells plans
  through Tamara alone ("add Stripe, Razorpay or PayPal for the plans"), and the app's billing never
  sends a subscription there (`gatewayFor({subscriptions: true})`).
- **The payer chooses it.** Paying later is a choice, so a payer is never routed to Tamara by currency
  while another gateway takes that currency. A page offers it as its own button, and that process's
  `create_checkout` names it: `provider: "tamara"`, with `customerName` and `customerPhone` (a Gulf
  mobile number, which Tamara requires). The build's agents are told so when Tamara is chosen. A
  currency only Tamara takes goes to Tamara.
- **Approved is not paid.** The payer is approved on Tamara's page; the app then authorises the order
  and captures it in full (what is sold is delivered at once). `confirm` does both, on the payer's
  return or on Tamara's `order_approved` notification, whichever comes first; a step already taken
  answers 409 and the order is read again.
- **Tamara signs the sender, not the body.** Its notification carries `Authorization: Bearer <JWT>`,
  HS256 with the account's notification token, whose claims hold no part of the event. So a
  notification only says "look at order X" (`namesPayment`): the order is read from Tamara with the
  app's API token, checked to be the ledger's own (`order_reference_id` is the ledger id), and only
  then authorised, captured or settled. An order of another app on the same Tamara account is left
  alone (webhooks are per account, not per app).

Keys: an API token and a notification token per mode (Sandbox, Live), checked when saved by reading an
order that does not exist (404 = accepted, 401 = refused). Env: `TAMARA_API_TOKEN`,
`TAMARA_NOTIFICATION_TOKEN`, `TAMARA_ENV` (`sandbox`/`live`). Forge registers the app's webhook at
publish (`POST /webhooks`, type `order`, `order_approved` among the events); the notification token is
the webhook's secret and comes from the keys, not the registration.

Checked end to end on 7 December 2026 against the emulator (`/tamara/...`): a checkout, approval, the
notification alone authorising and capturing it, the payer's late return finding it paid, a refund in
two parts read back from Tamara, a declined order, a forged notification refused.

**Not yet checked against Tamara's real sandbox** (no account). Before going live, confirm with a sandbox
token: that `risk_assessment: {}` is accepted (Tamara's schema lists it as required); the item fields
Tamara insists on for the merchant's category; whether a notification's token `exp` is always set; how
to remove an old webhook address by API (Forge leaves it and says so); and that Tamara's widgets are
shown where its guidelines require them (not built).

## Known limits (v1)
- Razorpay webhooks are pasted by the owner once (Razorpay registers webhooks by API only for its partners);
  payments are confirmed on the payer's return until then.
- The test version is a Vercel preview: Deployment Protection, if switched on, answers gateway webhooks 401.
  Payments are still confirmed on return; renewals on the test side need the protection bypass.
- Stripe allows 16 webhook endpoints per account and PayPal 10 per app: an organisation publishing more apps
  than that on one account needs a relay (not built).
- Switching plans starts the new plan at once and stops the old one renewing (no proration).

## A process from before the gateways still hears its payments (7 Dec 2026)
An app made before gateways were chosen per app has processes listening under its old payment
integration's name (DITANS: `licensing-fee-payments.payment.succeeded`, which marks a licensing fee
paid). Once its owner chose gateways (Stripe and Tamara), payments were announced only as `stripe.…`
and `tamara.…`: the money was taken and the fee stayed unpaid. `settle` now also announces under every
inbound payment integration the app answers to (`INBOUND` in `connected.ts`), so those processes hear
it; a service that takes no payments is never told. Checked on DITANS locally: a Tamara payment and a
Stripe card payment each mark the fee paid.

The emulator's Stripe page now takes Stripe's test cards (4242 4242 4242 4242 pays; 4000 0000 0000 0002
is declined; 4000 0000 0000 9995 has insufficient funds; an expired date or a missing CVC is refused),
keeping the payer on the page with Stripe's words. Its Tamara page declines Tamara's sandbox decline
number, 536422337. A form posted without a card still pays, as the older checks expect.

## Tamara without its notification token; a payer who never came back (7 Dec 2026)
Tamara's notification token is optional. Without it Forge registers no address with Tamara (the app's
webhook row says "Not used · confirmed on return and hourly") and the app's side carries no
`TAMARA_NOTIFICATION_TOKEN`. A payment is confirmed when the payer comes back, as before.

The payer who approved on the gateway's page and never came back (closed the tab, lost the
connection) is no longer lost: the app's hourly tick (`/api/cron/tick`) calls `recheckPending`, which
asks the gateway again about every payment still pending after 15 minutes and less than a week old,
through the same `confirm` the return uses — only for gateways whose `confirm` needs nothing from the
return (`confirmsAlone`: Stripe, Tamara; not Razorpay's signed return). An app that takes no money is
not looked in.

Checked on 7 December 2026 against Tamara's real sandbox (UAE merchant): a payer approved and paid the
first instalment, the return to the app was blocked, Tamara held the order `approved`; the next tick
authorised and captured it (`fully_captured`) and the licensing fee was marked paid.

## A card kept to charge later (22 Dec 2026)

Some apps take a card once and charge it later without the payer present: a fee when it falls due, an invoice paid from the card on file. Three workflow steps do this. They are catalog nodes like `create_checkout`.

- **`save_payment_method`**: `reference: {entity, id}` names the record the card is for. The run's end redirects to `{{<step>.url}}`, the gateway's own page, where the payer types the card. At Stripe this is Checkout in setup mode under a Customer; a record that replaces its card keeps the same Customer. The payer comes back through `/api/pay/method-return`, which asks the gateway what became of the card. A payer who closes the tab is covered by Stripe's `checkout.session.completed` / `expired` event for a setup session, which is read the same way. The app keeps one `forge_payment_methods` row per card. The row holds the gateway's references plus the brand, last four digits and expiry. The newest active card for a record replaces the older one. The app is told `<integration>.payment_method.saved` with `methodId`, `brand`, `last4`, `expMonth`, `expYear`, `entity` and `entityId`. A process with a `webhook` trigger on that event records the card on file on its own record. `payment_method.failed` and `payment_method.removed` follow the same pattern.
- **`charge_payment_method`**: takes `methodId`, or `reference` for the record's card on file, and `amount` in major units. Optional fields are `currency`, `description`, `for: {entity, id}` (the record the money is for) and `idempotencyKey`. The charge is one `forge_payments` row and, at Stripe, one PaymentIntent confirmed off-session. The step answers with a `status`:
  - `succeeded`
  - `failed`, with the gateway's `reason`
  - `needs_payer`: the bank wants the payer present (3-D Secure) and nothing was taken. The process sends the payer to `create_checkout`.
  - `pending`: the payment is still clearing. Stripe's `payment_intent.*` event settles it later.
  - `no_method`

  The outcome is told as `payment.succeeded` / `payment.failed`, exactly as a checkout's. An amount that cannot be read is refused and nothing is charged. A retried step with the same `idempotencyKey` is charged once.
- **`remove_payment_method`**: detaches the card at the gateway and marks the row removed.

Only a gateway with `saves_cards` (Stripe) keeps cards. Its payment integration declares the `payment_method.*` events. Before keys are set, the stand-in's page offers "Card saved", "Saved — charges are declined" and "Failed", so a process's declined path can be tried. The live app never saves or charges through the stand-in.

The emulator handles Stripe's side: Customers, setup-mode Checkout, SetupIntents, PaymentMethods (including detach) and off-session PaymentIntents. Test card 4000 0000 0000 0341 saves, then every charge is declined. Test card 4000 0027 6000 3184 saves, then every charge needs the payer. Tests: `__tests__/a-saved-card-is-charged-only-as-stripe-says.test.mts`, `__tests__/the-saved-card-steps-check-what-they-are-given.test.mts`, `tests/services/test_a_card_is_kept_to_charge_later.py`.
