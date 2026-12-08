/**
 * The person a token stands for, signed in for one call.
 *
 * A tool runs through the same routes a screen uses — the workflow route
 * with its launch gate, the data route with its access table — and those
 * read the person from this app's session cookie. So the MCP route makes the
 * cookie a sign-in would make, for the token's person, valid for a few
 * minutes, and calls the routes with it. Nothing is trusted that a screen
 * would not be trusted with, and no rule needs a second copy here.
 *
 * `refreshedAt: 0` hands the role to the app's own session callback, which
 * reads it again from the database (and the organisation the person acts in)
 * exactly as it does every quarter hour for a browser.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
import { encode } from "next-auth/jwt";
import { eq } from "drizzle-orm";
import { db } from "@/db";
import { users } from "@/db/schema/user";
import { sessionCookieName } from "@/lib/session-cookie";
import { SIGN_IN_COLUMNS } from "@/lib/sign-in-guard";
import { roleRules, ruleFor } from "@/lib/sign-in-rules";
import type { Minted } from "@/lib/mcp/tokens";

const MINUTES = 5;

function profileOf(row: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(row)) {
    // The sign-in's own columns (codes, the authenticator's secret, the sessions) never ride in a token.
    if (["id", "email", "name", "role", "accountType", ...SIGN_IN_COLUMNS].includes(k)) continue;
    if (v === null || ["string", "number", "boolean"].includes(typeof v)) out[k] = v;
    else if (Array.isArray(v) && v.every((x) => ["string", "number"].includes(typeof x))) out[k] = v;  // a list of ids is a scope too
  }
  return out;
}

export type SignedIn = { cookie: string; person: { id: string; role: string; email: string | null; name: string | null } };

/**
 * `minted`: what the session that made the token was. The token holds only
 * while the person's session version is still the one it was made under (a
 * password reset, "sign out everywhere", an account switched off end it), and
 * carries that session's second factor and sign-in time — never fresh ones —
 * so a role's authenticator and time limit hold an assistant as they hold a
 * browser. A token from before these were kept (no version) is refused where
 * the person's rule asks for an authenticator: they make a new one.
 */
export async function signIn(userId: string, minted: Minted = { sessionVersion: null, mfa: false, signedInAt: null }): Promise<SignedIn | null> {
  const [row] = await db.select().from(users).where(eq((users as any).id, userId)).limit(1);
  const user = row as Record<string, any> | undefined;
  if (!user) return null;
  if ("isActive" in user && !user.isActive) return null;
  const current = Number(user.sessionVersion ?? 0);
  if (minted.sessionVersion != null && minted.sessionVersion !== current) return null;
  if (minted.sessionVersion == null && roleRules().length) {
    let judged: Record<string, any> = user;
    try { judged = await (await import("@/lib/sign-in-guard")).withAllRoles(user as any); } catch { return null; }
    const a = ruleFor(judged)?.authenticator;
    if (a === "required" || a === "optional") return null;
  }
  const role = String(user.role || user.accountType || "user");
  const name = user.name || `${user.firstName || ""} ${user.lastName || ""}`.trim() || null;
  const token = {
    sub: String(user.id), id: String(user.id), name, email: user.email ?? null, role,
    accountType: user.accountType ?? null, profile: profileOf(user),
    activeOrgId: user.activeOrgId ?? null, orgRole: null, refreshedAt: 0,
    // LIKE THE SESSION THAT MADE THE TOKEN: under the version it was made in
    // (checked above), with that session's second factor and sign-in time.
    sv: current,
    ...(minted.signedInAt ? { sat: minted.signedInAt } : {}),
    // IDLE IS THE TOKEN'S OWN: measured from its last use before this call
    // (kept on its row), while the time limit counts from the session that made it.
    ...(minted.lastUsedAt ? { seen: minted.lastUsedAt } : {}),
    ...(minted.mfa ? { mfa: true } : {}),
  };
  const jwt = await encode({ token: token as any, secret: process.env.NEXTAUTH_SECRET || "dev-secret", maxAge: MINUTES * 60 });
  return { cookie: `${sessionCookieName()}=${jwt}`, person: { id: String(user.id), role, email: user.email ?? null, name } };
}
