import type { NextAuthOptions } from "next-auth";
import type { Provider } from "next-auth/providers/index";
import { getServerSession } from "next-auth";
import CredentialsProvider from "next-auth/providers/credentials";
import BoxyHQSAMLProvider from "next-auth/providers/boxyhq-saml";
import bcrypt from "bcryptjs";
import { sessionCookies } from "@/lib/session-cookie";
import { db } from "@/db";
import { users } from "@/db/schema/user";
import { eq, sql } from "drizzle-orm";
import { connected, digest, domainAllowed, isMicrosoft, issuerOf, readSignupIntent, roleFromClaims, secretInBody, signUpRoleOf, signupIntentCookie, ssoEntries, policy as signInPolicy, type SsoEntry } from "@/lib/sign-in";
import { SIGN_IN_COLUMNS } from "@/lib/sign-in-guard";
import { beyond, limitsOf, roleRules, ruleFor, sessionOver } from "@/lib/sign-in-rules";

/** Every scalar column of a users row except the credential and what the
 *  session already names — the profile the session carries so a workspace
 *  scope can read its actor column and a page can bind `{{user.<column>}}`. */
function profileOf(row: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(row)) {
    // The sign-in's own columns (codes, the pause, the sessions) never ride in
    // a session: a token is readable by whoever holds it.
    if (["id", "email", "name", "role", "accountType", ...SIGN_IN_COLUMNS].includes(k)) continue;
    if (v === null || ["string", "number", "boolean"].includes(typeof v)) out[k] = v;
    // A LIST OF IDS rides along too — the properties a person is assigned to
    // are an `actorColumn` of their own; left behind, a person of several
    // properties reached none (pah7lhfz, 2026-10-21).
    else if (Array.isArray(v) && v.length <= 200 && v.every((x) => ["string", "number"].includes(typeof x))) out[k] = v;
  }
  return out;
}

/** THE ACCOUNT'S OWN FIELDS, for the session. The person behind a login has a record of their own (a restaurant manager's
 *  `restaurantId`, a driver's `vehicleType`): that is what a workspace scope's `actorColumn` and a row rule's `user.<column>`
 *  read, and the session used to carry only the platform's thin users row, so such a column was never there and everyone
 *  reached no row. The account's scalar columns ride along; the users row wins where both name a column. An application
 *  with no account entity (or whose account IS the users table) adds nothing. */
async function accountProfile(id: string): Promise<Record<string, unknown>> {
  try {
    const table = (await import("@/lib/account-table")).accountTable as any;
    if (!table || table === (users as unknown)) return {};
    const [row] = await db.select().from(table).where(eq(table.id, id)).limit(1);
    return row ? profileOf(row as Record<string, unknown>) : {};
  } catch (err) {
    console.warn("[auth] the account's own fields could not be read:", err);
    return {};
  }
}

/** A sign-in, or a failed one, on the trail when the level is `regulated`. */
async function _signIn(user: any, email: string, ok: boolean, via = "sign-in"): Promise<void> {
  try {
    const audit = await import("@/lib/audit");
    if (!audit.regulated()) return;
    await audit.recordAudit(db, { action: ok ? "login" : "login_failed", entity: "users",
      entityId: user?.id != null ? String(user.id) : null, after: { email },
      actor: user?.id ? { id: String(user.id), role: String(user.role ?? user.accountType ?? ""), kind: "user" } : { kind: "system" },
      via });
  } catch (err) {
    console.warn("[audit] a sign-in could not be recorded:", err);
  }
}

/**
 * THE ROW, MINUS THE CREDENTIAL — what every way in puts in the session.
 * Every scalar column of the users row rides along: an ownership rule's
 * `actorColumn` (homePropertyId, organisationId) is read off it by the data
 * engine, and a page binds `{{user.<column>}}`. Only the password hash stays
 * behind. An explicit role wins; otherwise the account type chosen at signup
 * stands in. IN AN APPLICATION OF SEVERAL ORGANISATIONS the role is the
 * membership's in the organisation the person acts in; a platform role is
 * held everywhere (`resolve` is the plain role elsewhere).
 */
async function sessionUserOf(user: Record<string, any>): Promise<Record<string, any>> {
  const profile = { ...(await accountProfile(String(user.id))), ...profileOf(user) };
  const stored = user.role || user.accountType || "user";
  const tenancy = await import("@/lib/tenancy");
  const inOrg = await tenancy.resolve({ id: String(user.id), role: stored, activeOrgId: user.activeOrgId ?? null });
  return {
    ...profile,
    id: user.id,
    email: user.email,
    name: user.name || `${user.firstName || ""} ${user.lastName || ""}`.trim(),
    role: inOrg.role || stored,
    accountType: user.accountType || null,
    activeOrgId: inOrg.activeOrgId,
    orgRole: inOrg.orgRole,
  };
}

async function userByEmail(email: string): Promise<Record<string, any> | null> {
  // The address is compared without regard to capitals: an account made as "Ana@x.com" signs in as "ana@x.com".
  const [row] = await db.select().from(users).where(sql`lower(${users.email}) = ${String(email).trim().toLowerCase()}`).limit(1);
  return (row as any) ?? null;
}

/**
 * WHAT A SESSION STARTS WITH, every way in alike: the row as the session
 * carries it, plus the session's own id written to the person's row (so it
 * can be listed and signed out from elsewhere) and the session version it
 * was issued under. A row the id could not be written to (the column not
 * there yet) still signs in, as a session from before ids.
 */
