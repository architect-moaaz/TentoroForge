/**
 * Cards kept to charge later — saved on the gateway's own page, charged with
 * the payer away.
 *
 * `save_payment_method` sends the payer to type a card where the gateway
 * keeps it (Stripe Checkout in setup mode; the stand-in's page before keys
 * are set). The payer's return — or the gateway's signed event, for one who
 * closed the tab — asks the gateway what became of it, and a card the gateway
 * says it holds becomes the record's card on file: its brand, last four
 * digits and expiry are told to the application as
 * `<integration>.payment_method.saved`, where a process records them on the
 * record. A newer card for the same record replaces the older one.
 *
 * `charge_payment_method` charges the record's card (or a named one) for an
 * amount, through the payments ledger: the charge is one `forge_payments` row,
 * and its outcome reaches the application exactly as a checkout's does
 * (`payment.succeeded` / `payment.failed`). A card the bank wants the payer
 * present for (3-D Secure) is not charged; the step says so, and the process
 * sends the payer to pay instead.
 *
 * NEVER IN PRODUCTION THROUGH THE STAND-IN: a stand-in card is no card, and
 * the live app refuses to save or charge one (`PaymentsNotReady`).
 */
import { sql } from "drizzle-orm";
import { db } from "@/db";
import { ADAPTERS, eventSlugs, gatewayFor, gateways, ledgerGet, ledgerInsert, ledgerSet, liveSide, PaymentsNotReady, secretsFor, settle, toMajor } from "./index";

export type MethodStatus = "pending" | "active" | "failed" | "replaced" | "removed";

export interface MethodRow {
  id: string; provider: string; status: MethodStatus; setup_ref: string | null; customer_ref: string | null; method_ref: string | null;
  brand: string | null; last4: string | null; exp_month: number | null; exp_year: number | null;
  entity: string | null; entity_id: string | null; actor_id: string | null; success_url: string | null; cancel_url: string | null;
  metadata: Record<string, unknown>; created_at?: string;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function _rows(res: unknown): any[] {
  return Array.isArray(res) ? res : ((res as { rows?: any[] })?.rows ?? []);
}

/** A saved method by its own id, or by the gateway's checkout it was typed on. */
export async function methodGet(id: string): Promise<MethodRow | null> {
  if (!id) return null;
  const res = UUID.test(id)
    ? await db.execute(sql`SELECT * FROM forge_payment_methods WHERE id = ${id}::uuid LIMIT 1`)
    : await db.execute(sql`SELECT * FROM forge_payment_methods WHERE setup_ref = ${id} LIMIT 1`);
  return (_rows(res)[0] as MethodRow) ?? null;
}

/** The record's card on file: its newest active one. */
export async function methodFor(entity: string, entityId: string): Promise<MethodRow | null> {
  if (!entity || !entityId) return null;
  const res = await db.execute(sql`SELECT * FROM forge_payment_methods WHERE entity = ${entity} AND entity_id = ${entityId}
    AND status = 'active' ORDER BY updated_at DESC LIMIT 1`);
  return (_rows(res)[0] as MethodRow) ?? null;
}

/** The customer the gateway keeps this record's cards under, when it has one there (a card replaced stays with it). */
async function customerOf(provider: string, entity: string | null, entityId: string | null): Promise<string | null> {
  if (!entity || !entityId) return null;
  const res = await db.execute(sql`SELECT customer_ref FROM forge_payment_methods WHERE provider = ${provider} AND entity = ${entity}
    AND entity_id = ${entityId} AND customer_ref IS NOT NULL ORDER BY created_at DESC LIMIT 1`);
  return _rows(res)[0]?.customer_ref ? String(_rows(res)[0].customer_ref) : null;
}

/** What a process may be told of a card: never the gateway's references. */
export function shown(row: MethodRow): Record<string, unknown> {
  return { methodId: row.id, status: row.status, provider: row.provider, brand: row.brand, last4: row.last4,
    expMonth: row.exp_month, expYear: row.exp_year, entity: row.entity, entityId: row.entity_id };
}

export interface StartSave {
  entity: string | null; entityId: string | null; actorId: string | null;
  customerEmail?: string; customerName?: string; currency?: string; country?: string | null; provider?: string;
  origin: string; successUrl: string; cancelUrl: string;
}

/** Open the page where the payer types the card. */
export async function startSave(input: StartSave): Promise<{ url: string; methodId: string; provider: string; live: boolean; notice?: string }> {
  // THE GATEWAY THAT KEEPS CARDS: a gateway that cannot (Tamara, PayPal, Razorpay here) is never the one asked.
  const chosen = await gatewayFor({ currency: input.currency, country: input.country, ...(input.provider ? { provider: input.provider } : {}) });
  let { adapter, secrets, live, notice } = chosen;
  if (live && !adapter.methods) {
    const keeper = gateways().find((g) => ADAPTERS[g.provider]?.methods);
    const keys = keeper ? await secretsFor(keeper.provider) : null;
    if (keeper && keys) { adapter = ADAPTERS[keeper.provider]; secrets = keys; }
    else throw new Error(`${chosen.gateway?.label ?? adapter.provider} cannot keep a card to charge later; connect Stripe for saved cards.`);
  }
  if (!adapter.methods) throw new Error(`${adapter.provider} cannot keep a card to charge later.`);
  const customerRef = await customerOf(adapter.provider, input.entity, input.entityId);
  const res = await db.execute(sql`
    INSERT INTO forge_payment_methods (provider, status, customer_ref, entity, entity_id, actor_id, success_url, cancel_url, metadata)
    VALUES (${adapter.provider}, 'pending', ${customerRef}, ${input.entity}, ${input.entityId}, ${input.actorId},
            ${input.successUrl}, ${input.cancelUrl}, '{}'::jsonb)
    RETURNING id`);
  const methodId = String(_rows(res)[0]?.id);
  const base = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/$/, "");
  const back = `${input.origin}${base}/api/pay/method-return?method=${methodId}`;
  const out = await adapter.methods.start({ methodId, customerRef, customerEmail: input.customerEmail, customerName: input.customerName,
    successUrl: back, cancelUrl: `${back}&cancelled=1`,
    metadata: { methodId, ...(input.entity ? { entity: input.entity } : {}), ...(input.entityId ? { entityId: input.entityId } : {}) } }, secrets, input.origin);
  await db.execute(sql`UPDATE forge_payment_methods SET setup_ref = ${out.providerRef}, customer_ref = COALESCE(${out.customerRef ?? null}, customer_ref),
    updated_at = NOW() WHERE id = ${methodId}::uuid`);
  // The stand-in's words are a payment's; here it is a card, and none is kept.
  const said = notice?.replace(/a stand-in took the (payment|it)[^.;]*/i, "a stand-in stood in for the card page and no card was kept");
  return { url: out.url, methodId, provider: adapter.provider, live, ...(said ? { notice: said } : {}) };
}

