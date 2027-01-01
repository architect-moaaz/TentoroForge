/**
 * The SHIPPED src/auth.ts — `authorize()` itself, for the password and the
 * sign-in link, and next-auth's `signIn` callback for a company provider —
 * over the shipped sign-in guard and rules, with a role's sign-in rules on.
 * What a security review asked of it (2026-12-08):
 *
 *   - a right password and a stream of guessed codes reach the pause: the
 *     counts are set back only once the second step has passed, and wrong
 *     codes are counted apart from wrong passwords;
 *   - a paused address opens to no sign-in link and no link ticket; a ticket
 *     is spent by the sign-in it finishes;
 *   - every set-up gives a new secret, and only the newest confirms;
 *   - the rules are judged on the role the organisation gives as well as the
 *     row's, the stricter winning;
 *   - a company provider is no way round a required authenticator, unless the
 *     rule says the provider enforces its own;
 *   - a secret the app can no longer open is said as such and counts nothing;
 *   - the password reset checks the code before it says anything of the
 *     account or asks the leak lookup.
 * And the second review (round 3):
 *   - a session carries `mfa` once the authenticator was passed; a role that
 *     requires one, reached later (a switch of organisation in the jwt
 *     refresh, an organisation's address in auth()), is refused to a session
 *     without it; a sign-in is judged on every membership; unreadable
 *     organisations fail closed;
 *   - a burst of codes at once is held to five;
 *   - the set-up's secret and codes come in a body, never in the error;
 *   - a session with no sign-in time does not escape a role's limits;
 *   - the MCP token is minted under the session version.
 */
import { createHash } from "node:crypto";
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const G = globalThis as any;
G.__rows = new Map<string, any>();
G.__invites = [] as any[];
G.__notified = [] as any[];
G.__mailed = [] as any[];
G.__cookies = new Map<string, string>();
G.__orgRole = new Map<string, string>();
G.__fetched = [] as string[];
G.__members = new Map<string, string[]>();
G.__tenancyOn = false;
G.__tenancyThrows = false;
G.__session = null;
G.__at = null;

const DB = `
const T = { users: "users", invites: "forge_invites", notes: "forge_notifications" };
const rowsOf = (t) => t === "forge_invites" ? globalThis.__invites : [...globalThis.__rows.values()];
const match = (row, c) => !c ? true : c.op === "sql" ? String(row.email).toLowerCase() === c.values[1]
  : c.op === "eq" ? String(row[c.col]) === String(c.val) : true;
const tableName = (t) => t?.__name ?? "users";
function q(t, c) { const p = Promise.resolve(rowsOf(tableName(t)).filter((r) => match(r, c)).map((r) => ({ ...r })));
  return { limit: () => Object.assign(p.then((x) => x.slice(0, 1)), { for: () => p.then((x) => x.slice(0, 1)) }) }; }
export const db = {
  select: () => ({ from: (t) => ({ where: (c) => q(t, c) }) }),
  update: (t) => ({ set: (patch) => ({ where: async (c) => {
    for (const r of rowsOf(tableName(t))) if (match(r, c)) { Object.assign(r, patch); if (tableName(t) === "users") globalThis.__rows.set(r.id, r); } } }) }),
  insert: (t) => ({ values: async (v) => { if (tableName(t) === "forge_notifications") globalThis.__notified.push(v); } }),
  transaction: async (fn) => fn(db),
};`;