async function startSession(user: Record<string, any>, via: string, agent?: unknown, passed?: { mfa?: boolean }): Promise<Record<string, any>> {
  const out = await sessionUserOf(user);
  try {
    const guard = await import("@/lib/sign-in-guard");
    out.sid = await guard.addDevice(user as any, { agent, via });
  } catch (err) {
    console.warn("[auth] the session could not be listed on the person's row:", err);
  }
  out.sv = Number(user.sessionVersion ?? 0);
  // A ROLE'S OWN RULES: when it signed in (what `sessionMaxHours` counts
  // from), the role on the row beside the one the organisation gives (both
  // decide the rules, the stricter winning), and the browser remembered.
  if (roleRules().length) out.baseRole = user.role || user.accountType || null;
  if (ruleFor({ ...user, sessionRole: [out.role, ...[user.sessionRole ?? []].flat()] })) out.sat = Date.now();
  // The authenticator (or a backup code) was passed: a role that requires one may be held.
  if (passed?.mfa) out.mfa = true;
  try {
    const guard = await import("@/lib/sign-in-guard");
    await guard.rememberSignIn({ ...user, sessionRole: out.role } as any);
  } catch (err) {
    console.warn("[auth] the sign-in could not be remembered:", err);
  }
  return out;
}

/**
 * THE ROLE THE SESSION WILL CARRY, beside the row's: in an application of
 * several organisations the membership decides it, and a role's sign-in rules
 * are judged on both (the stricter winning), never on the row alone. Only
 * worked out where the application has role rules.
 */
async function withSessionRole(user: Record<string, any>): Promise<Record<string, any>> {
  if (!roleRules().length) return user;
  const guard = await import("@/lib/sign-in-guard");
  try {
    // EVERY ORGANISATION THE PERSON BELONGS TO: a sign-in is judged by the
    // strictest rule across all their memberships, so no password-only
    // session exists for someone who holds a required role anywhere — a
    // switch of organisation later cannot step round the authenticator.
    return await guard.withAllRoles(user as any);
  } catch (err) {
    // FAIL CLOSED: the roles that decide the rules could not be read, so no
    // session is made on a guess.
    console.warn("[auth] the person's organisations could not be read; sign-in refused for now:", err);
    throw new guard.SignInRefused({ code: "SIGN_IN_UNAVAILABLE" });
  }
}

/**
 * PAST THE PASSWORD OR THE LINK: the authenticator app a role's rule asks for
 * (`signIn.roleRules[].authenticator`) or the person turned on — or, for a
 * password, the emailed two-step code as before. Resolves with `mfa: true`
 * when the authenticator (or a backup code) was passed — the session carries
 * it, and a role that requires one is never held without it. Otherwise throws
 * the refusal the form reads, and no session exists.
 *
 *   - on: a code from the app, or a backup code. Wrong ones are counted apart
 *     from wrong passwords (a right password does not set them back); five in
 *     a row pause the address — counted inside one locked change, so a burst
 *     at once is held to the same five. A secret the app can no longer open
 *     (its key changed) is said as such — a reset is needed — and counts nothing.
 *   - required and not set up: SET IT UP NOW. The refusal carries a ticket
 *     (`setup`) the form fetches the secret and backup codes with, in a body,
 *     never in next-auth's error address; the same form returns with the
 *     first code from the app, which turns it on and signs in.
 *
 * `pending`: after a sign-in link, which is spent, what the next try carries
 * in its place.
 */
async function secondStep(user: Record<string, any>, c: Record<string, unknown>,
                          how: { via: string; cookie?: string; pending?: () => string }): Promise<{ mfa: boolean; emailed?: boolean }> {
  const guard = await import("@/lib/sign-in-guard");
  // PAUSED IS PAUSED, whichever way in and whichever try this is.
  const paused = guard.pausedUntil(user as any);
  if (paused) throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: paused });
  const step = guard.authenticatorStep(user as any);
  const extra = how.pending ? { pending: how.pending() } : {};
  const code = String(c.code ?? "").trim();
  const enrolHere = () => new guard.SignInRefused({ code: "AUTHENTICATOR_ENROL", method: "authenticator",
                                                     setup: guard.pendingTicket(user as any, Date.now(), "setup"), ...extra });
  const refuse = async (check: Exclude<Awaited<ReturnType<typeof guard.checkAuthenticator>>, { ok: true }>, enrolling: boolean): Promise<never> => {
    await _signIn(user, String(user.email), false, "authenticator");
    if (check.code === "UNREADABLE") throw new guard.SignInRefused({ code: "AUTHENTICATOR_UNREADABLE", method: "authenticator" });
    if (check.code === "PAUSED") throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: check.pausedUntil });
    if (check.code === "WRONG_CODE" && check.pausedUntil) throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: check.pausedUntil });
    // A set-up begun again elsewhere: this one's code belongs to an older secret.
    if (check.code === "STALE" && enrolling) throw enrolHere();
    throw new guard.SignInRefused({ code: "TWO_STEP_WRONG", method: "authenticator",
                                    ...(check.code === "WRONG_CODE" ? { left: check.left } : {}),
                                    ...(enrolling ? { enrolling: true } : {}), ...extra });
  };
  if (step === "code") {
    if (!code) throw new guard.SignInRefused({ code: "TWO_STEP_REQUIRED", method: "authenticator", ...extra });
    const check = await guard.checkAuthenticator(user as any, code);
    if (!check.ok) return refuse(check, false);
    return { mfa: true };
  }
  if (step === "enrol") {
    if (code && user.authenticatorSecret && user.authenticatorOn !== true) {
      const check = await guard.checkAuthenticator(user as any, code, Date.now(), true);
      if (check.ok) return { mfa: true };
      return refuse(check, true);
    }
    throw enrolHere();
  }
  if (how.via !== "password") return { mfa: false };
  // TWO-STEP BY EMAIL, the person's own choice.
  if (user.twoStep === true && !guard.trusted(user as any, how.cookie ?? "")) {
    if (!code) {
      const sent = await guard.sendCode(user as any, "sign_in");
      throw new guard.SignInRefused({ code: "TWO_STEP_REQUIRED", sentTo: sent.sentTo,
                                      ...(sent.wait ? { wait: sent.wait } : {}), ...(sent.notice ? { notice: sent.notice } : {}) });
    }
    const check = await guard.checkCode(user as any, "sign_in", code);
    if (!check.ok) {
      await _signIn(user, String(user.email), false, "two-step");
      throw new guard.SignInRefused({
        code: check.code === "EXPIRED" || check.code === "NO_CODE" ? "TWO_STEP_EXPIRED"
          : check.code === "TOO_MANY" ? "TWO_STEP_TOO_MANY" : "TWO_STEP_WRONG",
        sentTo: user.email, ...(check.left != null ? { left: check.left } : {}),
      });
    }
    if (String(c.remember ?? "") === "true") await guard.trustThisBrowser(user as any);
    return { mfa: false, emailed: true };
  }
  return { mfa: false };
}