/** Tell the application a card was saved (or not), under every payment integration it listens on. */
async function tell(row: MethodRow, what: "payment_method.saved" | "payment_method.failed" | "payment_method.removed"): Promise<boolean> {
  const { emitEventAndProcess } = await import("@/lib/events/bus");
  const slug = gateways().find((g) => g.provider === row.provider)?.integration ?? gateways()[0]?.integration ?? "payments";
  const payload = { ...shown(row), event: what,
    ...(row.actor_id ? { user: { id: row.actor_id }, __actor: { id: String(row.actor_id) } } : {}) };
  let told = true;
  for (const s of eventSlugs(slug)) {
    const got = await emitEventAndProcess(`${s}.${what}`, { entity: row.entity ?? s, entityId: row.entity_id ?? null,
      payload: { ...payload, integration: s }, dedupeKey: `${s}:${what}:${row.id}` });
    if (got === null) told = false;
  }
  return told;
}

/** A card the gateway says it holds: the record's card on file from now; its older one is replaced. */
async function activate(row: MethodRow, card: { methodRef?: string; customerRef?: string; brand?: string; last4?: string; expMonth?: number; expYear?: number }):
  Promise<MethodRow | null> {
  const res = await db.execute(sql`
    UPDATE forge_payment_methods SET status = 'active', method_ref = ${card.methodRef ?? null},
      customer_ref = COALESCE(${card.customerRef ?? null}, customer_ref), brand = ${card.brand ?? null}, last4 = ${card.last4 ?? null},
      exp_month = ${card.expMonth ?? null}, exp_year = ${card.expYear ?? null}, updated_at = NOW()
    WHERE id = ${row.id}::uuid AND status IN ('pending', 'failed') RETURNING *`);
  const now = (_rows(res)[0] as MethodRow) ?? null;
  if (!now) return null;
  if (now.entity && now.entity_id) {
    await db.execute(sql`UPDATE forge_payment_methods SET status = 'replaced', updated_at = NOW()
      WHERE entity = ${now.entity} AND entity_id = ${now.entity_id} AND status = 'active' AND id <> ${now.id}::uuid`);
  }
  return now;
}