installHarness({
  stubs: {
    // The permission matrix the projection writes: here, nothing decided.
    "@/lib/permissions": "export const roleOf = (r) => (r == null ? r : String(r)); export const can = () => true; export const canSee = () => true; export const mayRun = () => true;",
    "next-auth": "export const getServerSession = async () => globalThis.__session;",
    "next-auth/jwt": "export const encode = async ({ token }) => JSON.stringify(token);",
    "next-auth/providers/credentials": "export default (o) => ({ ...o, type: 'credentials' });",
    "next-auth/providers/boxyhq-saml": "export default (o) => o;",
    "bcryptjs": "export default { compare: async (pw, h) => h === 'hash:' + pw, hash: async (pw) => 'hash:' + pw };",
    "@/db": DB,
    "@/db/schema/user": "export const users = { __name: 'users', id: 'id', email: 'email', lastSignInAt: 'lastSignInAt', accountType: 'accountType', role: 'role' };",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "@/db/schema/_forge_invites": "export const forgeInvites = { __name: 'forge_invites', tokenHash: 'tokenHash', id: 'id', email: 'email' };",
    "drizzle-orm": `export const eq = (col, val) => ({ op: "eq", col, val }); export const inArray = () => ({}); export const or = () => ({});
      export const sql = (s, ...values) => ({ op: "sql", values });`,
    "@/lib/sign-in-policy": `export const SIGN_IN = { password: true, magicLink: true, sso: [], appName: "Ditans Health",
      passwordRules: { minLength: 8, maxLength: 32, upper: true, lower: false, number: true, symbol: true },
      roleRules: [
        { roles: ["DITANS Support"], authenticator: "required", backupCodes: 10, pauseAlertRoles: ["DITANS Support"], sessionMaxHours: 8, idleMinutes: 30,
          passwordRules: { minLength: 12, maxLength: 128, upper: false, lower: false, number: false, symbol: false, leakCheck: true, notPersonal: true } },
        { roles: ["Recruiter"], authenticator: "optional", backupCodes: 4 },
        { roles: ["Enterprise User"], authenticator: "required", backupCodes: 10, ssoSatisfiesAuthenticator: true },
      ] };`,
    "@/lib/sign-in": `import { createHash } from "node:crypto";
      const E = { id: "entra", name: "Microsoft", kind: "oidc", provider: "entra", domains: [], roleFrom: null, provisioning: "invite_only" };
      export const policy = () => ({ password: true, magicLink: true, sso: [E] });
      export const ssoEntries = () => [E];
      export const connected = () => false;
      export const issuerOf = () => "";
      export const isMicrosoft = (e) => e.provider === "entra" || e.provider === "microsoft";
      export const secretInBody = () => false;
      export const signUpRoleOf = () => null;
      export const digest = (t) => createHash("sha256").update(t, "utf8").digest("hex");
      export const domainAllowed = () => true;
      export const roleFromClaims = () => null;
      export const readSignupIntent = () => ({ as: null, account: {} });
      export const signupIntentCookie = () => "intent";`,
    "@/lib/audit": "export const regulated = () => false;",
    "@/lib/tenancy": `export const NO_ORG = "00000000-0000-0000-0000-000000000000";
      export const resolve = async (u, opts = {}) => { if (globalThis.__tenancyThrows) throw new Error("memberships unreadable");
        // As the real membershipsOf: an unreadable list throws only when asked to be strict.
        if (globalThis.__membersBroken) { if (opts.strict) throw new Error("memberships unreadable"); return { role: u.role, activeOrgId: null, orgRole: null, memberships: [] }; }
        return { role: globalThis.__orgRole.get(u.id) ?? u.role, activeOrgId: globalThis.__orgRole.has(u.id) ? "org-now" : null, orgRole: null,
                 memberships: (globalThis.__members.get(u.id) ?? []).map((role, i) => ({ orgId: "org-" + i, role })) }; };
      export const policy = async () => ({}); export const tenancyOn = () => globalThis.__tenancyOn;
      export const slugFromHost = (h) => String(h ?? "").split(".")[0] || null;
      export const atAddress = async () => globalThis.__at;`,
    "@/lib/account-table": "export const accountTable = null;",
    "@/lib/workflows": `export const registerDefaultActions = () => {};
      export const getActionHandler = (n) => n === "send_email" ? async (c) => { globalThis.__mailed.push(c); return { sent: true }; } : null;`,
    "next/headers": `export const cookies = async () => ({ get: (n) => globalThis.__cookies.has(n) ? { value: globalThis.__cookies.get(n) } : undefined,
        set: (n, v) => globalThis.__cookies.set(n, v), delete: () => {} });
      export const headers = async () => ({ get: (n) => (n === "host" ? "orgb.example.test" : null) });`,
  },
  redirect: {
    "@/lib/session-cookie": new URL("../../app-foundation/src/lib/session-cookie.ts", import.meta.url).pathname,
    "@/lib/sensitive-crypto": new URL("../sensitive-crypto.ts", import.meta.url).pathname,
    "@/lib/authenticator": new URL("../../app-foundation/src/lib/authenticator.ts", import.meta.url).pathname,
    "@/lib/sign-in-rules": new URL("../../app-foundation/src/lib/sign-in-rules.ts", import.meta.url).pathname,
    "@/lib/sign-in-guard": new URL("../../app-foundation/src/lib/sign-in-guard.ts", import.meta.url).pathname,
    "@/lib/password-rules": new URL("../../app-foundation/src/lib/password-rules.ts", import.meta.url).pathname,
    "@/auth": new URL("../../app-foundation/src/auth.ts", import.meta.url).pathname,
  },
});

