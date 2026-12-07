/**
 * Tamara: buy now, pay later in Saudi Arabia, the UAE, Kuwait, Bahrain and
 * Oman, through its REST API with plain `fetch` (a Bearer API token; sandbox
 * or live by `TAMARA_ENV`). The payer is approved on Tamara's own page and
 * comes back; the money is the merchant's only once the application has
 * AUTHORISED the approved order and CAPTURED it (`confirm`). What is sold
 * here is delivered at once, so it is captured at once. Each step that was
 * taken already (the webhook first, a second tab) answers 409, and the order
 * is read again: it says where it is.
 *
 * TAMARA SIGNS THE SENDER, NOT THE EVENT: its notification carries a token
 * (HS256, with the merchant's notification token) whose claims hold no part
 * of the body. So a notification is believed only to say "look at order X":
 * the order is read from Tamara with the app's own API token
 * (`namesPayment`), and nothing in the body is taken as what happened.
 *
 * One-time payments only: Tamara holds no subscriptions. Paying later is the
 * payer's choice, so a payer is sent here only when the payment step names
 * Tamara (`askedFor`), or when no other gateway of the app takes the currency.
 *
 * API: https://docs.tamara.co/reference
 */
import crypto from "node:crypto";
import { apiBase, call as http, GatewayError } from "./http";
import { decimals, toMajor, toMinor } from "./units";
import type { PaymentAdapter, PaymentStatus, Secrets } from "./types";

/** The country a Tamara checkout is opened in, by the currency it is paid in. */
export const TAMARA_COUNTRY: Record<string, string> = { SAR: "SA", AED: "AE", KWD: "KW", BHD: "BH", OMR: "OM" };

/** Tamara's mobile numbers: a Gulf code (or a leading 0, or none) and 8–9 digits. */
const PHONE = /^(?:\+?(?:966|971|973|965|968)|0)?\d{8,9}$/;

function base(secrets: Secrets): string {
  return apiBase("tamara", secrets.env);
}

/** The app's minor units as Tamara's `{amount, currency}`: a number, with the currency's own decimals. */
export function money(amountMinor: number, currency: string): { amount: number; currency: string } {
  const c = currency.toUpperCase();
  return { amount: Number(toMajor(amountMinor, c).toFixed(decimals(c))), currency: c };
}

/** Tamara's `{amount, currency}` back to the app's minor units. */
export function minorOf(m: { amount?: number | string; currency?: string } | null | undefined, currency?: string): number | undefined {
  if (m?.amount == null || m.amount === "") return undefined;
  return toMinor(Number(m.amount), String(m.currency ?? currency ?? ""));
}

/** A number as the payer typed it (spaces, dashes, brackets, 00 for +), or null when Tamara would refuse it. */
export function phoneFor(raw: string | undefined | null): string | null {
  let p = String(raw ?? "").replace(/[\s\-().]/g, "");
  if (p.startsWith("00")) p = `+${p.slice(2)}`;
  return PHONE.test(p) ? p : null;
}

