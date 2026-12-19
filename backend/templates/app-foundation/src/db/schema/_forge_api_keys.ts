import { pgTable, uuid, text, timestamp } from "drizzle-orm/pg-core";

/**
 * Keys the platform issues for this app (Forge → the app → API keys), for a
 * caller that is not a signed-in person: another system, a script, an
 * integration. Each key acts as the role it was made for. Only the SHA-256
 * digest is kept, with the last four characters; the platform writes and
 * revokes the rows in this database (one per environment, so a Test key opens
 * Test only). `lib/api-keys.ts` reads them.
 *
 * Declared so the schema push keeps the table. Emitted by the Forge runtime —
 * do not remove.
 */
export const forgeApiKeys = pgTable("_forge_api_keys", {
  id: uuid("id").primaryKey().defaultRandom(),
  label: text("label").notNull().default(""),
  role: text("role").notNull(),
  keyHash: text("key_hash").notNull().unique(),
  last4: text("last4").notNull(),
  createdAt: timestamp("created_at", { withTimezone: true }).notNull().defaultNow(),
  lastUsedAt: timestamp("last_used_at", { withTimezone: true }),
  revokedAt: timestamp("revoked_at", { withTimezone: true }),
});