/**
 * IS THIS APP FOR THEM? Asked once the person is known, before any session
 * (`lib/forge-door.ts`): null when it opens, else the page where they confirm
 * their address or ask to be let in — or "unavailable". `proved`: this way in
 * showed the address is theirs (a link or a code sent to it, their provider).
 */
async function shutTo(user: Record<string, any>, proved: boolean): Promise<string | null> {
  const guard = await import("@/lib/sign-in-guard");
  if (proved) await guard.rememberProved(user as any);
  const { door } = await import("@/lib/forge-door");
  const d = await door(String(user.email), proved || guard.addressProved(user as any));
  if (d.open) return null;
  await _signIn(user, String(user.email), false, "app-access");
  return d.state === "unavailable" ? "unavailable" : `/api/auth/request-access?t=${encodeURIComponent(guard.pendingTicket(user as any, Date.now(), "access"))}`;
}
async function holdUnlessTheirs(user: Record<string, any>, proved: boolean): Promise<void> {
  const at = await shutTo(user, proved);
  if (!at) return;
  const guard = await import("@/lib/sign-in-guard");
  throw new guard.SignInRefused(at === "unavailable" ? { code: "SIGN_IN_UNAVAILABLE" }
    : { code: "APP_ACCESS", at, message: "This app is only for some people in your organisation. Ask an admin to let you in." });
}

/** A header of the request next-auth hands `authorize`, by name. */
function headerOf(req: unknown, name: string): string {
  const h = (req as { headers?: unknown } | undefined)?.headers as any;
  if (!h) return "";
  if (typeof h.get === "function") return String(h.get(name) ?? "");
  return String(h[name] ?? h[name.toLowerCase()] ?? "");
}

/**
 * Email and password: the credential checked against the stored hash — and,
 * past it, the guard (`lib/sign-in-guard.ts`). A paused address opens to no
 * password. A person with two-step on gets a code by email and NO SESSION
 * until the same form comes back with it (`code`); `remember` trusts this
 * browser for thirty days. Each stop is said in the error next-auth hands the
 * form (`refusalOf`), never as a session the UI is trusted to hold back.
 */
const passwordProvider = CredentialsProvider({
  id: "credentials",
  name: "credentials",
  credentials: {
    email: { label: "Email", type: "email" },
    password: { label: "Password", type: "password" },
    code: { label: "Code", type: "text" },
    remember: { label: "Trust this browser", type: "text" },
  },
  async authorize(credentials, req) {
    if (!credentials?.email || !credentials?.password) return null;
    const email = String(credentials.email);
    try {
      const guard = await import("@/lib/sign-in-guard");
      const user = await userByEmail(email);
      if (!user) { await _signIn(null, email, false); return null; }
      const paused = guard.pausedUntil(user as any);
      if (paused) { await _signIn(user, email, false, "sign-in-paused"); throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: paused }); }
      // Only check isActive if the field exists (not all schemas have it)
      if ("isActive" in user && !user.isActive) { await _signIn(user, email, false); return null; }
      const valid = await bcrypt.compare(credentials.password, user.password);
      if (!valid) {
        await _signIn(user, email, false);
        const failed = await guard.passwordFailed(user as any);
        if (failed.pausedUntil) throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: failed.pausedUntil });
        return null;
      }
      // The authenticator a role's rule asks for, else two-step by email
      // (`secondStep`); the counts are set back only once that has passed too.
      const judged = await withSessionRole(user);
      const passed = await secondStep(judged, credentials as Record<string, unknown>, { via: "password", cookie: headerOf(req, "cookie") });
      await guard.passwordPassed(user as any);
      await holdUnlessTheirs(user, passed.emailed === true);
      await _signIn(user, email, true);
      return (await startSession(judged, "password", headerOf(req, "user-agent"), passed)) as any;
    } catch (error) {
      if ((error as Error)?.name === "SignInRefused") throw error;
      console.error("Auth error:", error);
      return null;
    }
  },
});

/**
 * A MAGIC LINK: the token from the link, used once, within its quarter hour.
 * The row it opens was written by `/api/auth/magic` with only the token's
 * digest (`forge_invites`, purpose `magic_link`), so a leaked database hands
 * nobody a way in and a used or expired link opens nothing.
 */