process.env.NEXTAUTH_SECRET = "this-app";
process.env.SENSITIVE_ENCRYPTION_KEY = Buffer.alloc(32, 7).toString("base64");
const g: any = await import("../../app-foundation/src/lib/sign-in-guard.ts");
const a: any = await import("../../app-foundation/src/lib/authenticator.ts");
const auth: any = await import("../../app-foundation/src/auth.ts");
g.__setStore({
  read: async (id: string) => (G.__rows.has(id) ? { ...G.__rows.get(id) } : null),
  write: async (id: string, patch: any) => { G.__rows.set(id, { ...G.__rows.get(id), ...patch }); },
  update: async (id: string, change: (fresh: any) => any) => {
    if (!G.__rows.has(id)) return null;
    const patch = change({ ...G.__rows.get(id) });
    if (patch) G.__rows.set(id, { ...G.__rows.get(id), ...patch });
    return { ...G.__rows.get(id) };
  },
  inRoles: async (roles: string[]) => [...G.__rows.values()].filter((p: any) => roles.includes(p.accountType)),
});
const [passwordP, magicP] = auth.authOptions.providers;
const P = (id: string) => G.__rows.get(id);
const person = (id: string, accountType: string, extra: any = {}) =>
  G.__rows.set(id, { id, email: `${id}@ditans.test`, password: "hash:right-password-1", accountType, isActive: true,
                     failedSignIns: 0, authenticatorFailures: 0, sessionVersion: 0, signedInDevices: [], ...extra });
/** authorize(), with what it threw said as the refusal the form reads. */
async function tryPassword(email: string, password: string, code?: string) {
  try { const u = await passwordP.authorize({ email, password, ...(code ? { code } : {}) }, { headers: {} }); return u ? { session: u } : { none: true }; }
  catch (e: any) { return e?.name === "SignInRefused" ? JSON.parse(e.message) : { threw: String(e) }; }
}
async function tryMagic(creds: any) {
  try { const u = await magicP.authorize(creds); return u ? { session: u } : { none: true }; }
  catch (e: any) { return e?.name === "SignInRefused" ? JSON.parse(e.message) : { threw: String(e) }; }
}
const route: any = await import("../api-auth-authenticator/route.ts");
/** The set-up an AUTHENTICATOR_ENROL stop points to, fetched as the SDK does (a body). */
const setupOf = async (stop: any) => {
  const res = await route.POST(new Request("http://x/api/auth/authenticator", { method: "POST", body: JSON.stringify({ setup: stop.setup }) }));
  return { status: res.status, ...(await res.json()) };
};
const enrolled = async (id: string) => {
  const e = await g.beginEnrolment(P(id));
  await g.checkAuthenticator(P(id), a.totp(e.secret, Date.now() - 60_000), Date.now() - 60_000, true);
  return e;
};

