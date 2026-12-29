/**
 * The SHIPPED src/auth.ts, lib/forge-door.ts and /api/auth/request-access: an
 * app that is for some of the organisation opens to them, and sends the rest
 * to ask. Forge is a stand-in here, answering as `routers/app_access.py` does.
 */
import { createHash } from "node:crypto";
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const G = globalThis as any;
G.__rows = new Map<string, any>();
G.__invites = [] as any[];
G.__notified = [] as any[];
G.__mailed = [] as any[];
G.__mailOff = false;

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

const lib = (p: string) => new URL("../../app-foundation/src/" + p, import.meta.url).pathname;
installHarness({
  stubs: {
    "next-auth": "export const getServerSession = async () => null;",
    "next-auth/providers/credentials": "export default (o) => ({ ...o, type: 'credentials' });",
    "next-auth/providers/boxyhq-saml": "export default (o) => o;",
    "bcryptjs": "export default { compare: async (pw, h) => h === 'hash:' + pw, hash: async (pw) => 'hash:' + pw };",
    "@/db": DB,
    "@/db/schema/user": "export const users = { __name: 'users', id: 'id', email: 'email', emailVerification: 'emailVerification', lastSignInAt: 'lastSignInAt', role: 'role' };",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "@/db/schema/_forge_invites": "export const forgeInvites = { __name: 'forge_invites', tokenHash: 'tokenHash', id: 'id', email: 'email' };",
    "drizzle-orm": `export const eq = (col, val) => ({ op: "eq", col, val }); export const inArray = () => ({}); export const or = () => ({});
      export const sql = (s, ...values) => ({ op: "sql", values });`,
    "@/lib/sign-in-policy": `export const SIGN_IN = { password: true, magicLink: true, sso: [], appName: "HR <Portal>", roleRules: [] };`,
    "@/lib/sign-in": `import { createHash } from "node:crypto";
      const base = { kind: "oidc", domains: [], roleFrom: null, provisioning: "just_in_time" };
      const E = [{ ...base, id: "okta", name: "Okta", provider: "okta" }, { ...base, id: "ms", name: "Microsoft", provider: "microsoft" }];
      export const policy = () => ({ password: true, magicLink: true, sso: E });
      export const ssoEntries = () => E; export const connected = () => false;
      export const issuerOf = (e) => e.id === "ms" ? "https://login.microsoftonline.com/common/v2.0" : "https://acme.okta.com";
      export const isMicrosoft = (e) => e.provider === "microsoft"; export const secretInBody = () => false;
      export const signUpRoleOf = () => null; export const domainAllowed = () => true; export const roleFromClaims = () => null;
      export const digest = (t) => createHash("sha256").update(t, "utf8").digest("hex");
      export const readSignupIntent = () => ({ as: null, account: {} }); export const signupIntentCookie = () => "intent";`,
    "@/lib/audit": "export const regulated = () => false;",
    "@/lib/tenancy": `export const resolve = async (u) => ({ role: u.role, activeOrgId: null, orgRole: null, memberships: [] });
      export const policy = async () => ({}); export const tenancyOn = () => false;`,
    "@/lib/account-table": "export const accountTable = null;",
    "@/lib/workflows": `export const registerDefaultActions = () => {};
      export const getActionHandler = () => async (c) => { if (globalThis.__mailOff) return { sent: false, notice: "no email service is connected" };
        globalThis.__mailed.push(c); return { sent: true }; };`,
    "next/headers": "export const cookies = async () => ({ get: () => undefined, set: () => {}, delete: () => {} }); export const headers = async () => ({ get: () => null });",
  },
  redirect: {
    "@/lib/session-cookie": lib("lib/session-cookie.ts"), "@/lib/sign-in-rules": lib("lib/sign-in-rules.ts"),
    "@/lib/sign-in-guard": lib("lib/sign-in-guard.ts"), "@/lib/authenticator": lib("lib/authenticator.ts"),
    "@/lib/forge-door": lib("lib/forge-door.ts"), "@/lib/api-path": lib("lib/api-path.ts"), "@/auth": lib("auth.ts"),
    "@/lib/sensitive-crypto": new URL("../sensitive-crypto.ts", import.meta.url).pathname,
  },
});
process.env.NEXTAUTH_SECRET = "this-app";