const magicProvider = CredentialsProvider({
  id: "magic",
  name: "magic link",
  credentials: { token: { label: "Token", type: "text" }, pending: { label: "Pending", type: "text" }, code: { label: "Code", type: "text" } },
  async authorize(credentials) {
    const token = String(credentials?.token ?? "");
    const pending = String(credentials?.pending ?? "");
    if (!token && !pending) return null;
    try {
      const guard = await import("@/lib/sign-in-guard");
      // THE SECOND TRY OF A LINK ALREADY SPENT: its ticket stands in for it,
      // and the code the person's rule asks for is still asked.
      if (!token) {
        const user = await guard.pendingPerson(pending);
        if (!user || ("isActive" in user && !user.isActive)) return null;
        const judged = await withSessionRole(user);
        const passed = await secondStep(judged, credentials as Record<string, unknown>, { via: "magic-link", pending: () => pending });
        await guard.passwordPassed(user as any);
        await holdUnlessTheirs(user, true);
        await _signIn(user, String(user.email), true, "magic-link");
        return (await startSession(judged, "magic-link", undefined, passed)) as any;
      }
      const { forgeInvites } = await import("@/db/schema/_forge_invites");
      const [row] = await db.select().from(forgeInvites).where(eq(forgeInvites.tokenHash, digest(token))).limit(1);
      if (!row || String(row.purpose) !== "magic_link" || row.usedAt) return null;
      if (new Date(row.expiresAt as unknown as string).getTime() < Date.now()) return null;
      const user = await userByEmail(String(row.email));
      if (!user) { await _signIn(null, String(row.email), false, "magic-link"); return null; }
      if ("isActive" in user && !user.isActive) { await _signIn(user, String(row.email), false, "magic-link"); return null; }
      // A PAUSED ADDRESS opens to no link either; the link is kept for after.
      const paused = guard.pausedUntil(user as any);
      if (paused) { await _signIn(user, String(row.email), false, "sign-in-paused"); throw new guard.SignInRefused({ code: "SIGN_IN_PAUSED", until: paused }); }
      // ONE-TIME: spent the moment it signs someone in.
      await db.update(forgeInvites).set({ usedAt: new Date() }).where(eq(forgeInvites.id, row.id));
      const judged = await withSessionRole(user);
      const passed = await secondStep(judged, credentials as Record<string, unknown>, { via: "magic-link", pending: () => guard.pendingTicket(user as any) });
      await guard.passwordPassed(user as any);
      await holdUnlessTheirs(user, true);
      await _signIn(user, String(row.email), true, "magic-link");
      return (await startSession(judged, "magic-link", undefined, passed)) as any;
    } catch (error) {
      if ((error as Error)?.name === "SignInRefused") throw error;
      console.error("Magic link error:", error);
      return null;
    }
  },
});

/**
 * AN IDENTITY PROVIDER, by the names the Blueprint declared. OpenID Connect
 * to the provider itself — Entra, Google, Okta or any issuer with discovery
 * — or, for SAML, OpenID Connect to the platform's SAML bridge (BoxyHQ
 * Jackson), which speaks SAML to the enterprise; the application only ever
 * speaks OIDC, so one path proves both. An entry whose names are unset is
 * not offered: the form says it is not connected here.
 */
/**
 * THE CODE EXCHANGED FOR MICROSOFT'S ANY-TENANT SIGN-IN. Asked for `openid`,
 * Microsoft answers with an ID token as well, and the library's plain OAuth
 * path refuses any answer that carries one ("id_token detected"): every
 * "Continue with Microsoft" ended on "You could not be signed in" (DITANS,
 * 2026-12-18). The code is exchanged here instead, with the same state and
 * PKCE checks, and the ID token is set aside — its issuer is the person's own
 * tenant, never the placeholder discovery names — so the person is read from
 * Microsoft's userinfo, as `idToken: false` intends.
 */
export async function anyTenantTokens({ client, params, checks, provider }: {
  client: { grant: (body: Record<string, unknown>) => Promise<Record<string, unknown>> };
  params: Record<string, unknown>;
  checks: { state?: string; code_verifier?: string };
  provider: { callbackUrl: string };
}): Promise<{ tokens: Record<string, unknown> }> {
  if (params.error) throw new Error(`Microsoft refused the sign-in: ${String(params.error_description ?? params.error)}`);
  if (checks.state !== undefined && params.state !== checks.state) throw new Error("The sign-in's state did not match");
  if (!params.code) throw new Error("Microsoft returned no code");
  const tokens = await client.grant({
    grant_type: "authorization_code",
    code: params.code,
    redirect_uri: provider.callbackUrl,
    ...(checks.code_verifier ? { code_verifier: checks.code_verifier } : {}),
  });
  const { id_token: _set_aside, ...rest } = { ...tokens };
  return { tokens: rest };
}