// ── HIGH 1: a right password and guessed codes reach the pause ──
person("s1", "DITANS Support");
const e1 = await enrolled("s1");
let r: any = await tryPassword("s1@ditans.test", "right-password-1");
eqJson([r.code, r.method], ["TWO_STEP_REQUIRED", "authenticator"], "the password alone asks for the app's code");
for (let i = 1; i <= 3; i++) r = await tryPassword("s1@ditans.test", "right-password-1", i === 2 ? "111111" : "000000");
eqJson([r.code, r.left, P("s1").authenticatorFailures, P("s1").failedSignIns], ["TWO_STEP_WRONG", 2, 3, 0], "three wrong codes after a right password: counted");
r = await tryPassword("s1@ditans.test", "right-password-1");
eqJson(P("s1").authenticatorFailures, 3, "a right password alone does not set the codes' count back");
await tryPassword("s1@ditans.test", "right-password-1", "222222");
r = await tryPassword("s1@ditans.test", "right-password-1", "333333");
ok(r.code === "SIGN_IN_PAUSED" && r.until > Date.now(), "the fifth wrong code pauses the address");
r = await tryPassword("s1@ditans.test", "right-password-1", a.totp(e1.secret, Date.now()));
eqJson(r.code, "SIGN_IN_PAUSED", "paused: even the right password and the right code open nothing");
ok(G.__notified.some((n: any) => n.role === "DITANS Support" && n.message.includes("s1@ditans.test")), "the pause is told to the role");
// Once the pause is over a whole sign-in sets both counts back.
G.__rows.set("s1", { ...P("s1"), signInPausedUntil: null, authenticatorFailures: 2, failedSignIns: 1 });
r = await tryPassword("s1@ditans.test", "right-password-1", a.totp(e1.secret, Date.now() + 30_000));
ok(!!r.session, "after the pause: the password and a fresh code sign in");
eqJson([P("s1").authenticatorFailures, P("s1").failedSignIns], [0, 0], "and only then are the counts set back");

// ── HIGH 2: the sign-in link, paused, and its ticket used once ──
person("s2", "DITANS Support");
const e2 = await enrolled("s2");
const link = (id: string) => { const t = `tok-${id}-${Math.random()}`; G.__invites.push({ id: `inv-${t}`, email: `${id}@ditans.test`,
  tokenHash: createHash("sha256").update(t, "utf8").digest("hex"), purpose: "magic_link", usedAt: null, expiresAt: new Date(Date.now() + 900_000).toISOString() }); return t; };
G.__rows.set("s2", { ...P("s2"), signInPausedUntil: new Date(Date.now() + 600_000) });
const t1 = link("s2");
r = await tryMagic({ token: t1 });
eqJson(r.code, "SIGN_IN_PAUSED", "a paused address opens to no sign-in link");
ok(!G.__invites.find((i: any) => i.email === "s2@ditans.test").usedAt, "and the link is kept for after the pause");
G.__rows.set("s2", { ...P("s2"), signInPausedUntil: null });
r = await tryMagic({ token: t1 });
ok(r.code === "TWO_STEP_REQUIRED" && r.method === "authenticator" && !!r.pending, "unpaused: the link asks for the code, with a ticket");
const ticket = r.pending;
G.__rows.set("s2", { ...P("s2"), signInPausedUntil: new Date(Date.now() + 600_000) });
eqJson((await tryMagic({ pending: ticket, code: a.totp(e2.secret, Date.now()) })).code, "SIGN_IN_PAUSED", "a ticket for a paused address opens nothing");
G.__rows.set("s2", { ...P("s2"), signInPausedUntil: null });
r = await tryMagic({ pending: ticket, code: a.totp(e2.secret, Date.now()) });
ok(!!r.session, "the ticket and the code sign in");
r = await tryMagic({ pending: ticket, code: a.totp(e2.secret, Date.now() + 30_000) });
ok(r.none === true, "the same ticket again, even with a fresh code: nothing (one use)");

// ── MED 3: every set-up gives a new secret; only the newest confirms ──
person("s3", "DITANS Support");
const stop3 = await tryPassword("s3@ditans.test", "right-password-1");
ok(stop3.code === "AUTHENTICATOR_ENROL" && !!stop3.setup && !("secret" in stop3) && !("backupCodes" in stop3) && !("uri" in stop3),
   "the refusal (next-auth's error address) carries a ticket only: no secret, no codes");
const first = await setupOf(stop3);
const second = await setupOf(stop3);
ok(first.status === 200 && /^[A-Z2-7]{32}$/.test(first.secret) && first.backupCodes.length === 10 && first.secret !== second.secret,
   "the set-up comes in a body, a new secret each time");
