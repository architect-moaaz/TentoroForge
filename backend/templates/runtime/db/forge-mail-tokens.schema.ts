import { pgTable, text, timestamp } from "drizzle-orm/pg-core";

/**
 * The newest Microsoft 365 sign-in a signed-in-mailbox app has been given
 * (`workflows/msgraph-token-store.ts`). Microsoft issues a new refresh token at
 * every use, each good for about ninety days; kept here, sealed with the app's
 * key, the next instance uses the newest instead of the one the environment
 * was published with. `issued_at` decides between copies. Emitted by the Forge
 * runtime — do not remove.
 */
export const forgeMailTokens = pgTable("forge_mail_tokens", {
  key: text("key").primaryKey(),
  tokenEncrypted: text("token_encrypted").notNull(),
  issuedAt: timestamp("issued_at", { withTimezone: true }).notNull(),
  mailbox: text("mailbox"),
  updatedAt: timestamp("updated_at", { withTimezone: true }).notNull().defaultNow(),
});