/** "Noor Al Amin" → Noor / Al Amin. One word is both: Tamara asks for each. */
export function namesOf(full: string | undefined | null): { first_name: string; last_name: string } | null {
  const words = String(full ?? "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return null;
  return { first_name: words[0].slice(0, 100), last_name: (words.length > 1 ? words.slice(1).join(" ") : words[0]).slice(0, 100) };
}

async function call(method: "GET" | "POST", path: string, secrets: Secrets, json?: unknown): Promise<any> {
  return http("Tamara", `${base(secrets)}${path}`, {
    method, headers: { Authorization: `Bearer ${secrets.secret}` }, ...(json !== undefined ? { json } : {}),
  });
}

/** Tamara's order statuses, in the ledger's words. */
export function statusOf(s: string): PaymentStatus {
  switch (s) {
    case "fully_captured": return "succeeded";
    case "partially_refunded": return "partially_refunded";
    case "fully_refunded": return "refunded";
    case "declined": case "expired": return "failed";
    case "canceled": return "cancelled";
    // new, approved, authorised, partially_captured, updated: not the merchant's money yet.
    default: return "pending";
  }
}

async function order(id: string, secrets: Secrets): Promise<any> {
  return call("GET", `/orders/${encodeURIComponent(id)}`, secrets);
}

/** One step of the order (authorise, capture); taken already, the order is read again. */
async function step(id: string, secrets: Secrets, run: () => Promise<any>): Promise<any> {
  try {
    await run();
  } catch (err) {
    if (!(err instanceof GatewayError) || err.status !== 409) throw err;
  }
  return order(id, secrets);
}

/**
 * An approved order taken the rest of the way: authorised, then captured in
 * full. Returns the order as Tamara holds it afterwards.
 */
async function finish(id: string, o: any, secrets: Secrets): Promise<any> {
  let now = o;
  if (String(now?.status) === "approved") {
    now = await step(id, secrets, () => call("POST", `/orders/${encodeURIComponent(id)}/authorise`, secrets));
  }
  if (String(now?.status) === "authorised") {
    const total = now.total_amount ?? {};
    now = await step(id, secrets, () => call("POST", "/payments/capture", secrets, {
      order_id: id, total_amount: total,
      // Nothing is shipped: what was bought is delivered as it is paid for.
      shipping_info: { shipped_at: new Date().toISOString(), shipping_company: "Delivered online" },
    }));
  }
  return now;
}

function captureOf(o: any): string {
  const caps = o?.transactions?.captures;
  return Array.isArray(caps) && caps[0]?.capture_id ? String(caps[0].capture_id) : "";
}

export const tamaraAdapter: PaymentAdapter = {
  provider: "tamara",
  keys: { secret: "TAMARA_API_TOKEN", webhookSecret: "TAMARA_NOTIFICATION_TOKEN", env: "TAMARA_ENV" },
  askedFor: true,
  confirmsAlone: true,

  async createCheckout(input, secrets) {
    const currency = input.currency.toUpperCase();
    const country = TAMARA_COUNTRY[currency];
    if (!country) throw new Error(`Tamara does not take ${currency}; it takes ${Object.keys(TAMARA_COUNTRY).join(", ")}`);
    const phone = phoneFor(input.customerPhone);
    if (!phone) {
      throw new Error(input.customerPhone
        ? "Tamara takes a Saudi, UAE, Kuwaiti, Bahraini or Omani mobile number; the payer's number is not one"
        : "Tamara needs the payer's mobile number: the payment step's `customerPhone` (or the person's phone) is empty");
    }
    const names = namesOf(input.customerName) ?? namesOf(input.customerEmail?.split("@")[0]);
    if (!names) throw new Error("Tamara needs the payer's name: the payment step's `customerName` (or the person's name) is empty");
    const lines = input.lineItems?.length ? input.lineItems
      : [{ name: input.description || "Payment", amountMinor: input.amountMinor, quantity: 1 }];
    const zero = money(0, currency);
    const body = {
      order_reference_id: input.paymentId,
      order_number: input.paymentId,
      description: (input.description || "Payment").slice(0, 256),
      country_code: country,
      locale: String(input.locale ?? "").toLowerCase().startsWith("ar") ? "ar_SA" : "en_US",
      platform: "Forge",
      is_mobile: false,
      total_amount: money(input.amountMinor, currency),
      shipping_amount: zero,
      tax_amount: zero,
      consumer: { ...names, phone_number: phone, ...(input.customerEmail ? { email: input.customerEmail.slice(0, 128) } : {}) },
      items: lines.map((li, i) => ({
        reference_id: `${input.paymentId}-${i + 1}`, name: li.name.slice(0, 255), sku: `item-${i + 1}`,
        quantity: li.quantity, unit_price: money(li.amountMinor, currency), total_amount: money(li.amountMinor * li.quantity, currency),
      })),
      // Declined, failed or cancelled, the payer comes back through the app,
      // which reads the order from Tamara: never "paid" from the address.
      merchant_url: { success: input.successUrl, failure: input.cancelUrl, cancel: input.cancelUrl },
      risk_assessment: {},
    };
    const out = await call("POST", "/checkout", secrets, body);
    const url = String(out?.checkout_url ?? "");
    if (!url || !out?.order_id) throw new Error("Tamara gave no page to send the payer to");
    return { url, sessionId: String(out.checkout_id ?? out.order_id), providerRef: String(out.order_id) };
  },

  async confirm(row, _params, secrets) {
    const id = String(row.providerRef ?? "");
    if (!id) return { status: "pending" };
    const first = await order(id, secrets);
    // OUR ORDER, before anything is taken: Tamara holds the ledger's id as
    // the order's reference, and another payment's order is never captured.
    if (String(first?.order_reference_id ?? "") !== row.id) {
      throw new Error("the Tamara order belongs to another payment");
    }
    const now = await finish(id, first, secrets);
    const status = statusOf(String(now?.status ?? ""));
    const currency = String(now?.total_amount?.currency ?? row.currency).toUpperCase();
    // Refunded since (in Tamara's portal): it was paid, and the refund is its own news.
    const paid = status === "partially_refunded" || status === "refunded" ? "succeeded" : status;
    const capture = captureOf(now);
    return { status: paid, providerRef: id, amountMinor: minorOf(now?.total_amount, currency), currency,
      metadata: (capture ? { providerPayment: capture } : {}) as Record<string, string> };
  },

  async refund(input, secrets) {
    let total = input.amountMinor != null && input.currency ? money(input.amountMinor, input.currency) : null;
    if (!total) {
      // THE WHOLE IS WHAT IS LEFT: captured less what was refunded already.
      const o = await order(input.providerRef, secrets);
      const currency = String(o?.captured_amount?.currency ?? o?.total_amount?.currency ?? input.currency ?? "").toUpperCase();
      if (input.amountMinor != null && !currency) throw new Error("the currency of the order is unknown; nothing was refunded");
      const left = input.amountMinor ?? ((minorOf(o?.captured_amount, currency) ?? 0) - (minorOf(o?.refunded_amount, currency) ?? 0));
      if (!(left > 0)) throw new Error("nothing of the order is left to refund");
      total = money(left, currency);
    }
    const out = await call("POST", `/payments/simplified-refund/${encodeURIComponent(input.providerRef)}`, secrets, {
      total_amount: total, comment: "Refunded by the merchant",
      ...(input.idempotencyKey ? { merchant_refund_id: input.idempotencyKey.slice(0, 128) } : {}),
    });
    const st = String(out?.status ?? "");
    return { refundId: String(out?.refund_id ?? ""), status: st === "fully_refunded" || st === "partially_refunded" ? "succeeded" : "pending" };
  },

  async retrieve(providerRef, secrets) {
    const o = await order(providerRef, secrets);
    const currency = String(o?.total_amount?.currency ?? "").toUpperCase();
    return { status: statusOf(String(o?.status ?? "")), amountMinor: minorOf(o?.total_amount, currency) ?? 0, currency,
      refundedMinor: minorOf(o?.refunded_amount, currency) ?? 0 };
  },

  verifyWebhook(rawBody, headers, notificationToken) {
    const auth = String(headers.get("authorization") ?? "");
    const token = auth.toLowerCase().startsWith("bearer ") ? auth.slice(7).trim() : "";
    if (!token) return { ok: false, reason: "no token" };
    const parts = token.split(".");
    if (parts.length !== 3) return { ok: false, reason: "the token is not a JWT" };
    let head: any = {}, claims: any = {};
    try {
      head = JSON.parse(Buffer.from(parts[0], "base64url").toString("utf8"));
      claims = JSON.parse(Buffer.from(parts[1], "base64url").toString("utf8"));
    } catch {
      return { ok: false, reason: "the token cannot be read" };
    }
    // HS256 AND NOTHING ELSE: a token that names another algorithm ("none")
    // is never checked by that algorithm's rules.
    if (String(head?.alg) !== "HS256") return { ok: false, reason: "the token is not HS256" };
    const want = crypto.createHmac("sha256", notificationToken).update(`${parts[0]}.${parts[1]}`).digest();
    const got = Buffer.from(parts[2], "base64url");
    if (got.length !== want.length || !crypto.timingSafeEqual(got, want)) return { ok: false, reason: "bad signature" };
    // Five minutes' leeway for clocks; a token past its time is a replay.
    if (claims?.exp != null && Number(claims.exp) * 1000 < Date.now() - 300_000) return { ok: false, reason: "the token has expired" };
    let eventId: string | undefined;
    try {
      const b = JSON.parse(rawBody);
      eventId = b?.order_id ? `${b.order_id}:${b.event_type ?? ""}:${(b.data && !Array.isArray(b.data) && (b.data.refund_id ?? b.data.capture_id ?? b.data.cancel_id)) || ""}` : undefined;
    } catch { /* no id */ }
    return { ok: true, eventId };
  },

  // Nothing in Tamara's body is believed: see `namesPayment`.
  normalizeEvent() {
    return null;
  },

  namesPayment(raw) {
    const ev = raw as any;
    const id = String(ev?.order_id ?? "");
    if (!id) return null;
    if (String(ev?.event_type ?? "") === "order_refunded") {
      const d = ev?.data && !Array.isArray(ev.data) ? ev.data : {};
      return { providerRef: id, refund: { refundId: String(d.refund_id ?? ""), amountMinor: minorOf(d.refunded_amount) } };
    }
    return { providerRef: id };
  },
};
