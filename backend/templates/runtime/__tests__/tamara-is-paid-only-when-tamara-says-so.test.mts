/**
 * Tamara beside the card gateways: a checkout opened in Tamara's words (the
 * payer's name and Gulf mobile number, amounts as numbers with the
 * currency's decimals), an approved order authorised and captured when the
 * payer comes back, and a notification believed only as "look at order X":
 * its token is checked, its body never trusted, the order read from Tamara.
 * A payer is sent to Tamara only when the step names it, and a subscription
 * never. Runs the SHIPPED modules, with `fetch` recorded.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";
import crypto from "node:crypto";

(globalThis as any).__payments = { needed: true, currency: "SAR", gateways: [], plans: [] };
installHarness({ stubs: {
  "drizzle-orm": "export const sql = Object.assign((s, ...v) => ({ s, v }), { join: (a) => a });",
  "@/db": "export const db = { async execute(q) { return globalThis.__dbExec ? globalThis.__dbExec(q) : []; } };",
  "@/lib/integrations/connected": "export function connectedService() { return undefined; }",
  "@/lib/integrations/resolver": "export async function getSecret(_p, k) { return globalThis.__env?.[k]; }",
  "@/lib/payments-config": "export const PAYMENTS = globalThis.__payments ?? { needed: false, gateways: [], plans: [] };",
  "@/lib/events/bus": "export async function emitEventAndProcess(t, o) { return globalThis.__emit ? globalThis.__emit(t, o) : { id: 'e1' }; }",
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

const T: any = await import("../payments/tamara.ts");
const { tamaraAdapter: tamara } = T;
const keys = { secret: "tamara-api-token", webhookSecret: "notify-secret", env: "sandbox" };
const PID = "11111111-2222-3333-4444-555555555555";

// --- Words, numbers, amounts ------------------------------------------------
eqJson([T.phoneFor("+966 50 123 4567"), T.phoneFor("00971-50-123-4567"), T.phoneFor("0501234567"), T.phoneFor("+1 415 555 0100"), T.phoneFor("")],
  ["+966501234567", "+971501234567", "0501234567", null, null], "a Gulf mobile number as typed; a US number and none are not Tamara's");
eqJson([T.namesOf("Noor Al Amin"), T.namesOf("Noor"), T.namesOf("  ")],
  [{ first_name: "Noor", last_name: "Al Amin" }, { first_name: "Noor", last_name: "Noor" }, null], "a name split as Tamara asks for it");
eqJson([T.money(12550, "SAR"), T.money(3500, "KWD"), T.money(1, "AED")],
  [{ amount: 125.5, currency: "SAR" }, { amount: 3.5, currency: "KWD" }, { amount: 0.01, currency: "AED" }], "amounts are numbers, in the currency's own decimals");
eqJson([T.minorOf({ amount: 125.5, currency: "SAR" }), T.minorOf({ amount: "3.5", currency: "KWD" }), T.minorOf(null)], [12550, 3500, undefined], "and back to minor units");
eqJson(["new", "approved", "authorised", "fully_captured", "partially_refunded", "fully_refunded", "declined", "expired", "canceled"].map(T.statusOf),
  ["pending", "pending", "pending", "succeeded", "partially_refunded", "refunded", "failed", "failed", "cancelled"], "Tamara's statuses in the ledger's words");

// --- A checkout -------------------------------------------------------------
{
  calls.length = 0;
  answer = () => ({ status: 200, body: { order_id: "ord-1", checkout_id: "chk-1", checkout_url: "https://checkout-sandbox.tamara.co/checkout/ord-1", status: "new" } });
  const out = await tamara.createCheckout({ paymentId: PID, amountMinor: 12550, currency: "sar", description: "Licensing fee",
    customerName: "Noor Al Amin", customerPhone: "+966 50 123 4567", customerEmail: "noor@example.com", locale: "ar",
    successUrl: "https://app.test/api/pay/return?payment=p", cancelUrl: "https://app.test/api/pay/return?payment=p&cancelled=1", metadata: {} }, keys, "https://app.test");
  const c = calls.at(-1)!;
  ok(c.url === "https://api-sandbox.tamara.co/checkout" && c.method === "POST", "a checkout session is opened at Tamara's sandbox");
  ok(c.headers.authorization === "Bearer tamara-api-token", "with the API token as a Bearer");
  const b = JSON.parse(c.body);
  eqJson([b.order_reference_id, b.country_code, b.locale, b.total_amount, b.shipping_amount, b.tax_amount],
    [PID, "SA", "ar_SA", { amount: 125.5, currency: "SAR" }, { amount: 0, currency: "SAR" }, { amount: 0, currency: "SAR" }],
    "carrying the ledger's id as its reference, the country of its currency, the payer's language and the amounts as numbers");
  eqJson(b.consumer, { first_name: "Noor", last_name: "Al Amin", phone_number: "+966501234567", email: "noor@example.com" }, "the payer, as Tamara asks");
  eqJson([b.items.length, b.items[0].quantity, b.items[0].total_amount, b.items[0].name], [1, 1, { amount: 125.5, currency: "SAR" }, "Licensing fee"],
    "one item for a single amount");
  eqJson(b.merchant_url, { success: "https://app.test/api/pay/return?payment=p", failure: "https://app.test/api/pay/return?payment=p&cancelled=1",
    cancel: "https://app.test/api/pay/return?payment=p&cancelled=1" }, "every way back is through the app, which asks Tamara");
  eqJson([out.providerRef, out.url, out.sessionId], ["ord-1", "https://checkout-sandbox.tamara.co/checkout/ord-1", "chk-1"], "the payer goes to Tamara's page");

  const lines = await tamara.createCheckout({ paymentId: PID, amountMinor: 30000, currency: "AED", customerName: "A B", customerPhone: "0501234567",
    lineItems: [{ name: "Exam", amountMinor: 10000, quantity: 2 }, { name: "Visa", amountMinor: 10000, quantity: 1 }],
    successUrl: "s", cancelUrl: "c", metadata: {} }, { ...keys, env: "live" }, "x");
  const lb = JSON.parse(calls.at(-1)!.body);
  ok(calls.at(-1)!.url === "https://api.tamara.co/checkout", "live keys go to Tamara's live API");
  eqJson([lb.country_code, lb.items.map((i: any) => [i.quantity, i.unit_price.amount, i.total_amount.amount])], ["AE", [[2, 100, 200], [1, 100, 100]]],
    "line items with their unit and total prices");
  ok(lines.providerRef === "ord-1", "");

  const refused = async (input: any) => {
    const n = calls.length;
    try { await tamara.createCheckout({ paymentId: PID, amountMinor: 100, currency: "SAR", successUrl: "s", cancelUrl: "c", metadata: {}, ...input }, keys, "x"); }
    catch (e) { return [String((e as Error).message), calls.length === n]; }
    return ["", false];
  };
  const [noPhone, sentNothing1] = await refused({ customerName: "A B" });
  ok(/mobile number/.test(noPhone as string) && sentNothing1, "no mobile number: said plainly, nothing sent to Tamara");
  const [usPhone] = await refused({ customerName: "A B", customerPhone: "+1 415 555 0100" });
  ok(/Saudi, UAE/.test(usPhone as string), "a number outside the Gulf: said, not sent");
  const [usd, sentNothing2] = await refused({ currency: "USD", customerName: "A B", customerPhone: "0501234567" });
  ok(/does not take USD/.test(usd as string) && sentNothing2, "a currency Tamara does not take is refused before any call");
}

// --- The payer comes back: authorised, captured, paid ------------------------
{
  const row = { id: PID, providerRef: "ord-1", amountMinor: 12550, currency: "SAR", metadata: {} };
  let state = "approved";
  calls.length = 0;
  answer = (url, init) => {
    if (url.endsWith("/orders/ord-1/authorise")) { state = "authorised"; return { status: 200, body: { order_id: "ord-1", status: "authorised" } }; }
    if (url.endsWith("/payments/capture")) { state = "fully_captured"; return { status: 200, body: { capture_id: "cap-1", status: "fully_captured" } }; }
    return { status: 200, body: { order_id: "ord-1", order_reference_id: PID, status: state, total_amount: { amount: 125.5, currency: "SAR" },
      transactions: state === "fully_captured" ? { captures: [{ capture_id: "cap-1" }] } : {} } };
  };
  const out = await tamara.confirm(row, {}, keys);
  eqJson([out.status, out.amountMinor, out.currency, out.metadata.providerPayment], ["succeeded", 12550, "SAR", "cap-1"], "an approved order is authorised, captured and paid");
  eqJson(calls.map((c) => `${c.method} ${c.url.replace("https://api-sandbox.tamara.co", "")}`),
    ["GET /orders/ord-1", "POST /orders/ord-1/authorise", "GET /orders/ord-1", "POST /payments/capture", "GET /orders/ord-1"],
    "read, authorise, read, capture, read: each step checked against the order itself");
  const cap = JSON.parse(calls[3].body);
  eqJson([cap.order_id, cap.total_amount, typeof cap.shipping_info?.shipped_at, Boolean(cap.shipping_info?.shipping_company)],
    ["ord-1", { amount: 125.5, currency: "SAR" }, "string", true], "captured in full, with the shipping note Tamara requires");

  // The webhook got there first: each step answers 409 and the order says it is paid.
  state = "approved";
  answer = (url) => {
    if (url.endsWith("/authorise") || url.endsWith("/capture")) { state = "fully_captured"; return { status: 409, body: { message: "transition not allowed", errors: [{ error_code: "transition_not_allowed" }] } }; }
    return { status: 200, body: { order_id: "ord-1", order_reference_id: PID, status: state, total_amount: { amount: 125.5, currency: "SAR" } } };
  };
  const again = await tamara.confirm(row, {}, keys);
  ok(again.status === "succeeded", "a step taken already (409) is read again, not a failure");

  for (const [st, want] of [["declined", "failed"], ["expired", "failed"], ["new", "pending"], ["fully_refunded", "succeeded"]] as const) {
    answer = () => ({ status: 200, body: { order_id: "ord-1", order_reference_id: PID, status: st, total_amount: { amount: 125.5, currency: "SAR" } } });
    eqJson((await tamara.confirm(row, {}, keys)).status, want, `an order ${st} is ${want}`);
  }

  calls.length = 0;
  answer = () => ({ status: 200, body: { order_id: "ord-1", order_reference_id: "another-payment", status: "approved", total_amount: { amount: 125.5, currency: "SAR" } } });
  let threw = "";
  try { await tamara.confirm(row, {}, keys); } catch (e) { threw = String((e as Error).message); }
  ok(/belongs to another payment/.test(threw) && calls.length === 1, "another payment's order is refused before it is authorised or captured");
}

// --- Refunds ----------------------------------------------------------------
{
  calls.length = 0;
  answer = () => ({ status: 200, body: { refund_id: "ref-1", status: "partially_refunded", refunded_amount: { amount: 50, currency: "SAR" } } });
  const part = await tamara.refund({ providerRef: "ord-1", amountMinor: 5000, currency: "SAR", idempotencyKey: "refund-p-0-5000" }, keys);
  const rb = JSON.parse(calls.at(-1)!.body);
  ok(calls.at(-1)!.url === "https://api-sandbox.tamara.co/payments/simplified-refund/ord-1", "a refund is Tamara's simplified refund of the order");
  eqJson([rb.total_amount, Boolean(rb.comment), rb.merchant_refund_id, part.refundId, part.status], [{ amount: 50, currency: "SAR" }, true, "refund-p-0-5000", "ref-1", "succeeded"],
    "the part asked for, with the comment Tamara requires and our refund's id");
  calls.length = 0;
  answer = (url) => url.includes("simplified-refund") ? { status: 200, body: { refund_id: "ref-2", status: "fully_refunded" } }
    : { status: 200, body: { order_id: "ord-1", status: "partially_refunded", captured_amount: { amount: 125.5, currency: "SAR" }, refunded_amount: { amount: 50, currency: "SAR" } } };
  const rest = await tamara.refund({ providerRef: "ord-1" }, keys);
  eqJson([JSON.parse(calls.at(-1)!.body).total_amount, rest.status], [{ amount: 75.5, currency: "SAR" }, "succeeded"], "the whole is what is left: captured less refunded");
}

// --- Notifications ------------------------------------------------------------
const jwt = (secret: string, claims: any, alg = "HS256") => {
  const h = Buffer.from(JSON.stringify({ typ: "JWT", alg })).toString("base64url");
  const p = Buffer.from(JSON.stringify(claims)).toString("base64url");
  return `${h}.${p}.${crypto.createHmac("sha256", secret).update(`${h}.${p}`).digest("base64url")}`;
};
{
  const raw = JSON.stringify({ order_id: "ord-1", order_reference_id: PID, event_type: "order_approved", data: [] });
  const fresh = { iss: "Tamara", iat: Math.floor(Date.now() / 1000), exp: Math.floor(Date.now() / 1000) + 900 };
  const good = await tamara.verifyWebhook(raw, new Headers({ authorization: `Bearer ${jwt("notify-secret", fresh)}` }), "notify-secret");
  ok(good.ok && good.eventId === "ord-1:order_approved:", "a token signed with the notification token is believed");
  ok(!(await tamara.verifyWebhook(raw, new Headers({ authorization: `Bearer ${jwt("other", fresh)}` }), "notify-secret")).ok, "one signed with anything else is not");
  ok(!(await tamara.verifyWebhook(raw, new Headers(), "notify-secret")).ok, "nor a call with no token");
  ok(!(await tamara.verifyWebhook(raw, new Headers({ authorization: `Bearer ${jwt("notify-secret", { ...fresh, exp: fresh.iat - 3600 })}` }), "notify-secret")).ok,
    "nor a token past its time (a replay)");
  const none = `${Buffer.from(JSON.stringify({ alg: "none" })).toString("base64url")}.${Buffer.from(JSON.stringify(fresh)).toString("base64url")}.`;
  ok(!(await tamara.verifyWebhook(raw, new Headers({ authorization: `Bearer ${none}` }), "notify-secret")).ok, "nor one that says it needs no signature");
  eqJson(tamara.normalizeEvent(JSON.parse(raw)), null, "the body is never read as what happened");
  eqJson(tamara.namesPayment(JSON.parse(raw)), { providerRef: "ord-1" }, "it only names the order to read");
  eqJson(tamara.namesPayment({ order_id: "ord-1", event_type: "order_refunded", data: { refund_id: "ref-9", refunded_amount: { amount: 20, currency: "SAR" } } }),
    { providerRef: "ord-1", refund: { refundId: "ref-9", amountMinor: 2000 } }, "a refund names its id and part");
}

// --- Into the application: routing and the notification path --------------------
{
  const pay: any = await import("../payments/index.ts");
  const stripe = { id: "s", provider: "stripe", label: "Stripe", coverage: "international", currencies: ["USD", "SAR", "AED"], integration: "stripe", isDefault: true };
  const tam = { id: "t", provider: "tamara", label: "Tamara", coverage: "domestic", homeCountry: "SA", currencies: ["SAR", "AED", "KWD"], integration: "tamara" };
  (globalThis as any).__env = { STRIPE_SECRET_KEY: "sk_test_1", TAMARA_API_TOKEN: "tamara-api-token", TAMARA_NOTIFICATION_TOKEN: "notify-secret", TAMARA_ENV: "sandbox" };
  (globalThis as any).__payments.gateways = [stripe, tam];
  eqJson([(await pay.gatewayFor({ currency: "SAR", country: "SA" })).adapter.provider, (await pay.gatewayFor({ currency: "SAR", country: "SA", provider: "tamara" })).adapter.provider,
    (await pay.gatewayFor({ currency: "KWD", country: "KW" })).adapter.provider],
    ["stripe", "tamara", "tamara"], "a Saudi payer pays by card unless the step names Tamara; a currency only Tamara takes goes to Tamara");
  const sub = await pay.gatewayFor({ currency: "SAR", provider: "tamara", subscriptions: true });
  ok(sub.adapter.provider === "stripe", "a subscription never goes to Tamara, even when named");
  (globalThis as any).__payments.gateways = [tam];
  const only = await pay.gatewayFor({ currency: "SAR", subscriptions: true });
  ok(only.adapter.provider === "stand_in" && /holds subscriptions/.test(only.notice), "with Tamara alone, a subscription is the stand-in's, and it says why");
  const s = await pay.secretsFor("tamara");
  eqJson([s.secret, s.webhookSecret, s.env], ["tamara-api-token", "notify-secret", "sandbox"], "Tamara's keys by name, its side with them");

  // The notification: verified, the order read from Tamara, the ledger settled once.
  const ledger: any = { id: PID, provider: "tamara", provider_ref: "ord-1", status: "pending", amount_minor: 12550, currency: "SAR",
    entity: "LicensingFeePayment", entity_id: "fee-1", actor_id: "u1", metadata: {} };
  const emitted: string[] = [];
  (globalThis as any).__emit = (t: string) => { emitted.push(t); return { id: "e" }; };
  (globalThis as any).__dbExec = (q: any) => {
    const text = (q.s ?? []).join("?");
    if (/^\s*SELECT \* FROM forge_payments/.test(text)) {
      const v = q.v ?? [];
      return v.includes(ledger.id) || v.includes(ledger.provider_ref) ? [{ ...ledger }] : [];
    }
    if (/UPDATE forge_payments SET status = .* WHERE id = .* AND status IN/s.test(text)) {
      const [to] = q.v; if (ledger.status === to) return [];
      ledger.status = to; return [{ id: ledger.id }];
    }
    return [];
  };
  let state = "approved";
  answer = (url) => {
    if (url.endsWith("/authorise")) { state = "authorised"; return { status: 200, body: {} }; }
    if (url.endsWith("/payments/capture")) { state = "fully_captured"; return { status: 200, body: {} }; }
    return { status: 200, body: { order_id: "ord-1", order_reference_id: PID, status: state, total_amount: { amount: 125.5, currency: "SAR" },
      refunded_amount: { amount: state === "partially_refunded" ? 20 : 0, currency: "SAR" } } };
  };
  const token = jwt("notify-secret", { iss: "Tamara", exp: Math.floor(Date.now() / 1000) + 900 });
  const lie = JSON.stringify({ order_id: "ord-1", event_type: "order_captured", data: { captured_amount: { amount: 1, currency: "SAR" } } });
  const out = await pay.onProviderCall("tamara", "tamara", lie, new Headers({ authorization: `Bearer ${token}` }), "notify-secret");
  eqJson([out.status, ledger.status, emitted], [202, "succeeded", ["tamara.payment.succeeded"]],
    "the notification only says where to look: the order is read, captured, and paid at ITS price, not the body's");
  const forged = await pay.onProviderCall("tamara", "tamara", lie, new Headers({ authorization: `Bearer ${jwt("guess", { exp: 9e9 })}` }), "notify-secret");
  ok(forged.status === 401, "a notification with a forged token is refused");
  const elsewhere = await pay.onProviderCall("tamara", "tamara", JSON.stringify({ order_id: "ord-OTHER-APP", event_type: "order_approved", data: [] }),
    new Headers({ authorization: `Bearer ${token}` }), "notify-secret");
  ok(elsewhere.status === 200 && elsewhere.body.ignored === true, "an order this app does not hold (another app on the account) is left alone");

  emitted.length = 0;
  state = "partially_refunded";
  const ref = await pay.onProviderCall("tamara", "tamara", JSON.stringify({ order_id: "ord-1", event_type: "order_refunded",
    data: { refund_id: "ref-9", refunded_amount: { amount: 9999, currency: "SAR" } } }), new Headers({ authorization: `Bearer ${token}` }), "notify-secret");
  eqJson([ref.status, ledger.status, emitted], [202, "partially_refunded", ["tamara.refund.succeeded"]],
    "a refund made in Tamara's portal is read from Tamara: never more than Tamara says was refunded");
}

done("Tamara is paid only when Tamara says so");
