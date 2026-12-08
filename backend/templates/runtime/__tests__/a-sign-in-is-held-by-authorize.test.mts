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
    "next-auth": "export const getServerSession = async () => null;",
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
        { roles: ["DITANS Support"], authenticator: "required", backupCodes: 10, pauseAlertRoles: ["DITANS Support"],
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
      export const digest = (t) => createHash("sha256").update(t, "utf8").digest("hex");
      export const domainAllowed = () => true;
      export const roleFromClaims = () => null;
      export const readSignupIntent = () => ({ as: null, account: {} });
      export const signupIntentCookie = () => "intent";`,
    "@/lib/audit": "export const regulated = () => false;",
    "@/lib/tenancy": `export const resolve = async (u) => ({ role: globalThis.__orgRole.get(u.id) ?? u.role, activeOrgId: null, orgRole: null });
      export const policy = async () => ({}); export const tenancyOn = () => false;`,
    "@/lib/account-table": "export const accountTable = null;",
    "@/lib/workflows": `export const registerDefaultActions = () => {};
      export const getActionHandler = (n) => n === "send_email" ? async (c) => { globalThis.__mailed.push(c); return { sent: true }; } : null;`,
    "next/headers": `export const cookies = async () => ({ get: (n) => globalThis.__cookies.has(n) ? { value: globalThis.__cookies.get(n) } : undefined,
        set: (n, v) => globalThis.__cookies.set(n, v), delete: () => {} });
      export const headers = async () => ({ get: () => null });`,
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
const first = await tryPassword("s3@ditans.test", "right-password-1");
const second = await tryPassword("s3@ditans.test", "right-password-1");
ok(first.code === "AUTHENTICATOR_ENROL" && second.code === "AUTHENTICATOR_ENROL" && first.secret !== second.secret, "asked twice: two secrets");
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
eqJson(r.backupCodes?.length, 10, "with the staff rule's backup codes");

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
p = await put({ email: "s5@ditans.test", code: issued.code, password: "plum orchard lantern river" });
ok(p.status === 200 && G.__fetched.length === 1, "the code still held; a good password is set (one leak lookup, by its range)");
globalThis.fetch = realFetch;

done("a sign-in is held by authorize");
