/**
 * The payer who approved on the gateway's page and never came back: with no
 * notification to tell the app (Tamara without its notification token), the
 * hourly tick asks the gateway again about each payment still pending, through
 * the same `confirm` the return uses. Only gateways whose `confirm` needs
 * nothing from the return are asked (not Razorpay's signed return), only
 * payments old enough to have been abandoned, and an app that takes no money
 * is never looked in.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const PID = "11111111-2222-3333-4444-555555555555";
(globalThis as any).__payments = { needed: true, currency: "AED", plans: [], gateways: [
  { id: "g1", provider: "stripe", label: "Stripe", coverage: "both", currencies: ["USD", "AED"], integration: "stripe", isDefault: true },
  { id: "g2", provider: "tamara", label: "Tamara", coverage: "domestic", currencies: ["AED"], integration: "tamara" }] };
(globalThis as any).__env = { TAMARA_API_TOKEN: "tamara-api-token", TAMARA_ENV: "sandbox" };
installHarness({ stubs: {
  "drizzle-orm": "export const sql = Object.assign((s, ...v) => ({ s, v }), { join: (a) => a });",
  "@/db": "export const db = { async execute(q) { return globalThis.__dbExec(q); } };",
  "@/lib/integrations/connected": "export function connectedService() { return undefined; } export const INBOUND = {};",
  "@/lib/integrations/resolver": "export async function getSecret(_p, k) { return globalThis.__env?.[k]; }",
  "@/lib/payments-config": "export const PAYMENTS = globalThis.__payments;",
  "@/lib/events/bus": "export async function emitEventAndProcess(t) { globalThis.__told.push(t); return { id: 'e' }; }",
} });
(globalThis as any).__told = [];

let state = "approved";
const calls: string[] = [];
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  calls.push(`${init.method ?? "GET"} ${String(url).replace("https://api-sandbox.tamara.co", "")}`);
  if (String(url).endsWith("/authorise")) state = "authorised";
  if (String(url).endsWith("/payments/capture")) state = "fully_captured";
  return new Response(JSON.stringify({ order_id: "ord-1", order_reference_id: PID, status: state,
    total_amount: { amount: 935, currency: "AED" }, transactions: state === "fully_captured" ? { captures: [{ capture_id: "cap-1" }] } : {} }),
    { status: 200, headers: { "content-type": "application/json" } });
};

const pay: any = await import("../payments/index.ts");
const ledger: any = { id: PID, provider: "tamara", provider_ref: "ord-1", status: "pending", amount_minor: 93500, currency: "AED",
  entity: "LicensingFeePayment", entity_id: "fee-1", actor_id: null, metadata: {} };
let swept: any = null;
(globalThis as any).__dbExec = (q: any) => {
  const text = (q.s ?? []).join("?");
  if (/SELECT id FROM forge_payments/.test(text)) { swept = { text, v: q.v }; return ledger.status === "pending" ? [{ id: PID }] : []; }
  if (/SELECT \* FROM forge_payments/.test(text)) return [{ ...ledger }];
  if (/UPDATE forge_payments SET status = .* AND status IN/s.test(text)) { const [to] = q.v; if (ledger.status === to) return []; ledger.status = to; return [{ id: PID }]; }
  return [];
};

const now = new Date("2026-12-07T12:00:00Z");
const out = await pay.recheckPending(now);
eqJson(out, { checked: 1, settled: 1, errors: 0 }, "a payment still pending is asked about again and settled");
eqJson([ledger.status, (globalThis as any).__told], ["succeeded", ["tamara.payment.succeeded", "stripe.payment.succeeded"]],
  "the approved order is collected, and the app is told it was paid");
eqJson(calls, ["GET /orders/ord-1", "POST /orders/ord-1/authorise", "GET /orders/ord-1", "POST /payments/capture", "GET /orders/ord-1"],
  "through the same steps as the payer's return: read, authorise, read, capture, read");
const providers = swept.v.find((x: any) => Array.isArray(x)).flatMap((x: any) => x.v);
eqJson(providers.sort(), ["stripe", "tamara"], "only gateways that can be asked without the payer's return (not Razorpay, not the stand-in)");
eqJson([swept.v.includes("2026-12-07T11:45:00.000Z"), swept.v.includes("2026-11-30T12:00:00.000Z")], [true, true],
  "only payments more than 15 minutes old and less than a week old");

ledger.status = "succeeded"; calls.length = 0;
eqJson(await pay.recheckPending(now), { checked: 0, settled: 0, errors: 0 }, "nothing pending, nothing asked");
ok(calls.length === 0, "and the gateway is not called");

(globalThis as any).__payments.gateways = [];
swept = null;
eqJson(await pay.recheckPending(now), { checked: 0, settled: 0, errors: 0 }, "an app that takes no money is not looked in");
ok(swept === null, "its database is not even asked");

done("A payer who never came back is still paid for");
