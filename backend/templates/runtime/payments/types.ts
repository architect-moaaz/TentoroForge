/**
 * What a payment gateway does for the application — the one interface each
 * gateway is written to (Stripe, Razorpay, PayPal, Tamara, and the stand-in). The
 * runtime holds no card data: a payer pays on the gateway's own page or
 * window, and a payment is believed only from the gateway — its signed
 * event, or a server-side read of the payment (`confirm`) — never from the
 * browser.
 */
export type PaymentStatus = "pending" | "succeeded" | "failed" | "refunded" | "partially_refunded" | "cancelled";

export type NormalizedEvent =
  | "payment.succeeded" | "payment.failed" | "refund.succeeded" | "account.updated" | "subscription.updated"
  | "method.saved";

export interface Secrets {
  /** The secret the gateway's API is called with (Stripe secret key, Razorpay key secret, PayPal client secret, Tamara API token). */
  secret: string;
  webhookSecret?: string;
  publishable?: string;
  /** Razorpay's key id; PayPal's client id. */
  keyId?: string;
  /** PayPal, Tamara: "sandbox" or "live". */
  env?: string;
}

export interface LineItem {
  name: string;
  /** Major units. */
  amount: number;
  quantity?: number;
}

export interface CheckoutInput {
  /** The ledger's id for this payment, carried to the provider as metadata. */
  paymentId: string;
  /** Minor units, as the provider wants them. */
  amountMinor: number;
  currency: string;
  description?: string;
  lineItems?: Array<{ name: string; amountMinor: number; quantity: number }>;
  customerEmail?: string;
  /** The payer's name and mobile number: Tamara cannot open a checkout without both. */
  customerName?: string;
  customerPhone?: string;
  /** The language the gateway's page is shown in ("ar", "en"), where it offers one. */
  locale?: string;
  successUrl: string;
  cancelUrl: string;
  metadata: Record<string, string>;
  transfer?: { destinationAccountRef: string; applicationFeePercent?: number };
}

/** What the gateway says a payment is, after the payer came back. */
export interface Confirmed {
  status: PaymentStatus;
  providerRef?: string;
  amountMinor?: number;
  currency?: string;
  /** Ids the gateway gave the money once it moved (a refund needs them). */
  metadata?: Record<string, string>;
}

/** A plan as the gateway needs it: one price, one currency, one interval. */
export interface PlanSpec {
  /** Stable across deploys and unique per price: `<plan>-<interval>-<currency>-<amount>`. */
  key: string;
  planId: string;
  name: string;
  description?: string;
  interval: "day" | "week" | "month" | "year";
  intervalCount: number;
  amountMinor: number;
  currency: string;
  trialDays: number;
}

export type SubscriptionStatus = "incomplete" | "trialing" | "active" | "past_due" | "paused" | "cancelled" | "expired";

/** A subscription as the gateway holds it — the truth the app's own row follows. */
export interface SubSnapshot {
  status: SubscriptionStatus;
  /** ISO time the paid period ends (the next charge), or null when unknown. */
  currentPeriodEnd: string | null;
  cancelAtPeriodEnd: boolean;
  /** The gateway's id for the subscription itself, once it exists. */
  providerRef?: string;
  customerRef?: string;
}

export interface SubscriptionStart {
  /** The app's own id for the subscription row. */
  subscriptionId: string;
  planRef: string;
  plan: PlanSpec;
  customerEmail?: string;
  customerName?: string;
  successUrl: string;
  cancelUrl: string;
  metadata: Record<string, string>;
}

export interface Subscriptions {
  /** Create the plan/price at the gateway; returns its id there. Idempotent per `spec.key` where the gateway allows. */
  ensurePlan(spec: PlanSpec, secrets: Secrets): Promise<string>;
  /** Where the payer goes to authorise it, and the gateway's reference so far. */
  start(input: SubscriptionStart, secrets: Secrets, origin: string): Promise<{ url: string; providerRef: string }>;
  retrieve(providerRef: string, secrets: Secrets): Promise<SubSnapshot>;
  cancel(providerRef: string, atPeriodEnd: boolean, secrets: Secrets): Promise<SubSnapshot>;
  /** Close a checkout the payer never finished, so it cannot be completed later (a second tab). Never throws for one already closed. */
  abandon?(providerRef: string, secrets: Secrets): Promise<void>;
  /** The gateway's own page where the payer manages the subscription, when it has one. */
  manageUrl?(snapshot: { providerRef: string; customerRef?: string | null }, returnUrl: string, secrets: Secrets): Promise<string | null>;
}

/**
 * A CARD KEPT TO BE CHARGED LATER. The payer types the card on the gateway's
 * own page (Stripe Checkout in setup mode) and the gateway keeps it; the app
 * holds only the gateway's references and what a person may be shown of the
 * card (brand, last four digits, expiry). A charge is made with the payer
 * away (`off_session`), and believed from the gateway's answer to that call.
 */
export interface SaveMethodInput {
  /** The app's own id for the saved method (`forge_payment_methods.id`). */
  methodId: string;
  /** The gateway's customer the card is kept under, when the record already has one (a card replaced). */
  customerRef?: string | null;
  customerEmail?: string;
  customerName?: string;
  locale?: string;
  successUrl: string;
  cancelUrl: string;
  metadata: Record<string, string>;
}

