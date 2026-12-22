/**
 * forge_payment_methods — the cards the application keeps to charge later:
 * one row per card a payer was sent to save, for the record it was saved
 * for (an organisation, a member, a booking). The card itself stays with the
 * gateway; a row holds the gateway's references and only what a person may
 * be shown of it (brand, last four digits, expiry).
 *
 * pending → active (the gateway says it is saved) or failed (the page was
 * left, or expired); active → replaced (a newer card for the same record)
 * or removed. Forge runtime — do not remove.
 */
import { index, integer, jsonb, pgTable, text, timestamp, uuid } from "drizzle-orm/pg-core";

export const forgePaymentMethods = pgTable("forge_payment_methods", {
  id: uuid("id").primaryKey().defaultRandom(),
  provider: text("provider").notNull(),
  // pending | active | failed | replaced | removed
  status: text("status").notNull().default("pending"),
  // The gateway's checkout where the card was typed; its customer; the card.
  setupRef: text("setup_ref"),
  customerRef: text("customer_ref"),
  methodRef: text("method_ref"),
  brand: text("brand"),
  last4: text("last4"),
  expMonth: integer("exp_month"),
  expYear: integer("exp_year"),
  entity: text("entity"),
  entityId: text("entity_id"),
  actorId: text("actor_id"),
  successUrl: text("success_url"),
  cancelUrl: text("cancel_url"),
  metadata: jsonb("metadata").notNull().default({}),
  createdAt: timestamp("created_at").notNull().defaultNow(),
  updatedAt: timestamp("updated_at").notNull().defaultNow(),
}, (t) => ({
  bySetup: index("forge_payment_methods_setup_idx").on(t.setupRef),
  byRecord: index("forge_payment_methods_record_idx").on(t.entity, t.entityId),
}));