/** Forge: hana is HR's; everyone else must be let in. */
const forge = { down: false, let: new Set<string>(), asked: [] as any[], checks: 0, inactive: new Set<string>() };
(globalThis as any).fetch = async (url: string, init: any) => {
  if (forge.down) throw new Error("connect ECONNREFUSED");
  const body = JSON.parse(init.body), email = body.email.toLowerCase();
  if (init.headers["x-forge-report-key"] !== "key" || !url.startsWith("https://forge.test/api/projects/p-1/app-access/")) return new Response("{}", { status: 403 });
  if (url.endsWith("/requests")) { forge.asked.push(body); return Response.json({ state: "pending" }, { status: 202 }); }
  forge.checks++;
  if (forge.inactive.has(email)) return Response.json({ allowed: false, state: "inactive", restricted: true });
  const theirs = email === "hana@acme.com" || forge.let.has(email);
  if (theirs) return Response.json(body.proved ? { allowed: true, state: "ok", restricted: true } : { allowed: false, state: "prove_email", restricted: true });
  return Response.json({ allowed: false, state: forge.asked.some((a) => a.email.toLowerCase() === email) ? "pending" : "ask", restricted: true });
};

const g: any = await import("../../app-foundation/src/lib/sign-in-guard.ts");
const access: any = await import("../../app-foundation/src/lib/forge-door.ts");
const { authOptions }: any = await import("../../app-foundation/src/auth.ts");
const route: any = await import("../api-auth-request-access/route.ts");
g.__setStore({
  read: async (id: string) => (G.__rows.has(id) ? { ...G.__rows.get(id) } : null),
  write: async (id: string, patch: any) => { G.__rows.set(id, { ...G.__rows.get(id), ...patch }); },
});
const [passwordP, magicP] = authOptions.providers;
const P = (id: string) => G.__rows.get(id);
const person = (id: string, extra: any = {}) => G.__rows.set(id, { id, email: `${id}@acme.com`, name: id, password: "hash:pw", role: "user", isActive: true,
  emailVerification: null, sessionVersion: 0, signedInDevices: [], ...extra });
const said = async (p: Promise<any>) => { try { const u = await p; return u ? { session: u } : { none: true }; }
  catch (e: any) { return e?.name === "SignInRefused" ? JSON.parse(e.message) : { threw: String(e) }; } };
const password = (id: string, pw = "pw") => said(passwordP.authorize({ email: `${id}@acme.com`, password: pw }, { headers: {} }));
const visit = async (at: string, form?: Record<string, string>) => {
  const req = new Request(`https://app.test${at}`, form ? { method: "POST", body: new URLSearchParams(form) } : {});
  const res = await (form ? route.POST(req) : route.GET(req));
  return { status: res.status, html: await res.text(), headers: res.headers };
};
const lastCode = () => String(G.__mailed.at(-1)?.subject ?? "").slice(0, 6);
const keep = (how: string | null) => {
  access.__forgetDoors();
  for (const [k, v] of Object.entries({ FORGE_APP_ACCESS: how, FORGE_URL: "https://forge.test", FORGE_PROJECT_ID: "p-1", FORGE_REPORT_KEY: "key" })) {
    if (v === null) delete process.env[k]; else process.env[k] = v;
  }
};

// ── nothing is asked where the app was not published with it ──
person("finn"); person("hana");
keep(null);
ok(!!(await password("finn")).session && forge.checks === 0, "a preview, or an app published before this: everyone signs in as before, and Forge is not asked");

// ── the wrong department ──
keep("restricted");
eqJson((await password("finn", "wrong")).none, true, "a wrong password says nothing of who the app is for");
let r: any = await password("finn");
ok(r.code === "APP_ACCESS" && r.at.startsWith("/api/auth/request-access?t="), "the right password of somebody else's department: no session, and where to ask");
eqJson(P("finn").signedInDevices.length, 1, "no session was listed for it (the one before is all)");
let v = await visit(r.at);
ok(v.status === 200 && v.html.includes("finn@acme.com") && v.html.includes("Request access"), "the page offers to ask");
ok(v.html.includes("HR &#60;Portal&#62;") && !v.html.includes("HR <Portal>"), "what it says is escaped");
ok(String(v.headers.get("cache-control")).includes("no-store") && String(v.headers.get("content-security-policy")).includes("frame-ancestors 'none'"), "never cached, never framed");
v = await visit(r.at, { do: "ask", note: "for the audit" });
ok(v.html.includes("Your request was sent"), "asked");
eqJson([forge.asked.length, forge.asked[0].email, forge.asked[0].note, forge.asked[0].proved], [1, "finn@acme.com", "for the audit", false], "Forge is told who, why, and that the address was not confirmed");
ok((await visit((await password("finn")).at)).html.includes("Your request was sent"), "signing in again while it waits says so");
eqJson((await visit("/api/auth/request-access?t=" + encodeURIComponent("finn.9999999999999.forged"))).status, 410, "a made-up ticket opens nothing");
eqJson((await visit(r.at.replace("?t=finn", "?t=hana"))).status, 410, "a ticket is one person's");
eqJson((await visit("/api/auth/request-access?t=" + encodeURIComponent(g.pendingTicket(P("finn")))) ).status, 410, "a sign-in link's ticket is not this page's");
ok((await said(magicP.authorize({ pending: decodeURIComponent(r.at.split("t=")[1]) }))).none, "nor does this page's ticket sign anybody in");