/** What the gateway says became of a card the payer was sent to save. */
export interface SavedCard {
  status: "active" | "pending" | "failed";
  methodRef?: string;
  customerRef?: string;
  brand?: string;
  last4?: string;
  expMonth?: number;
  expYear?: number;
}

export interface ChargeInput {
  /** The ledger's id for this payment (`forge_payments.id`). */
  paymentId: string;
  customerRef: string;
  methodRef: string;
  /** Minor units. */
  amountMinor: number;
  currency: string;
  description?: string;
  metadata: Record<string, string>;
  /** The same charge asked twice (a retried step) is made once. */
  idempotencyKey: string;
}

export interface ChargeOutcome {
  /** `needs_payer`: the bank wants the payer there (3-D Secure); nothing was taken. */
  status: "succeeded" | "pending" | "failed" | "needs_payer";
  providerRef?: string;
  /** The gateway's words for a refusal ("Your card was declined."). */
  reason?: string;
  /** The gateway's code for it (`card_declined`, `authentication_required`, …). */
  code?: string;
}

export interface SavedMethods {
  /** Where the payer goes to type the card, and the gateway's reference for that. */
  start(input: SaveMethodInput, secrets: Secrets, origin: string): Promise<{ url: string; providerRef: string; customerRef?: string }>;
  /** Ask the gateway what became of it (the payer came back, or its event arrived). */
  confirm(row: { providerRef: string; customerRef?: string | null }, secrets: Secrets): Promise<SavedCard>;
  charge(input: ChargeInput, secrets: Secrets): Promise<ChargeOutcome>;
  /** Let the gateway forget the card. Never throws for one already gone. */
  detach?(methodRef: string, secrets: Secrets): Promise<void>;
}

export interface Verified { ok: boolean; eventId?: string; timestamp?: number; reason?: string }

export interface Normalized {
  type: NormalizedEvent;
  providerRef: string;
  paymentId?: string;
  /** The app's own subscription id, when the gateway carried it back. */
  subscriptionId?: string;
  amountMinor?: number;
  currency?: string;
  metadata: Record<string, string>;
}

export interface PaymentAdapter {
  provider: string;
  /** Environment variable NAMES. */
  keys: { secret: string; webhookSecret: string; publishable?: string; keyId?: string; env?: string };
  createCheckout(input: CheckoutInput, secrets: Secrets, origin: string): Promise<{ url: string; sessionId: string; providerRef: string }>;
  /** Ask the gateway what became of a payment the payer came back from (`params`: what the return carried). */
  confirm?(row: { id: string; providerRef: string | null; amountMinor: number; currency: string; metadata: Record<string, unknown> },
           params: Record<string, string>, secrets: Secrets): Promise<Confirmed>;
  /** `amountMinor` absent refunds it all; present, that much, in the payment's `currency`. */
  /** `idempotencyKey`: the same refund asked twice (a retried step) is made once. */
  refund(input: { providerRef: string; amountMinor?: number; currency?: string; metadata?: Record<string, unknown>; idempotencyKey?: string }, secrets: Secrets): Promise<{ refundId: string; status: "pending" | "succeeded" | "failed" }>;
  /** `refundedMinor`: how much of it has been refunded so far, where the gateway says. */
  retrieve(providerRef: string, secrets: Secrets): Promise<{ status: PaymentStatus; amountMinor: number; currency: string; refundedMinor?: number }>;
  verifyWebhook(rawBody: string, headers: Headers, webhookSecret: string, secrets?: Secrets): Verified | Promise<Verified>;
  /** `method.saved`: a card-saving checkout finished; `providerRef` is that checkout, `metadata.methodId` the app's row. */
  normalizeEvent(raw: unknown): Normalized | null;
  /**
   * A gateway whose signature vouches for the SENDER but not the body
   * (Tamara signs a token, not the event): its event only names a payment,
   * and what became of it is read from the gateway itself (`confirm`,
   * `retrieve`). Null: an event about nothing this app holds.
   */
  namesPayment?(raw: unknown): { providerRef: string; refund?: { refundId: string; amountMinor?: number } } | null;
  /** Used only when a payment step names it, never chosen for a payer by
   * currency alone: paying later is the payer's choice (Tamara). */
  askedFor?: boolean;
  /** Its `confirm` needs nothing from the payer's return (it reads the
   * gateway by the payment's own reference), so a payment still pending can
   * be asked about again later (`recheckPending`): the payer who approved
   * and never came back is still paid for. */
  confirmsAlone?: boolean;
  subscriptions?: Subscriptions;
  /** Keeps a card to charge later; a gateway without it cannot (the step says so). */
  methods?: SavedMethods;
  connect?: {
    createAccount(input: { reference: string; email?: string }, secrets: Secrets): Promise<{ accountRef: string }>;
    onboardingLink(input: { accountRef: string; returnUrl: string; refreshUrl: string }, secrets: Secrets): Promise<{ url: string }>;
  };
}
