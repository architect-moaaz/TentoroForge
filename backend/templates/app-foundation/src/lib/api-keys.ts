/**
 * WHO IS CALLING: a signed-in person, or a key the platform issued.
 *
 * Every data API answers only one of the two. A browser call carries the
 * person's session; any other caller — another system, a script — carries a
 * key made in Forge for this app (`Authorization: Bearer fk_…` or
 * `X-Forge-Key: fk_…`). A key acts as the role it was made for, so every rule
 * that holds for that role holds for it. A call with neither is refused (401);
 * so is a key that is wrong or revoked, even when a session rides beside it.
 *
 * The keys live in this app's own database, `_forge_api_keys` (declared in
 * `db/schema/_forge_api_keys.ts`), digest only. The platform writes and
 * revokes them; nothing here makes one.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { AsyncLocalStorage } from "node:async_hooks";
import { createHash } from "crypto";
import { sql } from "drizzle-orm";
import { db } from "@/db";
import { auth } from "@/auth";

export const PREFIX = "fk_";

/** The session-user shape a key stands in as: its own id, the role it was made for. */
export type KeyUser = { id: string; name: string; email: null; role: string; apiKey: true };

let ready = false;
async function ensure(): Promise<void> {
  if (ready) return;
  await db.execute(sql.raw(`CREATE TABLE IF NOT EXISTS _forge_api_keys (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    label text NOT NULL DEFAULT '',
    role text NOT NULL,
    key_hash text NOT NULL CONSTRAINT _forge_api_keys_key_hash_unique UNIQUE,
    last4 text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz,
    revoked_at timestamptz)`));
  ready = true;
}

const rowsOf = (res: any): any[] => (res?.rows ?? res ?? []) as any[];
export const digest = (key: string) => createHash("sha256").update(key).digest("hex");

/** The key the request presents, if it presents one. */
export function presentedKey(request: Request): string | null {
  const bearer = (request.headers.get("authorization") ?? "").match(/^Bearer\s+(\S+)$/i)?.[1] ?? "";
  if (bearer.startsWith(PREFIX)) return bearer;
  const header = (request.headers.get("x-forge-key") ?? "").trim();
  return header ? header : null;
}

/** The key's caller, or null when it is not a live key of this app. */
export async function keyUser(key: string): Promise<KeyUser | null> {
  if (!key.startsWith(PREFIX) || key.length < 20) return null;
  try {
    await ensure();
    const res = await db.execute(sql`SELECT id, label, role FROM _forge_api_keys
      WHERE key_hash = ${digest(key)} AND revoked_at IS NULL LIMIT 1`);
    const row = rowsOf(res)[0];
    if (!row) return null;
    // When it was last used, at most once a minute — a busy key is not a write per call.
    db.execute(sql`UPDATE _forge_api_keys SET last_used_at = now() WHERE id = ${row.id}
      AND (last_used_at IS NULL OR last_used_at < now() - interval '1 minute')`).catch(() => {});
    return { id: String(row.id), name: String(row.label || "API key"), email: null, role: String(row.role), apiKey: true };
  } catch (err) {
    console.warn("[api-keys] a key could not be checked; refused:", err);
    return null;
  }
}

export type Caller =
  | { user: Record<string, unknown>; via: "session" | "key" }
  | { user: null; via: "none" | "bad-key" };

/** The person or key behind the request. */
export async function callerOf(request: Request): Promise<Caller> {
  const key = presentedKey(request);
  if (key) {
    const user = await keyUser(key);
    return user ? { user, via: "key" } : { user: null, via: "bad-key" };
  }
  const session = await auth().catch(() => null);
  const user = session?.user as Record<string, unknown> | undefined;
  return user?.id ? { user, via: "session" } : { user: null, via: "none" };
}

/** The 401 for a caller who is neither. */
export function unauthorised(caller: Caller): Response {
  const message = caller.via === "bad-key"
    ? "This API key is not valid for this app, or it was revoked."
    : "Sign in, or call with an API key issued for this app.";
  return Response.json({ error: { code: "UNAUTHORIZED", message } },
    { status: 401, headers: { "WWW-Authenticate": 'Bearer realm="api"' } });
}

// A KEY'S CALL READS AS THE KEY ALL THE WAY DOWN. The server SDK (`@/sdk/server`)
// asks who is signed in through `actingUser()`; inside `asCaller` that is the
// key, so a route that calls the SDK scopes its reads to the key's role exactly
// as it would a person's.
const scope = new AsyncLocalStorage<Record<string, unknown>>();

export function asCaller<T>(user: Record<string, unknown>, fn: () => T): T {
  return scope.run(user, fn);
}

/** The user the current request acts as: the key inside `asCaller`, else the session's. */
export async function actingUser(): Promise<Record<string, unknown> | undefined> {
  const held = scope.getStore();
  if (held) return held;
  try {
    return (await auth())?.user as Record<string, unknown> | undefined;
  } catch {
    return undefined;
  }
}