eqJson((await setupOf({ setup: stop3.setup.replace(/.$/, (c: string) => (c === "a" ? "b" : "a")) })).status, 401, "a forged ticket fetches nothing");
r = await tryPassword("s3@ditans.test", "right-password-1", a.totp(first.secret, Date.now()));
ok(r.code === "TWO_STEP_WRONG" && r.enrolling === true && P("s3").authenticatorOn === false, "the first secret's code does not confirm it");
r = await tryPassword("s3@ditans.test", "right-password-1", a.totp(second.secret, Date.now()));
ok(!!r.session && P("s3").authenticatorOn === true, "the newest one does, and signs in");

// ── MED 4: the organisation's role counts ──
person("r1", "Recruiter");
r = await tryPassword("r1@ditans.test", "right-password-1");
ok(!!r.session, "a recruiter (optional, off): the password signs in");
G.__orgRole.set("r1", "DITANS Support");
r = await tryPassword("r1@ditans.test", "right-password-1");
eqJson(r.code, "AUTHENTICATOR_ENROL", "made staff by their organisation: the staff rule's authenticator is required");
eqJson((await setupOf(r)).backupCodes?.length, 10, "with the staff rule's backup codes");
G.__orgRole.delete("r1");

// ── MED 5: a company provider is no way round ──
const sso = (id: string) => auth.authOptions.callbacks.signIn({ user: { email: `${id}@ditans.test` }, account: { provider: "entra" }, profile: {} });
eqJson(await sso("s1"), "/login?error=UseAuthenticator", "required: refused through the provider, told to use the password and app");
person("c1", "Candidate");
eqJson(await sso("c1"), true, "no rule: the provider signs in as before");
person("e1", "Enterprise User");
eqJson(await sso("e1"), true, "a rule that says its provider enforces a second factor: signed in");
person("r2", "Recruiter");
await enrolled("r2");
eqJson(await sso("r2"), "/login?error=UseAuthenticator", "optional, but turned on: not skipped through the provider either");

// ── LOW 11: a secret the app can no longer open ──
person("s4", "DITANS Support");
await enrolled("s4");
const key = process.env.SENSITIVE_ENCRYPTION_KEY;
process.env.SENSITIVE_ENCRYPTION_KEY = Buffer.alloc(32, 3).toString("base64");
r = await tryPassword("s4@ditans.test", "right-password-1", "123456");
eqJson([r.code, P("s4").authenticatorFailures], ["AUTHENTICATOR_UNREADABLE", 0], "another key: said as needing a reset, and no try counted");
process.env.SENSITIVE_ENCRYPTION_KEY = key;

// ── today's sign-in, for a role no rule names ──
person("c2", "Candidate", { failedSignIns: 3 });
r = await tryPassword("c2@ditans.test", "right-password-1");
ok(!!r.session && P("c2").failedSignIns === 0, "a candidate: the password signs in and the count goes back to nought");
r = await tryPassword("c2@ditans.test", "wrong");
ok(r.none === true && P("c2").failedSignIns === 1, "a wrong password: counted, no session");

// ── LOW 8: the reset says nothing before the code ──
const reset: any = await import("../api-auth-password-reset/route.ts");
const realFetch = globalThis.fetch;
globalThis.fetch = (async (u: string) => { G.__fetched.push(String(u)); return new Response(""); }) as any;
const put = async (body: any) => { const res = await reset.PUT(new Request("http://x/api/auth/password-reset", { method: "PUT", body: JSON.stringify(body) }));
  return { status: res.status, body: await res.json() }; };
person("s5", "DITANS Support", { name: "Sam Staff" });
let p = await put({ email: "s5@ditans.test", code: "000000", password: "short" });
eqJson([p.body.error.code, G.__fetched.length], ["WRONG_CODE", 0], "a wrong code: 'not right', no word of the role's rules, no leak lookup");
p = await put({ email: "nobody@ditans.test", code: "000000", password: "short" });
eqJson(p.body.error.code, "WRONG_CODE", "an address with no account: the same answer");
const issued = await g.issueCode(P("s5"), "reset");
p = await put({ email: "s5@ditans.test", code: issued.code, password: "short" });
ok(p.body.error.code === "VALIDATION_ERROR" && /12 characters/.test(p.body.error.message), "the right code: then the role's rules are said");
p = await put({ email: "s5@ditans.test", code: issued.code, password: "Plum-Orchard-Lantern-7" });
ok(p.status === 200 && G.__fetched.length === 1, "the code still held; a good password is set (one leak lookup, by its range)");
globalThis.fetch = realFetch;