function ssoProvider(e: SsoEntry): Provider | null {
  if (!connected(e)) return null;
  const issuer = issuerOf(e);
  const clientId = String(process.env[e.clientIdKey] ?? "").trim();
  const clientSecret = String(process.env[e.clientSecretKey] ?? "").trim() || "none";
  if (e.kind === "saml") {
    return BoxyHQSAMLProvider({ id: e.id, name: e.name, issuer, clientId, clientSecret });
  }
  // MICROSOFT FOR EVERY ORGANISATION ("Continue with Microsoft"): the
  // `common` / `organizations` / `consumers` issuer publishes a placeholder
  // ("{tenantid}") where each token names its own tenant, so the ID token's
  // issuer can never match; the person is read from Microsoft's userinfo
  // instead. One tenant's own issuer is checked as usual.
  const anyTenant = isMicrosoft(e) && /\/(common|organizations|consumers)(\/|$)/.test(issuer);
  // LINKEDIN takes the client secret in the form body only (by its word, or
  // by its issuer's host for an entry made before it had one), and keeps PKCE
  // for the native apps it has enabled it for: a web app that sent a
  // code_verifier as well had its code refused as "invalid_client (Client
  // authentication failed)" (DITANS, 2026-12-18). The state check stays.
  const inBody = secretInBody(e, issuer);
  return {
    id: e.id,
    name: e.name,
    type: "oauth",
    wellKnown: `${issuer}/.well-known/openid-configuration`,
    issuer,
    clientId,
    clientSecret,
    authorization: { params: { scope: "openid email profile" } },
    idToken: !anyTenant,
    ...(anyTenant ? { userinfo: "https://graph.microsoft.com/oidc/userinfo", token: { request: anyTenantTokens as any } } : {}),
    ...(inBody ? { client: { token_endpoint_auth_method: "client_secret_post" } } : {}),
    checks: inBody ? ["state"] : ["pkce", "state"],
    profile(p: Record<string, any>) {
      return { id: String(p.sub), email: p.email ?? p.preferred_username ?? p.upn ?? null, name: p.name ?? null, claims: p } as any;
    },
  };
}

function providers(): Provider[] {
  const out: Provider[] = [];
  if (signInPolicy().password !== false) out.push(passwordProvider);
  if (signInPolicy().magicLink) out.push(magicProvider);
  for (const e of ssoEntries()) {
    const p = ssoProvider(e);
    if (p) out.push(p);
  }
  return out;
}

/**
 * A PERSON ARRIVING FROM A PROVIDER: admitted when their address's domain is
 * one the entry allows and the application knows them — or, when the entry
 * provisions just in time, made now with the role the claims name. Refused
 * in words otherwise (`/login?error=…`), never silently.
 */
async function admitSso(e: SsoEntry, user: Record<string, any>, claims: Record<string, unknown>): Promise<string | true> {
  const email = String(user.email ?? "").toLowerCase();
  if (!email) return "/login?error=NoEmail";
  if (!domainAllowed(email, e)) { await _signIn(null, email, false, `sso:${e.id}`); return "/login?error=DomainNotAllowed"; }
  let row = await userByEmail(email);
  const claimed = roleFromClaims(claims, e);
  // DOES THE PROVIDER VOUCH FOR THE ADDRESS? One that says it is unverified
  // does not; nor does Microsoft open to every tenant, where whoever runs a
  // tenant writes any address on their own people. They still sign in; an app
  // that is for some only asks them to confirm it.
  const vouched = claims.email_verified !== false && claims.email_verified !== "false"
    && !(isMicrosoft(e) && /\/(common|organizations|consumers)(\/|$)/.test(issuerOf(e)));
  if (!row) {
    // A NEW PERSON WHO CHOSE A KIND OF ACCOUNT ON THE SIGNUP FORM before going
    // out to the provider: that choice (and the fields the form starts them
    // with) came back in this app's own cookie. Without it, everyone a
    // provider brought in held the one signup role (DITANS, 2026-11-16).
    let intent: { as: string | null; account: Record<string, unknown> } = { as: null, account: {} };
    try {
      const { cookies } = await import("next/headers");
      const jar = await cookies();
      intent = readSignupIntent(jar.get(signupIntentCookie())?.value);
      if (intent.as) jar.delete(signupIntentCookie());
    } catch { /* outside a request: no choice was carried */ }
    // A provider that admits only the invited admits nobody new, whatever the
    // form said: an enterprise's own sign-in stays its own.
    if (e.provisioning !== "just_in_time") { await _signIn(null, email, false, `sso:${e.id}`); return "/login?error=NotInvited"; }
    const { SIGNUP_ROLE } = await import("@/lib/account");
    // The groups' role, else the kind of account the person chose, else the
    // role the owner said this provider's new people start with, else signup's.
    const role = claimed || intent.as || signUpRoleOf(e) || SIGNUP_ROLE || undefined;
    const name = String(user.name ?? email.split("@")[0]);
    const { accountValues, writeAccountRow } = await import("@/lib/account-row");
    // Nobody was asked the record's other fields: those a choice can settle start at rest.
    const account = accountValues(intent.account, email, name, role, { unasked: true });
    // A RECORD THAT STILL CANNOT BE MADE MAKES NO LOGIN. A login without its
    // record signed in to pages that answered 403 (DITANS, 2026-12-17); the
    // sign-up form asks what the provider could not say.
    if (account.error) {
      console.warn(`[auth] ${e.id} could not make an account record (${account.error}); sent to sign up`);
      await _signIn(null, email, false, `sso:${e.id}`);
      return "/login?error=AccountIncomplete";
    }
    row = await (db as any).transaction(async (tx: any) => {
      const [created] = await tx.insert(users).values({
        email,
        // A credential nobody holds: this person signs in through the provider.
        password: await bcrypt.hash(`sso:${e.id}:${Date.now()}:${Math.random()}`, 10),
        ...("name" in (users as any) ? { name } : {}),
        ...("firstName" in (users as any) ? { firstName: name.split(" ")[0], lastName: name.split(" ").slice(1).join(" ") || "" } : {}),
        ...("role" in (users as any) && role ? { role } : {}),
        ...("accountType" in (users as any) && role ? { accountType: role } : {}),
        ...("isActive" in (users as any) ? { isActive: true } : {}),
        // The provider proved the address: there is no code to wait for.
        ...("emailVerification" in (users as any) ? { emailVerification: vouched ? (await import("@/lib/sign-in-guard")).provedMark(email) : "verified" } : {}),
      } as any).returning();
      await writeAccountRow(tx, created.id, account.values);
      return created;
    }) as any;
  } else if (claimed && "role" in row && row.role !== claimed) {
    // THE PROVIDER'S GROUPS DECIDE THE ROLE on every sign-in: a person moved
    // between groups holds the new role next time, with nobody re-roling them here.
    await db.update(users).set({ role: claimed } as any).where(eq(users.id, row.id));
    row = { ...row, role: claimed };
  }
  if (!row) return "/login?error=AccessDenied";
  if ("isActive" in row && !row.isActive) { await _signIn(row, email, false, `sso:${e.id}`); return "/login?error=AccessDenied"; }
  // AN AUTHENTICATOR IS NOT SKIPPED BY GOING ROUND IT: a person whose rule
  // requires one (or who turned theirs on) signs in with the password and the
  // app's code — unless the rule says this application's identity providers
  // enforce a second factor of their own (`ssoSatisfiesAuthenticator`).
  // A person with no password of their own (made here by the provider) is told
  // how to get one — "Forgot password" or an invite — not left at a dead end.
  let judged: Record<string, any> = row;
  let mfa = false;
  if (roleRules().length || row.authenticatorOn === true) {
    try { judged = await withSessionRole(row); } catch { return "/login?error=SignInUnavailable"; }
    const rule = ruleFor(judged);
    const asks = rule?.authenticator === "required" || (row.authenticatorOn === true && !!row.authenticatorSecret);
    if (asks && !rule?.ssoSatisfiesAuthenticator) {
      await _signIn(row, email, false, `sso:${e.id}`);
      return "/login?error=UseAuthenticator";
    }
    // The provider enforces its own second factor (the rule says so): it stands in.
    mfa = asks;
  }
  const shut = await shutTo(row, vouched);
  if (shut) return shut === "unavailable" ? "/login?error=SignInUnavailable" : shut;
  await _signIn(row, email, true, `sso:${e.id}`);
  // The same object next-auth hands to `jwt`: what the session carries is
  // decided here, for every way in alike.
  Object.assign(user, await startSession(judged, `sso:${e.id}`, undefined, { mfa }));
  return true;
}