// ── the right department, once the address is shown to be theirs ──
r = await password("hana");
eqJson(r.code, "APP_ACCESS", "an account that only says it is hana@ is not let in as Hana");
v = await visit(r.at);
ok(v.html.includes("Confirm your email"), "it is asked to confirm the address");
v = await visit(r.at, { do: "send" });
ok(v.html.includes("Enter the code") && G.__mailed.at(-1).to === "hana@acme.com" && /^\d{6}$/.test(lastCode()), "a code goes to that address");
eqJson((await visit(r.at, { do: "confirm", code: lastCode() === "000000" ? "111111" : "000000" })).status, 400, "a wrong code confirms nothing");
ok(!g.addressProved(P("hana")), "and is not remembered as confirmed");
v = await visit(r.at, { do: "confirm", code: lastCode() });
ok(v.html.includes("You can open") && g.addressProved(P("hana")), "the right one does");
ok(!!(await password("hana")).session, "and Hana signs in, now and from then on");
G.__rows.set("finn", { ...P("finn"), email: "hana@acme.com", emailVerification: P("finn").emailVerification });
ok(!g.addressProved({ ...P("hana"), email: "other@acme.com" }), "a confirmed address does not carry over to another one");
ok(!g.addressProved({ ...P("finn"), emailVerification: "verified" }), "nor does writing the word in the column");
person("finn");

// ── a link sent to the address, a provider ──
person("rita"); forge.let.add("rita@acme.com");
G.__invites.push({ id: "i1", email: "rita@acme.com", tokenHash: createHash("sha256").update("tok").digest("hex"), purpose: "magic_link", usedAt: null, expiresAt: new Date(Date.now() + 9e5).toISOString() });
ok(!!(await said(magicP.authorize({ token: "tok" }))).session && g.addressProved(P("rita")), "a link sent to the address proves it");
const sso = (id: string, email: string, claims = {}) => authOptions.callbacks.signIn({ user: { email, name: "X" }, account: { provider: id }, profile: claims });
person("omar"); forge.let.add("omar@acme.com");
eqJson(await sso("okta", "omar@acme.com"), true, "the company's own provider vouches for the address");
person("mara"); forge.let.add("mara@acme.com");
ok(String(await sso("ms", "mara@acme.com")).startsWith("/api/auth/request-access?t="), "Microsoft open to every tenant does not: anybody's tenant can say mara@");
ok(String(await sso("okta", "mara@acme.com", { email_verified: false })).startsWith("/api/auth/request-access?t="), "nor a provider that says it is unverified");
ok(String(await sso("okta", "finn@acme.com")).startsWith("/api/auth/request-access?t="), "a provider is no way round the department");

// ── no email service: an admin decides ──
person("uma"); forge.let.add("uma@acme.com"); G.__mailOff = true;
v = await visit((await password("uma")).at, { do: "send" });
ok(v.html.includes("Ask an admin instead"), "where the app cannot send email, the person is not stuck");
G.__mailOff = false;

// ── taken out of the app while signed in ──
const token = (id: string) => ({ id, sid: P(id).signedInDevices[0].id, sv: 0, role: "user", refreshedAt: 0 });
const refresh = async (id: string) => { try { return !!(await authOptions.callbacks.jwt({ token: token(id) })); } catch { return false; } };
eqJson(await refresh("rita"), true, "a session goes on while the app is theirs");
forge.checks = 0; await refresh("rita"); await refresh("rita");
eqJson(forge.checks, 0, "without asking Forge on every request");
forge.let.delete("rita@acme.com"); access.__forgetDoors();
eqJson(await refresh("rita"), false, "access taken away: the session ends at its next refresh");
forge.let.add("rita@acme.com"); forge.inactive.add("rita@acme.com"); access.__forgetDoors();
eqJson(await refresh("rita"), false, "marked inactive in People: the same");
forge.inactive.clear(); access.__forgetDoors();

// ── Forge unreachable ──
await password("hana");
forge.down = true;
ok(!!(await password("hana")).session, "Forge away: somebody it let in before still signs in");
access.__forgetDoors();
eqJson((await password("hana")).code, "SIGN_IN_UNAVAILABLE", "with no answer to go by, an app that is for some says to try again");
eqJson(await sso("okta", "omar@acme.com"), "/login?error=SignInUnavailable", "through a provider too");
eqJson(await refresh("rita"), true, "and nobody signed in is signed out");
keep("open");
ok(!!(await password("finn")).session, "an app that is for everybody lets them in");
done("an app is for its own people");