// ══ Round 3 ══════════════════════════════════════════════════════════════
const jwt = auth.authOptions.callbacks.jwt;
const sessionCb = auth.authOptions.callbacks.session;
/** A sign-in's token, as next-auth makes it from what authorize() returned. */
const tokenOf = async (u: any) => jwt({ token: {}, user: u });
const refresh = async (token: any, trigger?: string) => {
  try { return { token: await jwt({ token: { ...token }, trigger }) }; } catch (e: any) { return { ended: String(e?.message ?? e) }; }
};

// HIGH 1a — a password-only session never exists for someone who holds a required role anywhere.
person("m1", "Recruiter");
G.__members.set("m1", ["Recruiter", "DITANS Support"]);
r = await tryPassword("m1@ditans.test", "right-password-1");
eqJson(r.code, "AUTHENTICATOR_ENROL", "a recruiter who is staff in another organisation: the authenticator is asked at sign-in");
G.__members.delete("m1");

// HIGH 1b — the organisations cannot be read: no session on a guess.
G.__tenancyThrows = true;
r = await tryPassword("c2@ditans.test", "right-password-1");
eqJson(r.code, "SIGN_IN_UNAVAILABLE", "the memberships unreadable: refused (fail closed), said in words");
G.__tenancyThrows = false;

// HIGH 1c — the jwt refresh: a switch into a role that requires the authenticator ends a session without it.
person("m2", "Recruiter");
const u2 = (await tryPassword("m2@ditans.test", "right-password-1")).session;
ok(!!u2 && u2.mfa !== true, "a recruiter signs in with the password alone");
let t2 = await tokenOf(u2);
ok(t2.mfa !== true, "the token says no authenticator was passed");
G.__tenancyOn = true;
G.__orgRole.set("m2", "DITANS Support");
let rf = await refresh(t2, "update");
ok(/authenticator/.test(rf.ended ?? ""), "switching into staff: the session ENDS (signed in again, with the code)");
G.__orgRole.delete("m2");
rf = await refresh(t2, "update");
ok(!!rf.token && rf.token.role === "Recruiter", "back in the recruiter's organisation: the session holds");
// The same switch for a session that passed the authenticator: allowed.
person("m3", "DITANS Support");
const e3 = await enrolled("m3");
const u3 = (await tryPassword("m3@ditans.test", "right-password-1", a.totp(e3.secret, Date.now()))).session;
const t3 = await tokenOf(u3);
ok(t3.mfa === true && t3.sat > 0, "a staff sign-in that passed the code: the token says so, and when");
G.__orgRole.set("m3", "DITANS Support");
rf = await refresh(t3, "update");
ok(!!rf.token && rf.token.role === "DITANS Support", "a session that passed it keeps a role that requires it");
G.__orgRole.delete("m3");
G.__tenancyOn = false;

// HIGH 1d — an organisation's address: the role it gives is refused to a session without the authenticator.
process.env.FORGE_ORG_DOMAIN = "example.test";
const s2 = await sessionCb({ session: { user: {} }, token: t2 });
G.__session = s2;
G.__at = { activeOrgId: "org-b", role: "DITANS Support", orgRole: "DITANS Support" };
let seen: any = await auth.auth();
ok(seen.user.role === "Recruiter" && seen.user.activeOrgId === "00000000-0000-0000-0000-000000000000" && seen.user.signInNeeded === "authenticator"
   && seen.user.outsideOrg === "orgb", "at staff's organisation's address without the code: acts in no organisation there, told why, role unchanged");