/**
 * IS THIS SESSION STILL HELD? Asked of every session read past sign-in, and
 * answered from the person's row at most every thirty seconds per session
 * (one read by primary key), so "sign out other devices" takes effect within
 * half a minute without a query on every request.
 */
const held = new Map<string, { ok: boolean; at: number }>();
const HELD_FOR_MS = 30_000;
async function stillHeld(token: { id: string; sid?: string | null; sv?: number }): Promise<boolean> {
  const key = `${token.id}:${token.sid ?? `v${token.sv ?? 0}`}`;
  const known = held.get(key);
  if (known && Date.now() - known.at < HELD_FOR_MS) return known.ok;
  let ok = true;
  try {
    const guard = await import("@/lib/sign-in-guard");
    ok = guard.stillSignedIn(await guard.readPerson(String(token.id)), token);
  } catch {
    ok = true;   // the row could not be read: a database hiccup signs nobody out
  }
  if (held.size > 5000) held.clear();
  held.set(key, { ok, at: Date.now() });
  return ok;
}

/** Is the app still for the person whose session this is? */
async function stillTheirs(id: string): Promise<boolean> {
  try {
    const { accessKept, door } = await import("@/lib/forge-door");
    if (!accessKept()) return true;
    const guard = await import("@/lib/sign-in-guard");
    const person = await guard.readPerson(id);
    return !person || (await door(person.email, guard.addressProved(person), true)).open;
  } catch {
    return true;   // a database hiccup signs nobody out
  }
}

/**
 * HOW LONG A SESSION LASTS, where the person's rule says (`sessionMaxHours`,
 * `idleMinutes`): over from sign-in after so many hours, and after so long
 * with no request. Activity is any request that reads the session; it is
 * kept per session on the person's row (at most once a minute), so every
 * server instance measures the same idleness. Null while the session holds;
 * "expired" or "idle" when it is over. A person no rule limits: null, unread.
 */
const seenHere = new Map<string, number>();
const seenOnRow = new Map<string, { seenAt: number | null; signedInAt: number | null; at: number }>();
async function sessionLimit(token: { id: string; sid?: string | null; role?: string; accountType?: string | null; baseRole?: string; sat?: number; mfa?: boolean; seen?: number }):
  Promise<"expired" | "idle" | "unverified" | null> {
  const rule = ruleFor([token.role, token.accountType, token.baseRole].filter((r): r is string => typeof r === "string" && !!r));
  const missing = beyond(rule, token);
  if (missing === "authenticator") return "unverified";
  // A session from before its sign-in time was kept (or minted without one)
  // does not slip past the limits: it is over.
  if (missing === "limits") return "expired";
  if (!rule || (!rule.idleMinutes && !rule.sessionMaxHours)) return null;
  const now = Date.now();
  const sid = typeof token.sid === "string" ? token.sid : null;
  const key = `${token.id}:${sid ?? "-"}`;
  let row = seenOnRow.get(key);
  if (sid && (!row || now - row.at > HELD_FOR_MS)) {
    try {
      const guard = await import("@/lib/sign-in-guard");
      const person = await guard.readPerson(String(token.id));
      row = { seenAt: guard.seenAtOf(person, sid), signedInAt: guard.signedInAtOf(person, sid), at: now };
      if (seenOnRow.size > 5000) seenOnRow.clear();
      seenOnRow.set(key, row);
    } catch { /* a database hiccup signs nobody out */ }
  }
  const signedInAt = Number(token.sat ?? 0) || row?.signedInAt || null;
  // `seen`: an assistant's token says when IT was last used (it has no session
  // id to keep activity on); that, alone, is its activity — not this server's
  // memory of the person's other sid-less sessions.
  const ownSeen = Number(token.seen ?? 0);
  const seenAt = ownSeen > 0 ? ownSeen : (Math.max(seenHere.get(key) ?? 0, row?.seenAt ?? 0) || signedInAt);
  const over = sessionOver(rule, { signedInAt, seenAt }, now);
  if (over) return over;
  if (seenHere.size > 5000) seenHere.clear();
  if (!(ownSeen > 0)) seenHere.set(key, now);
  if (rule.idleMinutes && sid && row && now - Number(row.seenAt ?? 0) > 60_000) {
    try {
      const guard = await import("@/lib/sign-in-guard");
      await guard.touch(String(token.id), sid, now);
      row.seenAt = now;
    } catch { /* measured here until the next write */ }
  }
  return null;
}

