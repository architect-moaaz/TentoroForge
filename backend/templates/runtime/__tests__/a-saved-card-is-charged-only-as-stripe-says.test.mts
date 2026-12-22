/**
 * A card kept to charge later, at Stripe — run from the SHIPPED stripe.ts and
 * stand-in.ts, with `fetch` recorded.
 *
 * Saving opens Checkout in setup mode under a Customer (made once, kept when
 * a record replaces its card); the card is believed saved only when Stripe's
 * session is complete and its SetupIntent succeeded, and only its brand, last
 * four digits and expiry come back. A charge is a PaymentIntent confirmed
 * off-session: a refused card is an answer (failed, with Stripe's words), a
 * bank that wants the payer there is `needs_payer`, never a fault. A charge's
 * own events settle it; a checkout's intent events never settle anything.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

installHarness({ stubs: {
  "drizzle-orm": "export const sql = Object.assign((s, ...v) => ({ s, v }), { join: (a) => a });",
  "@/db": "export const db = { async execute() { return []; } };",
} });

const calls: Array<{ url: string; method: string; headers: Record<string, string>; body: string }> = [];
let answer: (url: string, init: any) => { status: number; body: any } = () => ({ status: 200, body: {} });
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  const headers: Record<string, string> = {};
  for (const [k, v] of Object.entries(init.headers ?? {})) headers[k.toLowerCase()] = String(v);
  calls.push({ url: String(url), method: String(init.method ?? "GET"), headers, body: String(init.body ?? "") });
  const a = answer(String(url), init);
  return new Response(JSON.stringify(a.body), { status: a.status, headers: { "content-type": "application/json" } });
};
const form = (body: string) => Object.fromEntries(new URLSearchParams(body).entries());

const { stripeAdapter } = await import("../payments/stripe.ts");
const { standInAdapter } = await import("../payments/stand-in.ts");
const m = stripeAdapter.methods!;
const secrets = { secret: "sk_test_x" };

// --- Saving: a Customer, then Checkout in setup mode ---------------------
calls.length = 0;
answer = (url) => url.endsWith("/v1/customers") ? { status: 200, body: { id: "cus_1" } }
  : { status: 200, body: { id: "cs_setup_1", url: "https://checkout.stripe.com/c/cs_setup_1" } };
let started = await m.start({ methodId: "pm-row-1", customerEmail: "payer@example.com", customerName: "A Payer",
  successUrl: "https://app/api/pay/method-return?method=pm-row-1", cancelUrl: "https://app/api/pay/method-return?method=pm-row-1&cancelled=1",
  metadata: { methodId: "pm-row-1", entity: "Organisation", entityId: "org-1" } }, secrets, "https://app");
ok(calls[0].url.endsWith("/v1/customers") && form(calls[0].body).email === "payer@example.com" && calls[0].headers["idempotency-key"] === "cus-pm-row-1",
  "a record with no customer at Stripe gets one, once per saved card (idempotency key)");
const session = form(calls[1].body);
ok(calls[1].url.endsWith("/v1/checkout/sessions") && session.mode === "setup" && session.customer === "cus_1"
  && session["payment_method_types[0]"] === "card" && session.client_reference_id === "pm-row-1"
  && session["setup_intent_data[metadata][methodId]"] === "pm-row-1" && session["metadata[entity]"] === "Organisation",
  "the card is typed on Checkout in setup mode, under that customer, carrying the app's id for the saved card");
ok(!("line_items[0][price_data][unit_amount]" in session) && !("amount" in session), "saving a card charges nothing");
eqJson(started, { url: "https://checkout.stripe.com/c/cs_setup_1", providerRef: "cs_setup_1", customerRef: "cus_1" }, "and the payer is sent to Stripe's page");

calls.length = 0;
started = await m.start({ methodId: "pm-row-2", customerRef: "cus_1", successUrl: "s", cancelUrl: "c", metadata: {} }, secrets, "https://app");
ok(calls.length === 1 && form(calls[0].body).customer === "cus_1", "a record replacing its card keeps its customer: none is made again");

// --- Believed saved only when Stripe says so -----------------------------
const card = { id: "pm_1", customer: "cus_1", card: { brand: "visa", last4: "4242", exp_month: 12, exp_year: 2031, fingerprint: "secret-ish" } };
answer = () => ({ status: 200, body: { id: "cs_setup_1", status: "complete", customer: "cus_1",
  setup_intent: { id: "seti_1", status: "succeeded", payment_method: card } } });
calls.length = 0;
let saved = await m.confirm({ providerRef: "cs_setup_1", customerRef: "cus_1" }, secrets);
ok(calls[0].url.includes("/v1/checkout/sessions/cs_setup_1") && calls[0].url.includes("expand[]=setup_intent.payment_method"),
  "the session is read from Stripe, with the card it saved");
eqJson(saved, { status: "active", methodRef: "pm_1", customerRef: "cus_1", brand: "visa", last4: "4242", expMonth: 12, expYear: 2031 },
  "a complete session whose SetupIntent succeeded is a card on file — brand, last four and expiry only");
answer = () => ({ status: 200, body: { id: "cs_setup_1", status: "open", setup_intent: { id: "seti_1", status: "requires_payment_method" } } });
saved = await m.confirm({ providerRef: "cs_setup_1" }, secrets);
eqJson(saved, { status: "pending" }, "a page still open is not a saved card");
answer = () => ({ status: 200, body: { id: "cs_setup_1", status: "expired" } });
saved = await m.confirm({ providerRef: "cs_setup_1" }, secrets);
eqJson(saved, { status: "failed" }, "an expired page saved nothing");

// --- Charging with the payer away -----------------------------------------
const charge = { paymentId: "pay-1", customerRef: "cus_1", methodRef: "pm_1", amountMinor: 2500, currency: "USD", description: "Invoice INV-1",
  metadata: { paymentId: "pay-1", method: "pm-row-1" }, idempotencyKey: "charge-pay-1" };
calls.length = 0;
answer = () => ({ status: 200, body: { id: "pi_1", status: "succeeded" } });
let out = await m.charge(charge, secrets);
const pi = form(calls[0].body);
ok(calls[0].url.endsWith("/v1/payment_intents") && pi.amount === "2500" && pi.currency === "usd" && pi.customer === "cus_1"
  && pi.payment_method === "pm_1" && pi.off_session === "true" && pi.confirm === "true"
  && pi["metadata[paymentId]"] === "pay-1" && pi["metadata[offSession]"] === "1" && calls[0].headers["idempotency-key"] === "charge-pay-1",
  "a charge is one PaymentIntent, confirmed off-session on the saved card, once per ledger payment");
eqJson(out, { status: "succeeded", providerRef: "pi_1" }, "and Stripe's succeeded is succeeded");

answer = () => ({ status: 402, body: { error: { type: "card_error", code: "card_declined", decline_code: "insufficient_funds",
  message: "Your card has insufficient funds.", payment_intent: { id: "pi_2", status: "requires_payment_method" } } } });
out = await m.charge(charge, secrets);
eqJson(out, { status: "failed", providerRef: "pi_2", reason: "Your card has insufficient funds.", code: "insufficient_funds" },
  "a declined card is an answer — failed, in Stripe's words — not a fault");
answer = () => ({ status: 402, body: { error: { type: "card_error", code: "authentication_required",
  message: "Your card was declined. This transaction requires authentication.", payment_intent: { id: "pi_3", status: "requires_payment_method" } } } });
out = await m.charge(charge, secrets);
ok(out.status === "needs_payer" && out.providerRef === "pi_3" && out.code === "authentication_required",
  "a bank that wants the payer there (3-D Secure) is needs_payer: nothing taken, the process sends them to pay");
answer = () => ({ status: 200, body: { id: "pi_4", status: "processing" } });
out = await m.charge(charge, secrets);
eqJson(out, { status: "pending", providerRef: "pi_4" }, "a charge still clearing is pending: its event settles it");
answer = () => ({ status: 500, body: { error: { message: "Stripe is down" } } });
let threw = false;
try { await m.charge(charge, secrets); } catch { threw = true; }
ok(threw, "Stripe not answering is a fault (the step says so), never a decline");

// --- A charge's refund and reads name its intent ---------------------------
calls.length = 0;
answer = () => ({ status: 200, body: { id: "re_1", status: "succeeded" } });
await stripeAdapter.refund({ providerRef: "pi_1", amountMinor: 500 }, secrets);
ok(calls.length === 1 && form(calls[0].body).payment_intent === "pi_1", "a saved card's charge is refunded by its intent, with no session to read");
calls.length = 0;
answer = () => ({ status: 200, body: { id: "pi_1", status: "succeeded", amount: 2500, amount_received: 2500, currency: "usd" } });
const confirmed = await stripeAdapter.confirm!({ id: "pay-1", providerRef: "pi_1", amountMinor: 2500, currency: "USD", metadata: {} }, {}, secrets);
ok(calls[0].url.includes("/v1/payment_intents/pi_1") && confirmed.status === "succeeded" && confirmed.amountMinor === 2500,
  "asking about a pending charge again reads its intent (the hourly re-check), not a session");

// --- Events ----------------------------------------------------------------
const ev = (type: string, object: any) => stripeAdapter.normalizeEvent({ id: "evt_1", type, data: { object } });
eqJson(ev("checkout.session.completed", { id: "cs_setup_1", mode: "setup", client_reference_id: "pm-row-1", metadata: {} }),
  { type: "method.saved", providerRef: "cs_setup_1", metadata: { methodId: "pm-row-1" } },
  "a setup session completing is a card to read from Stripe, never a payment");
ok(ev("checkout.session.expired", { id: "cs_setup_1", mode: "setup", metadata: { methodId: "pm-row-1" } })?.type === "method.saved",
  "and one expiring is read too (it saved nothing)");
const paid = ev("payment_intent.succeeded", { id: "pi_1", amount: 2500, amount_received: 2500, currency: "usd", metadata: { paymentId: "pay-1", offSession: "1" } });
ok(paid?.type === "payment.succeeded" && paid?.paymentId === "pay-1" && paid?.providerRef === "pi_1" && paid?.amountMinor === 2500 && paid?.currency === "USD",
  "an off-session charge that cleared later is paid, at its own amount");
ok(ev("payment_intent.payment_failed", { id: "pi_2", metadata: { paymentId: "pay-1", offSession: "1" } })?.type === "payment.failed",
  "and one that failed later is failed");
ok(ev("payment_intent.succeeded", { id: "pi_9", amount: 100, currency: "usd", metadata: { paymentId: "pay-9" } }) === null,
  "a checkout's own intent event settles nothing (its session does)");
ok(ev("checkout.session.completed", { id: "cs_pay_1", mode: "payment", payment_status: "paid", amount_total: 100, currency: "usd", metadata: { paymentId: "pay-9" } })?.type === "payment.succeeded",
  "a payment checkout is still a payment");

// --- The stand-in ----------------------------------------------------------
const sm = standInAdapter.methods!;
const s = await sm.start({ methodId: "11111111-2222-3333-4444-555555555555", successUrl: "s", cancelUrl: "c", metadata: {} }, { secret: "" }, "https://app");
ok(s.url === "https://app/pay/stand-in?method=11111111-2222-3333-4444-555555555555", "before keys, the payer is sent to the app's own stand-in page");
eqJson(await sm.charge({ ...charge, methodRef: "standin_pm_abc" }, { secret: "" }), { status: "succeeded", providerRef: "standin_pi_pay-1" },
  "a stand-in card that pays is charged (nobody is)");
ok((await sm.charge({ ...charge, methodRef: "standin_pm_declines_abc" }, { secret: "" })).status === "failed",
  "and one saved to decline is refused, so a process's declined path can be tried");

done("a saved card is charged only as stripe says");