G.__session = await sessionCb({ session: { user: {} }, token: t3 });
seen = await auth.auth();
ok(seen.user.role === "DITANS Support" && seen.user.activeOrgId === "org-b" && !seen.user.signInNeeded, "with the code passed: the address's role is held");
G.__at = { activeOrgId: "org-c", role: "Recruiter", orgRole: "Recruiter" };
G.__session = await sessionCb({ session: { user: {} }, token: t2 });
seen = await auth.auth();
ok(seen.user.role === "Recruiter" && seen.user.activeOrgId === "org-c", "an address whose role asks nothing more: as before");
delete process.env.FORGE_ORG_DOMAIN; G.__session = null; G.__at = null;

// LOW d — a token with no sign-in time does not escape a role's limits.
const old = { ...t3 }; delete old.sat;
rf = await refresh(old);
ok(/time limit/.test(rf.ended ?? ""), "a staff token without `sat`: over, as if expired");
rf = await refresh({ ...t3 });
ok(!!rf.token, "the same token with its sign-in time: held");
rf = await refresh({ ...t3, mfa: undefined });
ok(/authenticator/.test(rf.ended ?? ""), "a staff token that never passed the code (from before the rule): ended");

// MED-HIGH 2 — a burst of wrong codes at once is held to five.
person("b1", "DITANS Support");
const eb = await enrolled("b1");
const wrongCode = a.totp(eb.secret, Date.now()) === "000000" ? "111111" : "000000";
const burst = await Promise.all(Array.from({ length: 12 }, () => tryPassword("b1@ditans.test", "right-password-1", wrongCode)));
const counted = burst.filter((x: any) => x.code === "TWO_STEP_WRONG").length;
ok(counted === 4 && burst.filter((x: any) => x.code === "SIGN_IN_PAUSED").length === 8, `twelve at once: four told "wrong", the fifth paused it, the rest refused as paused (${counted})`);
eqJson((await tryPassword("b1@ditans.test", "right-password-1", a.totp(eb.secret, Date.now()))).code, "SIGN_IN_PAUSED", "the right code after the burst: paused");

// MED-LOW 4 — a code checked against a secret another set-up replaced is STALE, and confirms nothing.
person("st", "DITANS Support");
const sA = await g.beginEnrolment(P("st"));
const readEarly = { ...P("st") };
await g.beginEnrolment(P("st"));
eqJson((await g.checkAuthenticator(readEarly, a.totp(sA.secret, Date.now()), Date.now(), true)).code, "STALE", "the first set-up's code, read before the second: STALE");
eqJson([P("st").authenticatorOn, P("st").authenticatorFailures], [false, 0], "not turned on, nothing counted");

// LOW a — a password reset does not lift a pause the codes caused.
person("pr", "DITANS Support");
const ep = await enrolled("pr");
for (let i = 0; i < 5; i++) await tryPassword("pr@ditans.test", "right-password-1", a.totp(ep.secret, Date.now()) === "000000" ? "111111" : "000000");
ok(!!g.pausedUntil(P("pr")), "five wrong codes: paused");
G.__fetched.length = 0;
globalThis.fetch = (async () => new Response("")) as any;
const issuedPr = await g.issueCode(P("pr"), "reset");
const pr = await reset.PUT(new Request("http://x", { method: "PUT", body: JSON.stringify({ email: "pr@ditans.test", code: issuedPr.code, password: "Plum-Orchard-Lantern-8" }) }));
ok(pr.status === 200 && !!g.pausedUntil(P("pr")) && P("pr").authenticatorFailures === 5, "a new password is set, and the codes' pause stands");
globalThis.fetch = realFetch;

// LOW g / round 4 MED 3 — the MCP token is the session that made it, and ends with it.
const mcp: any = await import("../../app-foundation/src/lib/mcp/session.ts");
G.__rows.set("m3", { ...P("m3"), sessionVersion: 3 });
const madeAt = Date.now() - 60_000;
const minted = await mcp.signIn("m3", { sessionVersion: 3, mfa: true, signedInAt: madeAt });
const tok = JSON.parse(minted.cookie.split("=").slice(1).join("="));
ok(tok.sv === 3 && tok.sat === madeAt && tok.mfa === true, "under the version it was made in, with that session's second factor and sign-in time");
ok(["authenticatorSecret", "authenticatorBackupCodes", "signedInDevices", "password", "sessionVersion"].every((k) => !(k in tok.profile)),
   "no sign-in column rides in it");