export const authOptions: NextAuthOptions = {
  providers: providers(),
  session: { strategy: "jwt" },
  pages: { signIn: "/login", error: "/login" },
  events: {
    // Signing out takes the session's id off the person's row.
    async signOut({ token }) {
      const t = token as { id?: unknown; sid?: unknown } | null;
      if (!t?.id || typeof t.sid !== "string") return;
      try {
        const guard = await import("@/lib/sign-in-guard");
        await guard.dropDevice(String(t.id), t.sid);
        held.delete(`${t.id}:${t.sid}`);
      } catch { /* the cookie is cleared either way */ }
    },
  },
  callbacks: {
    // AN ORGANISATION'S OWN ADDRESS IS THIS APP TOO: after signing in at
    // acme.clinicapp.com the person stays there, not on the main address.
    async redirect({ url, baseUrl }) {
      if (url.startsWith("/")) return `${baseUrl}${url}`;
      try {
        const u = new URL(url);
        if (u.origin === baseUrl) return url;
        const base = String(process.env.FORGE_ORG_DOMAIN || "").toLowerCase().replace(/^\*\./, "");
        if (base && u.protocol === "https:" && (u.hostname === base || u.hostname.endsWith(`.${base}`))) return url;
      } catch { /* not a URL: home */ }
      return baseUrl;
    },
    async signIn({ user, account, profile }) {
      const e = account ? ssoEntries().find((x) => x.id === account.provider) : null;
      if (!e) return true;
      try {
        const claims = { ...((profile as Record<string, unknown>) ?? {}), ...(((user as any).claims as Record<string, unknown>) ?? {}) };
        return await admitSso(e, user as Record<string, any>, claims);
      } catch (error) {
        console.error("SSO sign-in error:", error);
        return "/login?error=AccessDenied";
      }
    },
    async jwt({ token, user, trigger }) {
      if (user) {
        token.id = user.id;
        token.role = (user as any).role;
        token.accountType = (user as any).accountType ?? null;
        (token as any).profile = profileOf(user as unknown as Record<string, unknown>);
        (token as any).activeOrgId = (user as any).activeOrgId ?? null;
        (token as any).orgRole = (user as any).orgRole ?? null;
        (token as any).refreshedAt = Date.now();
        (token as any).sid = (user as any).sid ?? null;
        (token as any).sv = Number((user as any).sv ?? 0);
        if ((user as any).sat) (token as any).sat = Number((user as any).sat);
        if ((user as any).baseRole) (token as any).baseRole = String((user as any).baseRole);
        if ((user as any).mfa === true) (token as any).mfa = true;
      } else if (token.id && !(await stillHeld(token as any))) {
        // SIGNED OUT ELSEWHERE: "sign out other devices", a password reset,
        // an account switched off. next-auth answers a throw here with no
        // session and clears the cookie.
        throw new Error("This session was signed out.");
      }
      // A CHANGED MEMBERSHIP REACHES THE SESSION: on `update()` (a switch, a
      // re-role) and every fifteen minutes, the organisation and the role
      // are read again. A token used to be frozen at sign-in.
      const stale = Date.now() - Number((token as any).refreshedAt ?? 0) > 15 * 60_000;
      if (token.id && (trigger === "update" || stale)) {
        // TAKEN OUT OF THE APP SINCE (moved department, access revoked): the
        // session ends at its next refresh. Forge unreachable ends nobody's.
        if (!user && !(await stillTheirs(String(token.id)))) throw new Error("This app is no longer open to this person.");
        try {
          const [row] = await db.select().from(users).where(eq(users.id, String(token.id))).limit(1);
          // WHAT THE PERSON'S ROW SAYS NOW — the properties they were given
          // since signing in reach the session too, tenancy or not.
          if (row) (token as any).profile = { ...(await accountProfile(String(token.id))), ...profileOf(row as Record<string, unknown>), activeOrgId: (token as any).activeOrgId ?? null };
          const tenancy = await import("@/lib/tenancy");
          await tenancy.policy();
          if (tenancy.tenancyOn()) {
            if (row) {
              const stored = (row as any).role || (row as any).accountType || "user";
              const inOrg = await tenancy.resolve({ id: String(row.id), role: stored, activeOrgId: (row as any).activeOrgId ?? null });
              token.role = inOrg.role || stored;
              (token as any).activeOrgId = inOrg.activeOrgId;
              (token as any).orgRole = inOrg.orgRole;
              (token as any).profile = { ...(await accountProfile(String(token.id))), ...profileOf(row as Record<string, unknown>), activeOrgId: inOrg.activeOrgId };
            }
          }
        } catch (err) {
          console.warn("[auth] the session could not be refreshed:", err);
        }
        (token as any).refreshedAt = Date.now();
      }
      // OVER BY THE PERSON'S RULE — judged after any refresh, on the role the
      // session now carries: too long since sign-in, idle too long, or a role
      // (a switch of organisation, a new rule) that requires the authenticator
      // this session never passed. Such a session ENDS; it is signed in again.
      if (!user && token.id) {
        const over = await sessionLimit(token as any);
        if (over) throw new Error(over === "idle" ? "This session was signed out after inactivity."
          : over === "unverified" ? "This role needs the authenticator app: sign in again." : "This session reached its time limit.");
      }
      // WHETHER THE PERSON HOLDS A PLAN, for the rules and pages that ask
      // (`user.subscribed`, `user.plan`): read from the app's own subscriptions
      // at most once a minute — a new subscriber is a member within the minute.
      if (token.id && (user || trigger === "update" || Date.now() - Number((token as any).billingAt ?? 0) > 60_000)) {
        try {
          const billing = await import("@/lib/payments/billing");
          if (billing.subscriptionsOffered()) {
            const row = await billing.current(String(token.id));
            const held = billing.grants(row);
            (token as any).profile = { ...((token as any).profile ?? {}), subscribed: held, plan: held ? row?.plan_id ?? null : null };
          }
        } catch {
          // No subscriptions here (or not yet a table): nothing to say.
        }
        (token as any).billingAt = Date.now();
      }
      return token;
    },
    async session({ session, token }) {
      if (session.user && token) {
        Object.assign(session.user as any, (token as any).profile ?? {});
        (session.user as any).id = token.id;
        (session.user as any).role = token.role;
        (session.user as any).accountType = (token as any).accountType ?? null;
        (session.user as any).activeOrgId = (token as any).activeOrgId ?? null;
        (session.user as any).orgRole = (token as any).orgRole ?? null;
        // Which of the person's sessions this is, so the device list can say "this device".
        (session.user as any).sid = (token as any).sid ?? null;
        // Its limits, for the browser's own timer (`SessionLimits` in the SDK).
        const limits = limitsOf(ruleFor([token.role, (token as any).accountType, (token as any).baseRole].filter(Boolean) as string[]), (token as any).sat);
        if (limits) (session as any).limits = limits;
        // What the session was signed in with, for `auth()`'s check of a role an address gives.
        if ((token as any).mfa === true) (session as any).mfa = true;
        if ((token as any).sat) (session as any).signedInAt = Number((token as any).sat);
      }
      return session;
    },
  },
  secret: process.env.NEXTAUTH_SECRET || "dev-secret",
  // THIS APPLICATION'S OWN COOKIE. Every generated app used next-auth's
  // default name, and a browser sends a cookie for the HOST, not the port —
  // so two apps on localhost overwrite each other's session. The second one
  // then reads a token it cannot decrypt and logs
  // "[next-auth][error][JWT_SESSION_ERROR] decryption operation failed" on
  // every request, while the person is quietly signed out.
  //
  // The name is derived from the secret, which is already this app's alone,
  // so nothing new has to be configured or kept in step.
  // NAMED IN ONE PLACE, because `middleware.ts` has to look for the same
  // name — `withAuth` asks for next-auth's default unless it is told. The
  // sign-in's own cookies (state, PKCE verifier, nonce) are named there too:
  // two apps on one host would otherwise finish each other's sign-in.
  cookies: sessionCookies(),
};

