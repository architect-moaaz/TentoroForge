/**
 * The saved-card steps, run from the SHIPPED workflows/index.ts: what each
 * refuses before anything reaches a gateway, and what it hands the payments
 * library. A card is saved FOR a record; a charge names the card or the
 * record whose card it is, and an amount that cannot be read is never
 * charged (there is no "whole" to fall back to).
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";
(globalThis as any).__secrets = {};
(globalThis as any).__connected = {};
(globalThis as any).__persisted = [];
(globalThis as any).__mailed = [];
(globalThis as any).__saves = [];
(globalThis as any).__charges = [];
(globalThis as any).__removes = [];

installHarness({
  stubs: {
    "@/db": "export const db = { insert: (t) => ({ values: async (v) => { globalThis.__persisted.push(v); return [v]; } }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = () => ({}); export const and = () => ({}); export const sql = (...a) => ({ __sql: a }); export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    // nodemailer is CommonJS: Node's interop gives the shipped code a named
    // `createTransport` as well as a default, and it calls the named one.
    nodemailer: "export const createTransport = () => ({ sendMail: async (m) => { globalThis.__mailed.push(m); return { messageId: 'mid-1' }; } }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    "../payments/methods": "export const startSave = async (i) => { globalThis.__saves.push(i); return { url: 'https://checkout/x', methodId: 'm-1', provider: 'stripe', live: true }; }; export const chargeMethod = async (i) => { globalThis.__charges.push(i); return { status: 'succeeded', charged: true, paymentId: 'p-1' }; }; export const removeMethod = async (i) => { globalThis.__removes.push(i); return { removed: true, methodId: i.methodId ?? 'm-1' }; };",
    "../payments": "export const ledgerGet = async (id) => (globalThis.__row && globalThis.__row.id === id ? globalThis.__row : null); export const secretsFor = async () => ({ secret: 'sk_test_x' }); export const toMinor = (a) => Math.round(a * 100); export const toMajor = (m) => m / 100; export const gateways = () => [{ provider: 'stripe', integration: 'stripe' }]; export const ledgerSet = async (id, p) => { globalThis.__sets.push(p); }; export const settle = async (slug, ev) => { globalThis.__settled.push(ev); return { moved: true }; }; export const ADAPTERS = { stripe: { refund: async (input) => { globalThis.__refunds.push(input); return { refundId: 're_' + globalThis.__refunds.length, status: 'succeeded' }; } } };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});

const mod: any = await import("../workflows/index.ts");
mod.registerDefaultActions();
const h = (globalThis as any).__handlers;
ok(["save_payment_method", "charge_payment_method", "remove_payment_method"].every((k) => typeof h[k] === "function"),
  "the shipped module registers the three saved-card steps");
const ctx = (vars: Record<string, unknown>, user: any = { id: "u-1", email: "payer@example.com", name: "A Payer" }) =>
  ({ input: vars, variables: { ...vars, __origin: "https://app.example" }, user, log: [], workflowId: "wf-1" }) as any;
const G = globalThis as any;

let out = await h.save_payment_method({ successPage: "/billing" }, ctx({}));
ok(out?.error && G.__saves.length === 0, "saving refuses a card for no record");
out = await h.save_payment_method({ reference: { entity: "Organisation", id: "{{org}}" }, successPage: "/billing", cancelPage: "https://evil.example/x" },
  ctx({ org: "org-1" }));
const saved = G.__saves[0];
ok(!out.error && out.url === "https://checkout/x" && out.methodId === "m-1", "a card for a record: the payer is sent to the gateway's page");
ok(saved.entity === "Organisation" && saved.entityId === "org-1" && saved.actorId === "u-1" && saved.customerEmail === "payer@example.com",
  "for that record, by the person acting, under their email");
ok(saved.successUrl === "https://app.example/billing" && saved.cancelUrl === "https://app.example/billing",
  "back to a page of the app — an address elsewhere is not followed");

out = await h.charge_payment_method({ amount: 10 }, ctx({}));
ok(out?.error && G.__charges.length === 0, "a charge naming neither the card nor its record refuses");
for (const [what, amount, vars] of [["a field the form did not send", "{{amt}}", {}], ["zero", 0, {}], ["text", "{{amt}}", { amt: "ten" }]] as const) {
  out = await h.charge_payment_method({ reference: { entity: "Organisation", id: "org-1" }, amount, currency: "USD" }, ctx(vars as any));
  ok(out?.error && G.__charges.length === 0, `an amount that is ${what} is never charged`);
}
out = await h.charge_payment_method({ reference: { entity: "Organisation", id: "org-1" }, amount: "{{amt}}", currency: "usd",
  description: "Invoice {{inv}}", for: { entity: "BillingInvoice", id: "{{inv}}" }, idempotencyKey: "inv-{{inv}}" }, ctx({ amt: 25.5, inv: "INV-7" }));
const c = G.__charges[0];
ok(!out.error && out.status === "succeeded" && out.charged === true && out.paymentId === "p-1", "a charge answers what became of it");
eqJson({ entity: c.entity, entityId: c.entityId, amountMinor: c.amountMinor, currency: c.currency, description: c.description,
  forEntity: c.forEntity, forId: c.forId, key: c.key },
  { entity: "Organisation", entityId: "org-1", amountMinor: 2550, currency: "USD", description: "Invoice INV-7",
    forEntity: "BillingInvoice", forId: "INV-7", key: "inv-INV-7" },
  "the record's card, in minor units of its currency, for the invoice it pays, once per key");

out = await h.remove_payment_method({}, ctx({}));
ok(out?.error && G.__removes.length === 0, "removing names the card or its record");
out = await h.remove_payment_method({ methodId: "{{m}}" }, ctx({ m: "m-9" }));
ok(out.removed === true && G.__removes[0].methodId === "m-9", "a named card is removed");

done("the saved-card steps check what they are given");