rf = await refresh(tok);
ok(!!rf.token, "it is held by the jwt check");
G.__rows.set("m3", { ...P("m3"), sessionVersion: 4 });
eqJson(await mcp.signIn("m3", { sessionVersion: 3, mfa: true, signedInAt: madeAt }), null,
       "a reset or \"sign out everywhere\" (the version moved on): the token no longer works");
const noCode = await mcp.signIn("m3", { sessionVersion: 4, mfa: false, signedInAt: madeAt });
ok(JSON.parse(noCode.cookie.split("=").slice(1).join("=")).mfa === undefined, "made in a session that never passed the code: it carries none");
rf = await refresh(JSON.parse(noCode.cookie.split("=").slice(1).join("=")));
ok(/authenticator/.test(rf.ended ?? ""), "and staff's role is not held with it");
eqJson(await mcp.signIn("m3", { sessionVersion: null, mfa: false, signedInAt: null }), null,
       "an old token (no version kept) for a person whose rule has an authenticator: refused, to be made again");
ok(!!(await mcp.signIn("c2", { sessionVersion: null, mfa: false, signedInAt: null })), "an old token for a person no rule names: works as before");
const tooOld = await mcp.signIn("m3", { sessionVersion: 4, mfa: true, signedInAt: Date.now() - 9 * 3_600_000 });
rf = await refresh(JSON.parse(tooOld.cookie.split("=").slice(1).join("=")));
ok(/time limit/.test(rf.ended ?? ""), "made in a session nine hours old: past staff's eight-hour limit");

// Round 5 — an assistant's idleness is its token's own: from its last use, not the making session's sign-in.
const twoHoursAgo = Date.now() - 2 * 3_600_000;
const lively = await mcp.signIn("m3", { sessionVersion: 4, mfa: true, signedInAt: twoHoursAgo, lastUsedAt: Date.now() - 5 * 60_000 });
const lt = JSON.parse(lively.cookie.split("=").slice(1).join("="));
ok(lt.sat === twoHoursAgo && lt.seen > 0, "the token carries its making sign-in (the time limit) and its last use (idleness)");
rf = await refresh(lt);
ok(!!rf.token, "made two hours ago, last used five minutes ago: held (on any server instance)");
const sleepy = await mcp.signIn("m3", { sessionVersion: 4, mfa: true, signedInAt: twoHoursAgo, lastUsedAt: Date.now() - 40 * 60_000 });
rf = await refresh(JSON.parse(sleepy.cookie.split("=").slice(1).join("=")));
ok(/inactivity/.test(rf.ended ?? ""), "last used forty minutes ago: over staff's thirty idle minutes");
const fresh9 = await mcp.signIn("m3", { sessionVersion: 4, mfa: true, signedInAt: Date.now() - 9 * 3_600_000, lastUsedAt: Date.now() - 60_000 });
rf = await refresh(JSON.parse(fresh9.cookie.split("=").slice(1).join("=")));
ok(/time limit/.test(rf.ended ?? ""), "used a minute ago, but made in a session nine hours old: the time limit still ends it");

// Round 4 LOW 5 — memberships that cannot be read fail closed on the sign-in path (only there).
G.__membersBroken = true;
eqJson((await tryPassword("c2@ditans.test", "right-password-1")).code, "SIGN_IN_UNAVAILABLE", "an unreadable membership list is not read as none");
G.__membersBroken = false;

// Round 4 LOW 6 — the password routes judge every membership's role, as the sign-in does.
person("cm", "Candidate");
G.__members.set("cm", ["Candidate", "DITANS Support"]);
globalThis.fetch = (async () => new Response("")) as any;
const icm = await g.issueCode(P("cm"), "reset");
const pcm = await reset.PUT(new Request("http://x", { method: "PUT", body: JSON.stringify({ email: "cm@ditans.test", code: icm.code, password: "Abcdef1!x" }) }));
const bcm = await pcm.json();
ok(pcm.status === 400 && /12 characters/.test(bcm.error.message), "a candidate who is staff in an organisation: held to staff's twelve characters at reset");
globalThis.fetch = realFetch;
G.__members.delete("cm");

done("a sign-in is held by authorize");