/** The signed-in person, on the server. Every page and route reads through
 *  this — `getServerSession` with this app's own options. AT AN
 *  ORGANISATION'S OWN ADDRESS (`<slug>.<FORGE_ORG_DOMAIN>`) the address
 *  decides the organisation the request acts in (`tenancy.atAddress`). */
export async function auth() {
  const session = await getServerSession(authOptions);
  const user = session?.user as Record<string, any> | undefined;
  if (!user?.id || !process.env.FORGE_ORG_DOMAIN) return session;
  try {
    const tenancy = await import("@/lib/tenancy");
    const { headers } = await import("next/headers");
    const h = await headers();
    const host = h.get("x-forwarded-host") || h.get("host");
    const at = await tenancy.atAddress(user as any, host);
    // THE ROLE AN ADDRESS GIVES MUST BE ONE THIS SESSION MAY HOLD: one whose
    // rule requires the authenticator (or limits the session was not signed in
    // under) is refused — the person acts in no organisation there, as one who
    // does not belong, and is told why (`signInNeeded`); their session and
    // role elsewhere are untouched.
    if (at && at.role && roleRules().length) {
      const s = session as unknown as { mfa?: boolean; signedInAt?: number };
      const missing = beyond(ruleFor([at.role, user.accountType].filter(Boolean) as string[]), { mfa: s?.mfa, sat: s?.signedInAt });
      if (missing) {
        Object.assign(user, { activeOrgId: tenancy.NO_ORG, orgRole: null, outsideOrg: tenancy.slugFromHost(host) ?? "", signInNeeded: missing });
        return session;
      }
    }
    if (at) Object.assign(user, at);
  } catch { /* no request (a job), or no address table yet: the stored organisation */ }
  return session;
}

declare module "next-auth" {
  interface User { id: string; role?: string; accountType?: string | null; activeOrgId?: string | null; orgRole?: string | null; }
  interface Session { user: { id: string; role?: string; accountType?: string | null; activeOrgId?: string | null; orgRole?: string | null; outsideOrg?: string; name?: string | null; email?: string | null; image?: string | null; }; }
}
declare module "next-auth/jwt" {
  interface JWT { id: string; role?: string; accountType?: string | null; activeOrgId?: string | null; orgRole?: string | null; }
}
