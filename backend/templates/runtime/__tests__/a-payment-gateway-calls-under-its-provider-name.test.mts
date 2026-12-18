/**
 * A payment gateway's webhook is registered at /api/webhooks/<provider>
 * (`stripe`), while the app's integration that declares it may carry another
 * name ("Licensing Fee Payments" → `licensing-fee-payments`). Every Stripe
 * event to DITANS answered 404 (2026-12-18). The call under the provider's
 * name reaches that integration's adapter, under the integration's own name;
 * a name that is neither is still no address. Runs the SHIPPED route.
 */
import { installHarness, eqJson, done } from "./_harness.mts";

(globalThis as any).__CALLS__ = [];
installHarness({ stubs: {
  "next/server": "export const NextResponse = { json: (body, init) => ({ status: init?.status ?? 200, body }) };",
  "@/lib/integrations/connected": 'export const INBOUND = { "licensing-fee-payments": { name: "Licensing Fee Payments", provider: "stripe", verify: "provider", signingSecretRef: "STRIPE_WEBHOOK_SECRET", events: [] }, tamara: { name: "Tamara", provider: "tamara", verify: "provider", signingSecretRef: "TAMARA_NOTIFICATION_TOKEN", events: [] } };',
  "@/lib/integrations/providers": 'export const PROVIDER_VERIFIERS = {}; export const PAYMENT_PROVIDERS = new Set(["stripe", "razorpay", "paypal", "tamara"]);',
  "@/lib/events/bus": "export async function emitEventAndProcess() { return { id: 'evt' }; }",
  "@/lib/runtime-loader": "export async function initializeRuntime() {}",
  "@/lib/payments": "export async function onProviderCall(provider, integration, raw, headers, secret) { globalThis.__CALLS__.push({ provider, integration, secret }); return { status: 200, body: { received: true } }; }",
} });

process.env.STRIPE_WEBHOOK_SECRET = "whsec_test";
process.env.TAMARA_NOTIFICATION_TOKEN = "tam";
const route: any = await import("../api-webhooks/route.ts");
const call = (slug: string) =>
  route.POST(new Request(`http://app.test/api/webhooks/${slug}`, { method: "POST", body: "{}", headers: {} }),
             { params: Promise.resolve({ integration: slug }) });
const calls = (globalThis as any).__CALLS__;

{
  const res = await call("stripe");
  eqJson(res.status, 200, "Stripe's call under its provider's name is answered");
  eqJson(calls.at(-1), { provider: "stripe", integration: "licensing-fee-payments", secret: "whsec_test" },
         "by the integration that declares Stripe, under its own name, with its own secret");
}
{
  const res = await call("licensing-fee-payments");
  eqJson(res.status, 200, "the integration's own name still answers");
  eqJson(calls.at(-1).integration, "licensing-fee-payments", "as itself");
}
{
  const res = await call("tamara");
  eqJson(calls.at(-1), { provider: "tamara", integration: "tamara", secret: "tam" }, "a gateway already named for its provider is unchanged");
  eqJson(res.status, 200, "and answered");
}
{
  const res = await call("paypal");
  eqJson(res.status, 404, "a provider no integration declares is not an address");
  const other = await call("nobody");
  eqJson(other.status, 404, "nor is any other name");
  eqJson(other.body.error, "no integration 'nobody' calls in", "and says the name it was asked for");
}
done("a payment gateway calls under its provider name");
