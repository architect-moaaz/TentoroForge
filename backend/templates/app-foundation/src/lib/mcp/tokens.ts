/**
 * A person's tokens for connecting an assistant to this app.
 *
 * A token stands for the person who made it: an assistant holding it can do
 * what that person can, and nothing else. Only its SHA-256 digest is kept,
 * with the last four characters to tell tokens apart, so a copy of the
 * database lets nobody in. Revoked tokens stay, marked, so the list says what
 * was turned off and when.
 *
 * `_forge_mcp_tokens` is the platform's table, declared in
 * `db/schema/_forge_mcp_tokens.ts` so the schema push keeps it, and made here
 * on first use in the same shape, for a database the push has not reached.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { createHash, randomBytes } from "crypto";
import { sql } from "drizzle-orm";
import { db } from "@/db";

export const PREFIX = "fmcp_";

let ready = false;
async function ensure(): Promise<void> {
  if (ready) return;
  await db.execute(sql.raw(`CREATE TABLE IF NOT EXISTS _forge_mcp_tokens (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id text NOT NULL,
    label text NOT NULL DEFAULT '',
    token_hash text NOT NULL CONSTRAINT _forge_mcp_tokens_token_hash_unique UNIQUE,
    last4 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    revoked_at timestamptz)`));
  // The minting session's version, second factor and sign-in time (the same
  // columns the schema declares, for a database the push has not reached).
  await db.execute(sql.raw(`ALTER TABLE _forge_mcp_tokens
    ADD COLUMN IF NOT EXISTS session_version integer,
    ADD COLUMN IF NOT EXISTS mfa boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS signed_in_at timestamptz`));
  ready = true;
}

/** What the session that made a token was: its session version, whether it
 *  passed the authenticator, when it signed in. */
export type Minted = {
  sessionVersion: number | null; mfa: boolean; signedInAt: number | null;
  /** The token's own last use BEFORE this one (else when it was made): what a
   *  role's idle limit is measured from for an assistant, which has no session
   *  id to keep activity on. */
  lastUsedAt?: number | null;
};

const rowsOf = (res: any): any[] => (res?.rows ?? res ?? []) as any[];
export const digest = (token: string) => createHash("sha256").update(token).digest("hex");

export type TokenRow = { id: string; label: string; last4: string; createdAt: string; lastUsedAt: string | null; revokedAt: string | null };

export async function createToken(userId: string, label: string, minted: Minted = { sessionVersion: null, mfa: false, signedInAt: null }):
  Promise<{ token: string; row: TokenRow }> {
  await ensure();
  const token = PREFIX + randomBytes(32).toString("base64url");
  const at = minted.signedInAt ? new Date(minted.signedInAt).toISOString() : null;
  const res = await db.execute(sql`INSERT INTO _forge_mcp_tokens (user_id, label, token_hash, last4, session_version, mfa, signed_in_at)
    VALUES (${userId}, ${label.slice(0, 80)}, ${digest(token)}, ${token.slice(-4)}, ${minted.sessionVersion}, ${minted.mfa === true}, ${at})
    RETURNING id, label, last4, created_at, last_used_at, revoked_at`);
  return { token, row: shape(rowsOf(res)[0]) };
}

export async function listTokens(userId: string): Promise<TokenRow[]> {
  await ensure();
  const res = await db.execute(sql`SELECT id, label, last4, created_at, last_used_at, revoked_at
    FROM _forge_mcp_tokens WHERE user_id = ${userId} ORDER BY created_at DESC`);
  return rowsOf(res).map(shape);
}

export async function revokeToken(userId: string, id: string): Promise<boolean> {
  await ensure();
  const res = await db.execute(sql`UPDATE _forge_mcp_tokens SET revoked_at = now()
    WHERE id::text = ${id} AND user_id = ${userId} AND revoked_at IS NULL RETURNING id`);
  return rowsOf(res).length > 0;
}

/** The person a token stands for, with what the session that made it was,
 *  or null — and when it was last used. */
export async function personOf(token: string): Promise<({ userId: string } & Minted) | null> {
  if (!token.startsWith(PREFIX)) return null;
  await ensure();
  // The use before this one is read as the row is locked, then this use is kept.
  const res = await db.execute(sql`WITH prev AS (
      SELECT id, COALESCE(last_used_at, created_at) AS previous_use FROM _forge_mcp_tokens
      WHERE token_hash = ${digest(token)} AND revoked_at IS NULL FOR UPDATE)
    UPDATE _forge_mcp_tokens t SET last_used_at = now() FROM prev WHERE t.id = prev.id
    RETURNING t.user_id, t.session_version, t.mfa, t.signed_in_at, prev.previous_use`);
  const r = rowsOf(res)[0];
  if (!r?.user_id) return null;
  const ms = (v: unknown) => (v ? new Date(v as string).getTime() : null);
  return { userId: String(r.user_id), sessionVersion: r.session_version == null ? null : Number(r.session_version),
           mfa: r.mfa === true, signedInAt: ms(r.signed_in_at), lastUsedAt: ms(r.previous_use) };
}

function shape(r: any): TokenRow {
  const iso = (v: unknown) => (v ? new Date(v as string).toISOString() : null);
  return { id: String(r.id), label: String(r.label ?? ""), last4: String(r.last4 ?? ""),
           createdAt: iso(r.created_at) ?? "", lastUsedAt: iso(r.last_used_at), revokedAt: iso(r.revoked_at) };
}