/**
 * The payer came back from saving a card (or its event arrived): ask the
 * gateway, and settle the row once. `cancelled`: the payer left the page —
 * still asked, a card saved in another tab is saved.
 */
export async function confirmMethod(id: string, opts: { cancelled?: boolean } = {}): Promise<{ row: MethodRow | null; status: MethodStatus | "unknown"; error?: string }> {
  const row = await methodGet(id);
  if (!row) return { row: null, status: "unknown", error: "no such saved card" };
  if (row.status !== "pending") return { row, status: row.status };
  if (row.provider === "stand_in") {
    if (opts.cancelled) return failMethod(row);
    return { row, status: row.status };
  }
  const adapter = ADAPTERS[row.provider];
  const secrets = await secretsFor(row.provider);
  if (!adapter?.methods || !secrets || !row.setup_ref) return { row, status: row.status, error: "the gateway's keys are not set here" };
  try {
    const found = await adapter.methods.confirm({ providerRef: row.setup_ref, customerRef: row.customer_ref }, secrets);
    if (found.status === "active") {
      const now = await activate(row, found);
      if (now) await tell(now, "payment_method.saved");
      const after = await methodGet(row.id);
      return { row: after, status: after?.status ?? "active" };
    }
    if (found.status === "failed" || opts.cancelled) return failMethod(row, found.status === "failed");
    return { row, status: "pending" };
  } catch (err) {
    console.error(`[payments] confirming saved card ${row.id} with ${row.provider} failed:`, err);
    return { row, status: row.status, error: String((err as Error)?.message ?? err) };
  }
}

/** Left or expired: failed, and the application told — only when THIS call moved it. */
async function failMethod(row: MethodRow, tellIt = true): Promise<{ row: MethodRow | null; status: MethodStatus }> {
  const res = await db.execute(sql`UPDATE forge_payment_methods SET status = 'failed', updated_at = NOW()
    WHERE id = ${row.id}::uuid AND status = 'pending' RETURNING *`);
  const now = (_rows(res)[0] as MethodRow) ?? null;
  if (now && tellIt) await tell(now, "payment_method.failed");
  return { row: now ?? (await methodGet(row.id)), status: "failed" };
}

/**
 * The stand-in's page: "Card saved" keeps a test card that pays, "Saved —
 * will be declined" one that every charge is refused on, "Failed" none.
 * Never on the live side (its route refuses before this).
 */
export async function standInSave(id: string, outcome: "saved" | "declines" | "failed"): Promise<MethodRow | null> {
  const row = await methodGet(id);
  if (!row || row.provider !== "stand_in") return null;
  if (outcome === "failed") return (await failMethod(row)).row;
  const year = new Date().getUTCFullYear() + 3;
  // The stand-in's charge reads the card's reference: one saved to decline says so in it.
  const now = await activate(row, { methodRef: `standin_pm_${outcome === "declines" ? "declines_" : ""}${row.id}`, customerRef: `standin_cus_${row.entity_id ?? row.id}`,
    brand: "test card", last4: outcome === "declines" ? "0002" : "4242", expMonth: 12, expYear: year });
  if (now) await tell(now, "payment_method.saved");
  return now ?? (await methodGet(id));
}

export interface Charge {
  methodId?: string; entity?: string | null; entityId?: string | null;
  amountMinor: number; currency: string; description?: string | null;
  /** The record the money is for (an invoice), when it is not the card's own record. */
  forEntity?: string | null; forId?: string | null;
  actorId?: string | null; workflowId?: string;
  /** A retried step names the same key, and is charged once. */
  key?: string;
}

export interface Charged {
  status: "succeeded" | "pending" | "failed" | "needs_payer" | "no_method";
  charged: boolean; paymentId?: string; methodId?: string; amount?: number; currency?: string; provider?: string;
  reason?: string; code?: string; last4?: string | null; brand?: string | null;
}

