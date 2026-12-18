/**
 * THE NEWEST MICROSOFT 365 SIGN-IN, KEPT WHERE THE NEXT INSTANCE FINDS IT.
 *
 * In the signed-in-mailbox mode (`msgraph-mail.ts`), Microsoft hands back a new
 * refresh token every time one is used, and each lives about ninety days from
 * the day it was issued. The one in the app's environment was issued when an
 * administrator signed in on Forge; used alone, mail would stop about ninety
 * days later. A published app runs as many short-lived instances, so neither
 * memory nor the environment outlives a request: the newest token is kept in
 * the application's own database, sealed with the app's key
 * (`SENSITIVE_ENCRYPTION_KEY`), with the time it was issued so an older copy
 * never replaces a newer one, from whichever instance it comes.
 *
 * Never throws: a database that cannot be reached, or an app with no key,
 * leaves the environment's token in use, which is what the app did before.
 */
import { db } from "@/db";
import { sql } from "drizzle-orm";

export type KeptToken = { token: string; issuedAt: number; mailbox: string | null };

function _rows(res: unknown): any[] {
  return Array.isArray(res) ? res : ((res as { rows?: any[] })?.rows ?? []);
}

let _ensured: Promise<void> | null = null;
/** The table, where the schema push has not made it yet (an app published
 *  before it existed). `_forge_mail_tokens.ts` declares it, so a push keeps it. */
function ensure(): Promise<void> {
  if (!_ensured) {
    _ensured = db.execute(sql`
      CREATE TABLE IF NOT EXISTS forge_mail_tokens (
        key text PRIMARY KEY,
        token_encrypted text NOT NULL,
        issued_at timestamptz NOT NULL,
        mailbox text,
        updated_at timestamptz NOT NULL DEFAULT now()
      )`).then(() => undefined).catch((err: unknown) => { _ensured = null; throw err; });
  }
  return _ensured as Promise<void>;
}

/** The token kept under `key`, or null. */
export async function readKept(key: string): Promise<KeptToken | null> {
  try {
    await ensure();
    const row = _rows(await db.execute(sql`
      SELECT token_encrypted, issued_at, mailbox FROM forge_mail_tokens WHERE key = ${key}`))[0];
    if (!row?.token_encrypted) return null;
    const { decryptSensitive } = await import("@/lib/sensitive-crypto");
    const token = await decryptSensitive(String(row.token_encrypted));
    const issuedAt = new Date(row.issued_at).getTime();
    return token ? { token, issuedAt: Number.isFinite(issuedAt) ? issuedAt : 0, mailbox: row.mailbox ?? null } : null;
  } catch (err) {
    console.warn("[msgraph] the kept sign-in could not be read; the environment's is used:", (err as Error)?.message ?? err);
    return null;
  }
}

/** Keep `kept` under `key` unless a newer one is there already. True when kept. */
export async function keep(key: string, kept: KeptToken): Promise<boolean> {
  try {
    const { encryptSensitive } = await import("@/lib/sensitive-crypto");
    const sealed = await encryptSensitive(kept.token);
    await ensure();
    const issued = new Date(kept.issuedAt).toISOString();
    // LAST WRITE WINS, EXCEPT AN OLDER ONE: two instances that refreshed at
    // once both hold working tokens, and either is fine to keep; a slow
    // instance must not put back one older than what is there.
    await db.execute(sql`
      INSERT INTO forge_mail_tokens (key, token_encrypted, issued_at, mailbox, updated_at)
      VALUES (${key}, ${sealed}, ${issued}::timestamptz, ${kept.mailbox}, now())
      ON CONFLICT (key) DO UPDATE SET token_encrypted = EXCLUDED.token_encrypted,
        issued_at = EXCLUDED.issued_at, mailbox = COALESCE(EXCLUDED.mailbox, forge_mail_tokens.mailbox),
        updated_at = now()
      WHERE forge_mail_tokens.issued_at <= EXCLUDED.issued_at`);
    return true;
  } catch (err) {
    console.warn("[msgraph] the new sign-in could not be kept; it is used by this instance only:", (err as Error)?.message ?? err);
    return false;
  }
}
