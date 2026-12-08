/**
 * A payment and a subscription name who acted.
 *
 * The bus starts a workflow as the event's `__actor` only (r19 review): a
 * `user` in a payload is data. The payment and billing modules built their
 * events with `user: { id }` alone, so `stripe.payment.succeeded` and
 * `billing.subscription.*` workflows ran as nobody — `$user.id` null, owner
 * columns unfilled. Both now name the payer / subscriber as `__actor`: the
 * ledger and subscription rows are the platform's own. The bus half (an
 * `__actor` is the run's person; a `user` is not) is checked in
 * an-event-starts-and-resumes-only-what-the-application-allows.test.mts.
 *
 * Runs the SHIPPED payments/index.ts (and reads billing.ts's event).
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";
import { readFileSync } from "node:fs";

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
  "@/lib/events/bus": "export async function emitEventAndProcess(t, o) { globalThis.__told.push({ type: t, payload: o?.payload }); return { id: 'e' }; }",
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
  entity: "LicensingFeePayment", entity_id: "fee-1", actor_id: "u-payer", metadata: {} };
let swept: any = null;
(globalThis as any).__dbExec = (q: any) => {
  const text = (q.s ?? []).join("?");
  if (/SELECT id FROM forge_payments/.test(text)) { swept = { text, v: q.v }; return ledger.status === "pending" ? [{ id: PID }] : []; }
  if (/SELECT \* FROM forge_payments/.test(text)) return [{ ...ledger }];
  if (/UPDATE forge_payments SET status = .* AND status IN/s.test(text)) { const [to] = q.v; if (ledger.status === to) return []; ledger.status = to; return [{ id: PID }]; }
  return [];
};

const now = new Date("2026-12-07T12:00:00Z");
await pay.recheckPending(now);
const told = (globalThis as any).__told as Array<{ type: string; payload: any }>;
ok(told.length > 0 && told.every((t) => t.payload?.__actor?.id === "u-payer"),
   "every payment event names the payer as its actor");
eqJson(told[0].payload.user, { id: "u-payer" }, "and keeps `user` beside it as data, as before");

const billing = readFileSync(new URL("../payments/billing.ts", import.meta.url), "utf-8");
const emit = billing.slice(billing.indexOf("billing.subscription."), billing.indexOf("billing.subscription.") + 700);
ok(emit.includes("__actor: { id: String(row.user_id) }"), "a subscription event names the subscriber as its actor");

done("a payment and a subscription name who acted");