/** Charge a saved card with the payer away, through the ledger; its outcome is told as a checkout's is. */
export async function chargeMethod(input: Charge): Promise<Charged> {
  const method = input.methodId ? await methodGet(input.methodId)
    : await methodFor(String(input.entity ?? ""), String(input.entityId ?? ""));
  if (!method || method.status !== "active" || !method.method_ref) {
    return { status: "no_method", charged: false, reason: method ? `That card is ${method.status}, not on file.` : "There is no card on file." };
  }
  if (method.provider === "stand_in" && liveSide()) throw new PaymentsNotReady("a card saved through the stand-in cannot be charged");
  const adapter = ADAPTERS[method.provider];
  if (!adapter?.methods) throw new Error(`${method.provider} cannot charge a saved card`);
  const secrets = method.provider === "stand_in" ? { secret: "" } : await secretsFor(method.provider);
  if (!secrets) {
    if (liveSide()) throw new PaymentsNotReady(`${method.provider}'s live keys are not set`);
    throw new Error(`${method.provider}'s keys are not set where this copy runs, so the saved card cannot be charged here`);
  }
  // ONE CHARGE PER KEY: a retried step finds the payment it already made.
  if (input.key) {
    const res = await db.execute(sql`SELECT id FROM forge_payments WHERE metadata->>'chargeKey' = ${input.key} LIMIT 1`);
    const had = _rows(res)[0]?.id ? await ledgerGet(String(_rows(res)[0].id)) : null;
    if (had) {
      return { status: had.status === "succeeded" ? "succeeded" : had.status === "pending" ? "pending" : "failed", charged: had.status === "succeeded",
        paymentId: had.id, methodId: method.id, amount: toMajor(Number(had.amount_minor), had.currency), currency: had.currency, provider: had.provider,
        brand: method.brand, last4: method.last4 };
    }
  }
  const paymentId = await ledgerInsert({ provider: method.provider, provider_ref: null, amount_minor: input.amountMinor, currency: input.currency,
    entity: input.forEntity ?? method.entity, entity_id: input.forId ?? method.entity_id, actor_id: input.actorId ?? null,
    description: input.description ?? null, success_url: null, cancel_url: null,
    metadata: { workflow: input.workflowId ?? "", method: method.id, offSession: true, ...(input.key ? { chargeKey: input.key } : {}) } });
  const out = await adapter.methods.charge({ paymentId, customerRef: String(method.customer_ref ?? ""), methodRef: method.method_ref,
    amountMinor: input.amountMinor, currency: input.currency, description: input.description ?? undefined,
    metadata: { paymentId, method: method.id }, idempotencyKey: `charge-${paymentId}` }, secrets);
  if (out.providerRef) await ledgerSet(paymentId, { provider_ref: out.providerRef, metadata: { paymentIntent: out.providerRef } });
  if (out.status === "failed" || out.status === "needs_payer") {
    await ledgerSet(paymentId, { metadata: { declined: out.reason ?? "", code: out.code ?? "" } });
  }
  const slug = gateways().find((g) => g.provider === method.provider)?.integration ?? gateways()[0]?.integration ?? "payments";
  if (out.status !== "pending") {
    await settle(slug, { type: out.status === "succeeded" ? "payment.succeeded" : "payment.failed", providerRef: String(out.providerRef ?? paymentId),
      paymentId, ...(out.status === "succeeded" ? { amountMinor: input.amountMinor, currency: input.currency } : {}), metadata: {} });
  }
  return { status: out.status, charged: out.status === "succeeded", paymentId, methodId: method.id, amount: toMajor(input.amountMinor, input.currency),
    currency: input.currency, provider: method.provider, brand: method.brand, last4: method.last4,
    ...(out.reason ? { reason: out.reason } : {}), ...(out.code ? { code: out.code } : {}) };
}

/** Forget a card: the gateway lets go of it, and the record has no card on file. */
export async function removeMethod(input: { methodId?: string; entity?: string | null; entityId?: string | null }): Promise<{ removed: boolean; methodId?: string }> {
  const method = input.methodId ? await methodGet(input.methodId) : await methodFor(String(input.entity ?? ""), String(input.entityId ?? ""));
  if (!method || method.status === "removed") return { removed: false };
  if (method.provider !== "stand_in" && method.method_ref) {
    const adapter = ADAPTERS[method.provider];
    const secrets = await secretsFor(method.provider);
    if (adapter?.methods?.detach && secrets) await adapter.methods.detach(method.method_ref, secrets);
  }
  const res = await db.execute(sql`UPDATE forge_payment_methods SET status = 'removed', updated_at = NOW()
    WHERE id = ${method.id}::uuid AND status <> 'removed' RETURNING *`);
  const now = (_rows(res)[0] as MethodRow) ?? null;
  if (now) await tell(now, "payment_method.removed");
  return { removed: !!now, methodId: method.id };
}
