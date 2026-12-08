/**
 * An app made before gateways were chosen per app: its "fee paid" process
 * listens under the name its payment integration had then
 * (`licensing-fee-payments.payment.succeeded`). Once its owner chooses
 * gateways (Stripe, Tamara), a payment through either is still told under
 * that name — and under the gateways' own — so the process hears it. A
 * service that is not a payment gateway is never told of a payment.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const PID = "11111111-2222-3333-4444-555555555555";
(globalThis as any).__payments = { needed: true, currency: "AED", plans: [], gateways: [
  { id: "g1", provider: "stripe", label: "Stripe", coverage: "both", currencies: ["USD", "AED"], integration: "stripe", isDefault: true },
  { id: "g2", provider: "tamara", label: "Tamara", coverage: "domestic", currencies: ["AED"], integration: "tamara" }] };
(globalThis as any).__inbound = {
  "licensing-fee-payments": { name: "Licensing Fee Payments", provider: "stripe", verify: "provider", signingSecretRef: "STRIPE_WEBHOOK_SECRET", events: [] },
  "tamara": { name: "Tamara", provider: "tamara", verify: "provider", signingSecretRef: "TAMARA_NOTIFICATION_TOKEN", events: [] },
  "docusign": { name: "E-signature", provider: "docusign", verify: "hmac_sha256", signingSecretRef: "DOCUSIGN_HMAC", events: [] },
};
installHarness({ stubs: {
  "drizzle-orm": "export const sql = Object.assign((s, ...v) => ({ s, v }), { join: (a) => a });",
  "@/db": "export const db = { async execute(q) { return globalThis.__dbExec ? globalThis.__dbExec(q) : []; } };",
  "@/lib/integrations/connected": "export function connectedService() { return undefined; } export const INBOUND = globalThis.__inbound;",
  "@/lib/integrations/resolver": "export async function getSecret() { return undefined; }",
  "@/lib/payments-config": "export const PAYMENTS = globalThis.__payments;",
  "@/lib/events/bus": "export async function emitEventAndProcess(t, o) { return globalThis.__emit(t, o); }",
} });

const pay: any = await import("../payments/index.ts");
const row = { id: PID, provider: "tamara", provider_ref: "ord-1", status: "pending", amount_minor: 93500, currency: "AED",
  entity: "ENTITY-096", entity_id: "fee-1", metadata: {} };
(globalThis as any).__dbExec = (q: any) => {
  const text = (q?.s ?? []).join("?");
  if (text.startsWith("SELECT")) return [row];
  if (text.includes("RETURNING id")) { row.status = "succeeded"; return [{ id: PID }]; }
  return [];
};
const told: Array<{ type: string; payload: any }> = [];
(globalThis as any).__emit = (type: string, o: any) => { told.push({ type, payload: o.payload }); return { id: "e" }; };

const out = await pay.settle("tamara", { type: "payment.succeeded", providerRef: "ord-1", paymentId: PID, amountMinor: 93500, currency: "AED", metadata: {} });
ok(out.moved && out.told, "Tamara's payment is settled and told");
eqJson(told.map((t) => t.type).sort(), ["licensing-fee-payments.payment.succeeded", "stripe.payment.succeeded", "tamara.payment.succeeded"],
  "under the gateways' names and the older payment integration's, which the process from before listens to");
ok(!told.some((t) => t.type.startsWith("docusign.")), "a service that takes no payments is not told of one");
eqJson(told.find((t) => t.type.startsWith("licensing-fee-payments."))!.payload.entityId, "fee-1", "carrying the fee it paid");

done("A process from before the gateways still hears its payments");
