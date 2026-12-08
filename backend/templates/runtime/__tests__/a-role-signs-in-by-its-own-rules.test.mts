/**
 * A ROLE'S OWN SIGN-IN RULES (`signIn.roleRules`, 2026-12-08), on the SHIPPED
 * files: lib/authenticator.ts (TOTP by the RFCs' own vectors, backup codes,
 * the sealed secret), lib/sign-in-rules.ts (which rule holds whom, when a
 * session is over), lib/password-rules.ts (a role's rules, not your name, a
 * known leak by its range only) and lib/sign-in-guard.ts (setting the app up,
 * a code taken once, a sign-in link finished by its ticket, a new browser or
 * country, the roles told of a pause, activity on a session).
 *
 * POLICY=none runs the same files with no rules: nothing is asked of anyone.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const none = process.env.POLICY === "none";
(globalThis as any).__mailed = [] as any[];
(globalThis as any).__cookies = new Map<string, string>();
(globalThis as any).__notified = [] as any[];
(globalThis as any).__headers = { "user-agent": "Mozilla/5.0 (Macintosh; Mac OS X 14_4) Chrome/120.0", "x-vercel-ip-country": "AE" };

const POLICY = none
  ? "export const SIGN_IN = { password: true, magicLink: true, sso: [], passwordRules: { minLength: 8, maxLength: 32, upper: true, lower: false, number: true, symbol: true } };"
  : `export const SIGN_IN = { password: true, magicLink: true, sso: [], appName: "Ditans Health",
      passwordRules: { minLength: 8, maxLength: 32, upper: true, lower: false, number: true, symbol: true },
      roleRules: [
        { roles: ["DITANS Operations", "DITANS Support"], authenticator: "required", backupCodes: 10,
          passwordRules: { minLength: 12, maxLength: 128, upper: false, lower: false, number: false, symbol: false, leakCheck: true, notPersonal: true },
          sessionMaxHours: 8, idleMinutes: 30, newDeviceAlert: true, pauseAlertRoles: ["DITANS Operations"] },
        { roles: ["Recruiter"], authenticator: "optional", backupCodes: 4 },
      ] };`;

installHarness({
  stubs: {
    "@/lib/sign-in-policy": POLICY,
    "@/db": `export const db = { insert: (t) => ({ values: async (v) => { globalThis.__notified.push(v); } }) };`,
    "@/db/schema": "export const forgeNotifications = { name: 'forge_notifications' };",
    "@/db/schema/user": "export const users = { id: 'id', lastSignInAt: 'last_sign_in_at', accountType: 'account_type' };",
    "drizzle-orm": "export const eq = () => ({}); export const inArray = () => ({}); export const or = () => ({});",
    "@/lib/workflows": `export const registerDefaultActions = () => {};
      export const getActionHandler = (n) => n === "send_email" ? async (c) => { globalThis.__mailed.push(c); return { sent: true }; } : null;`,
    "next/headers": `export const cookies = async () => ({ get: (n) => globalThis.__cookies.has(n) ? { value: globalThis.__cookies.get(n) } : undefined,
                                                          set: (n, v) => globalThis.__cookies.set(n, v) });
      export const headers = async () => ({ get: (n) => globalThis.__headers[n.toLowerCase()] ?? null });`,
  },
  redirect: {
    "@/lib/session-cookie": new URL("../../app-foundation/src/lib/session-cookie.ts", import.meta.url).pathname,
    "@/lib/sensitive-crypto": new URL("../sensitive-crypto.ts", import.meta.url).pathname,
    "@/lib/authenticator": new URL("../../app-foundation/src/lib/authenticator.ts", import.meta.url).pathname,
    "@/lib/sign-in-rules": new URL("../../app-foundation/src/lib/sign-in-rules.ts", import.meta.url).pathname,
  },
});

process.env.NEXTAUTH_SECRET = "this-app";
const a: any = await import("../../app-foundation/src/lib/authenticator.ts");
const r: any = await import("../../app-foundation/src/lib/sign-in-rules.ts");
const pw: any = await import("../../app-foundation/src/lib/password-rules.ts");
const g: any = await import("../../app-foundation/src/lib/sign-in-guard.ts");

if (none) {
  eqJson(r.roleRules(), [], "no rules: none");
  eqJson(r.ruleFor({ role: "DITANS Operations" }), null, "no rule holds anyone");
  eqJson(r.sessionOver(null, { signedInAt: 1, seenAt: 1 }, Date.now()), null, "no session is over by a rule");
  eqJson(r.limitsOf(null, 1), null, "the browser is told of no limits");
  eqJson(g.authenticatorStep({ id: "x", email: "x@y.z", accountType: "DITANS Operations" }), null, "no authenticator is asked");
  eqJson(pw.passwordRules({ role: "DITANS Operations" }).minLength, 8, "a role is held to the app's rules");
  eqJson(await pw.passwordRefusal("Abcdefg1!", { email: "ann@x.test", role: "DITANS Operations" }, { fetch: () => { throw new Error("asked"); } }),
         null, "the app's rules alone; no leak lookup is made");
  eqJson(pw.passwordHint(), "At least 8 characters, with an uppercase letter, a number and a symbol.", "the hint is as before");
  done("no role rules: today's sign-in");
  process.exit(0);
}

// ── RFC 4648 base32, RFC 4226 HOTP, RFC 6238 TOTP ──
const enc = (t: string) => a.base32Encode(new TextEncoder().encode(t));
eqJson(["", "f", "fo", "foo", "foob", "fooba", "foobar"].map(enc), ["", "MY", "MZXQ", "MZXW6", "MZXW6YQ", "MZXW6YTB", "MZXW6YTBOI"],
       "base32 by RFC 4648's vectors");
eqJson(new TextDecoder().decode(a.base32Decode("mzxw 6ytb-oi==")), "foobar", "decoded in any case, spaces, dashes and padding");
const key1 = new TextEncoder().encode("12345678901234567890");
eqJson([0, 1, 2, 3, 4, 5, 6, 7, 8, 9].map((c) => a.hotp(key1, c)),
       ["755224", "287082", "359152", "969429", "338314", "254676", "287922", "162583", "399871", "520489"], "HOTP by RFC 4226 Appendix D");
const times = [59, 1111111109, 1111111111, 1234567890, 2000000000, 20000000000];
const key256 = new TextEncoder().encode("12345678901234567890123456789012");
const key512 = new TextEncoder().encode("1234567890123456789012345678901234567890123456789012345678901234");
eqJson(times.map((t) => a.totp(key1, t * 1000, 8, "sha1")), ["94287082", "07081804", "14050471", "89005924", "69279037", "65353130"], "TOTP SHA-1 by RFC 6238 Appendix B");
eqJson(times.map((t) => a.totp(key256, t * 1000, 8, "sha256")), ["46119246", "68084774", "67062674", "91819424", "90698825", "77737706"], "TOTP SHA-256 by RFC 6238");
eqJson(times.map((t) => a.totp(key512, t * 1000, 8, "sha512")), ["90693936", "25091201", "99943326", "93441116", "38618901", "47863826"], "TOTP SHA-512 by RFC 6238");
const secret = a.newSecret();
ok(/^[A-Z2-7]{32}$/.test(secret), "a new secret is 160 bits in base32");
const T = Date.UTC(2026, 11, 8, 9, 0, 10);
const now = a.totp(secret, T);
eqJson(a.checkTotp(secret, now, T), a.stepAt(T), "the code of now is taken, as its step");
eqJson(a.checkTotp(secret, a.totp(secret, T - 30_000), T), a.stepAt(T) - 1, "the step before is taken (a clock behind)");
eqJson(a.checkTotp(secret, a.totp(secret, T + 30_000), T), a.stepAt(T) + 1, "the step after is taken (a clock ahead)");
eqJson(a.checkTotp(secret, a.totp(secret, T - 90_000), T), null, "three steps out is not");
eqJson(a.checkTotp(secret, now, T, a.stepAt(T)), null, "a step already taken is not taken again");
eqJson(a.checkTotp(secret, "12345", T), null, "five digits are not a code");
const uri = a.otpauthUri({ issuer: "Ditans Health", account: "ann@ditans.test", secret });
ok(uri.startsWith("otpauth://totp/Ditans%20Health:ann%40ditans.test?") && uri.includes(`secret=${secret}`) && uri.includes("issuer=Ditans+Health")
   && uri.includes("digits=6") && uri.includes("period=30"), "the otpauth address an app reads");

// ── backup codes ──
const codes = a.newBackupCodes(10);
eqJson([codes.length, new Set(codes).size], [10, 10], "ten codes, all different");
ok(codes.every((c: string) => /^[a-z2-9]{4}-[a-z2-9]{4}$/.test(c) && !/[01ilo]/.test(c)), "xxxx-xxxx, no letters that read as others");
eqJson(a.newBackupCodes(99).length, 20, "never more than twenty");
const kept = a.backupCodeDigests("p1", codes);
ok(kept.every((d: string, i: number) => !d.includes(codes[i].replace("-", ""))), "only digests are kept");
ok(a.backupCodeDigest("p1", codes[0]) !== a.backupCodeDigest("p2", codes[0]), "a digest is the person's: a list copied to another account opens nothing");
const rest = a.spendBackupCode("p1", kept, codes[3].toUpperCase().replace("-", " "));
eqJson(rest?.length, 9, "a backup code, typed in capitals with a space, is spent");
eqJson(a.spendBackupCode("p1", rest, codes[3]), null, "and is not taken twice");
ok(a.isBackupCode(codes[0]) && !a.isBackupCode("123456") && !a.isBackupCode("12345678"), "a backup code is told from an app's digits");

// ── the sealed secret ──
delete process.env.SENSITIVE_ENCRYPTION_KEY;
const n1 = await a.sealSecret(secret);
ok(n1.startsWith("n1:") && !n1.includes(secret), "no app key: sealed with one drawn from NEXTAUTH_SECRET");
eqJson(await a.openSecret(n1), secret, "and opened again");
process.env.SENSITIVE_ENCRYPTION_KEY = Buffer.alloc(32, 7).toString("base64");
const s1 = await a.sealSecret(secret);
ok(s1.startsWith("s1:") && !s1.includes(secret), "the app's key: sealed by lib/sensitive-crypto");
eqJson(await a.openSecret(s1), secret, "and opened again");
process.env.NEXTAUTH_SECRET = "another-app";
eqJson(await a.openSecret(n1), null, "another app's secret opens nothing (and says so in the log)");
process.env.NEXTAUTH_SECRET = "this-app";

// ── which rule holds whom ──
eqJson(r.ruleFor({ accountType: "DITANS Operations" })?.authenticator, "required", "the account type stands in for the role");
eqJson(r.ruleFor({ role: "recruiter" })?.backupCodes, 4, "a role named in any case");
eqJson(r.ruleFor({ role: "Candidate" }), null, "a role no rule names: none");
eqJson([r.authenticatorFor("DITANS Support"), r.authenticatorFor("Recruiter"), r.authenticatorFor("Candidate")], ["required", "optional", "off"], "authenticator by role");
const ops = r.ruleFor("DITANS Operations");
const H = 3_600_000;
eqJson(r.sessionOver(ops, { signedInAt: T, seenAt: T + 29 * 60_000 }, T + 58 * 60_000), null, "29 minutes idle of 30: held");
eqJson(r.sessionOver(ops, { signedInAt: T, seenAt: T + 10 * 60_000 }, T + 40 * 60_000), "idle", "30 minutes idle: over");
eqJson(r.sessionOver(ops, { signedInAt: T, seenAt: T + 8 * H - 60_000 }, T + 8 * H), "expired", "eight hours from sign-in, however active: over");
eqJson(r.sessionOver(ops, { signedInAt: T, seenAt: null }, T + 31 * 60_000), "idle", "no activity since sign-in counts from the sign-in");
eqJson(r.limitsOf(ops, T), { idleMinutes: 30, endsAt: T + 8 * H }, "what the browser's timer is told");
eqJson(r.limitsOf(r.ruleFor("Recruiter"), T), null, "a rule with no limits tells it nothing");
// MORE THAN ONE ROLE: the row's and the organisation's, the strictest winning.
const both = r.ruleFor({ role: "Recruiter", sessionRole: "DITANS Support" });
eqJson([both.authenticator, both.backupCodes, both.idleMinutes, both.passwordRules.minLength], ["required", 10, 30, 12],
       "a recruiter whose organisation makes them staff: the staff rule");
eqJson(r.ruleFor({ accountType: "Candidate", sessionRole: "Recruiter" })?.authenticator, "optional", "the organisation's role alone counts too");
const merged = r.strictest([{ roles: ["A"], authenticator: "optional", backupCodes: 4, idleMinutes: 60, sessionMaxHours: 4,
  passwordRules: { minLength: 10, maxLength: 64, upper: true, lower: false, number: false, symbol: false }, ssoSatisfiesAuthenticator: true },
  { roles: ["B"], authenticator: "off", backupCodes: 8, idleMinutes: 15, passwordRules: { minLength: 14, maxLength: 128, upper: false, lower: false, number: true, symbol: false, leakCheck: true } }]);
eqJson([merged.authenticator, merged.backupCodes, merged.idleMinutes, merged.sessionMaxHours, merged.passwordRules, merged.ssoSatisfiesAuthenticator],
  ["optional", 8, 15, 4, { minLength: 14, maxLength: 64, upper: true, lower: false, number: true, symbol: false, leakCheck: true }, undefined],
  "strictest of each; SSO stands in only if every rule says so");

// ── a role's password rules ──
eqJson(pw.passwordRules("DITANS Operations").minLength, 12, "staff: twelve characters");
eqJson([pw.passwordRules("DITANS Operations").maxLength, pw.passwordRules("DITANS Operations").upper], [32, true],
       "a role's rules tighten the app's (its 128 is held to the app's 32, the app's uppercase kept), never loosen them");
eqJson(pw.passwordRules({ role: "Candidate" }).minLength, 8, "everyone else: the app's eight");
const staff = { email: "nadia.haddad@ditans.test", name: "Nadia Haddad", accountType: "DITANS Operations" };
ok(pw.passwordProblem("short pass", pw.passwordRules(staff), staff)?.includes("12 characters"), "eleven characters are refused for staff");
eqJson(pw.passwordProblem("Correct-Horse-9-Haddad", pw.passwordRules(staff), staff), "Choose a password that does not contain your name or email address.", "the surname is refused");
ok(pw.passwordProblem("My-nadia.haddad-pass-9", pw.passwordRules(staff), staff) !== null, "the email's local part is refused");
ok(pw.passwordProblem("Correct-Horse-Battery-9", pw.passwordRules(staff), staff) === null, "a long phrase of other words passes (with the app's own upper, number, symbol)");
ok(pw.passwordHint(pw.passwordRules(staff)).includes("Not your name or email, nor a password known from a data breach."), "the hint says so");
// the leak check: the range lookup by its first five characters only
const asked: string[] = [];
const sha = (await import("node:crypto")).createHash("sha1").update("Correct-Horse-Battery-9").digest("hex").toUpperCase();
const range = async (url: string) => { asked.push(url); return new Response(`0018A45C4D1DEF81644B54AB7F969B88D65:1\r\n${sha.slice(5)}:3861493\r\n`); };
eqJson(await pw.passwordRefusal("Correct-Horse-Battery-9", staff, { fetch: range }), "That password has appeared in a known data breach. Choose another.", "a leaked password is refused");
eqJson(asked, [`https://api.pwnedpasswords.com/range/${sha.slice(0, 5)}`], "only the first five characters of its SHA-1 were sent");
const clean = async () => new Response("0018A45C4D1DEF81644B54AB7F969B88D65:1\r\n");
eqJson(await pw.passwordRefusal("Plum-Orchard-Lantern-7", staff, { fetch: clean }), null, "a password not in the range passes");
const down = async () => { throw new Error("unreachable"); };
eqJson(await pw.passwordRefusal("Plum-Orchard-Lantern-7", staff, { fetch: down }), null, "the lookup unreachable: let through (with a log)");
eqJson(await pw.passwordRefusal("Abcdefg1!", { email: "c@x.test", role: "Candidate" }, { fetch: () => { throw new Error("asked"); } }), null,
       "a candidate: the app's rules, no lookup");

// ── setting the app up and signing in with it ──
const rows = new Map<string, any>();
g.__setStore({
  read: async (id: string) => (rows.has(id) ? { ...rows.get(id) } : null),
  write: async (id: string, patch: any) => { rows.set(id, { ...rows.get(id), ...patch }); },
  update: async (id: string, change: (fresh: any) => any) => {
    if (!rows.has(id)) return null;
    const patch = change({ ...rows.get(id) });
    if (patch) rows.set(id, { ...rows.get(id), ...patch });
    return { ...rows.get(id) };
  },
  inRoles: async (roles: string[]) => [...rows.values()].filter((p) => roles.includes(p.accountType)),
});
const P = (id: string) => ({ ...rows.get(id) });
rows.set("s1", { id: "s1", email: "nadia@ditans.test", accountType: "DITANS Operations", sessionVersion: 0, signedInDevices: [], failedSignIns: 0 });
rows.set("s2", { id: "s2", email: "lead@ditans.test", accountType: "DITANS Operations", sessionVersion: 0, failedSignIns: 0 });
rows.set("c1", { id: "c1", email: "cand@x.test", accountType: "Candidate", sessionVersion: 0, failedSignIns: 0 });

eqJson(g.authenticatorStep(P("c1")), null, "a candidate is asked nothing more");
eqJson(g.authenticatorStep(P("s1")), "enrol", "staff with none yet: set it up first");
const e1 = await g.beginEnrolment(P("s1"));
ok(/^[A-Z2-7]{32}$/.test(e1.secret) && e1.uri.includes(e1.secret) && e1.backupCodes.length === 10, "a secret, its address and ten backup codes");
ok(String(P("s1").authenticatorSecret).startsWith("s1:") && !String(P("s1").authenticatorSecret).includes(e1.secret), "the secret is kept sealed");
eqJson(P("s1").authenticatorOn, false, "not on until a code confirms it");
const e2 = await g.beginEnrolment(P("s1"));
ok(e2.secret !== e1.secret, "asked again: a NEW secret — one seen once is not a generator for later");
ok(e2.backupCodes[0] !== e1.backupCodes[0], "with fresh backup codes, the first list withdrawn");
eqJson(g.authenticatorStep(P("s1")), "enrol", "still setting up");
eqJson(await g.checkAuthenticator(P("s1"), a.totp(e1.secret, T), T, true), { ok: false, code: "WRONG_CODE", left: 4, pausedUntil: null }, "the older secret's code does not confirm it");
eqJson(await g.checkAuthenticator(P("s1"), e2.backupCodes[0], T, true), { ok: false, code: "MALFORMED" }, "a backup code cannot confirm the set-up");
eqJson(await g.checkAuthenticator(P("s1"), a.totp(e2.secret, T), T, true), { ok: true, via: "app" }, "the newest secret's code confirms it");
eqJson([P("s1").authenticatorOn, g.authenticatorStep(P("s1"))], [true, "code"], "on: every sign-in now asks for a code");
eqJson(await g.checkAuthenticator(P("s1"), a.totp(e2.secret, T), T + 5_000), { ok: false, code: "WRONG_CODE", left: 4, pausedUntil: null }, "the same code is not taken twice");
eqJson(await g.checkAuthenticator(P("s1"), a.totp(e2.secret, T + 30_000), T + 30_000), { ok: true, via: "app" }, "the next one is");
eqJson(await g.checkAuthenticator(P("s1"), e2.backupCodes[2], T + 60_000), { ok: true, via: "backup", left: 9 }, "a backup code signs in once");
eqJson(await g.checkAuthenticator(P("s1"), e2.backupCodes[2], T + 61_000), { ok: false, code: "WRONG_CODE", left: 4, pausedUntil: null }, "and never again (counted)");
eqJson(await g.checkAuthenticator(P("s1"), e1.backupCodes[0], T + 62_000), { ok: false, code: "WRONG_CODE", left: 3, pausedUntil: null }, "a withdrawn list opens nothing");
const renewed = await g.renewBackupCodes(P("s1"));
eqJson([renewed.length, P("s1").authenticatorBackupCodes.length], [10, 10], "new backup codes replace the old");
// ── wrong codes are counted apart, and a right password does not set them back ──
rows.set("s1", { ...P("s1"), failedSignIns: 0, authenticatorFailures: 0 });
for (let i = 1; i <= 4; i++) {
  const f = await g.secondFactorFailed(P("s1"), T + 100_000);
  ok(f.pausedUntil === null && f.left === 5 - i, `wrong code ${i}: ${5 - i} left`);
}
eqJson(P("s1").failedSignIns, 0, "wrong codes are not wrong passwords");
const fifthCode = await g.secondFactorFailed(P("s1"), T + 100_000);
eqJson([fifthCode.pausedUntil, P("s1").authenticatorFailures], [T + 100_000 + 15 * 60_000, 5], "the fifth wrong code pauses sign-in (the row keeps the cause while it lasts)");
eqJson(g.afterReset(P("s1"), "h", T + 200_000).signInPausedUntil, undefined, "a password reset does not lift a pause the codes caused");
eqJson(g.afterReset({ ...P("s1"), authenticatorFailures: 0 }, "h", T + 200_000).signInPausedUntil, null, "it lifts a password pause, as before");
eqJson((await g.secondFactorFailed({ ...P("s1") }, T + 100_000 + 16 * 60_000)).left, 4, "once the pause is over the count starts again");
rows.set("s1", { ...P("s1"), signInPausedUntil: null, authenticatorFailures: 3, failedSignIns: 2 });
await g.passwordPassed(P("s1"));
eqJson([P("s1").authenticatorFailures, P("s1").failedSignIns], [0, 0], "a whole sign-in (both steps) sets both counts back");
// An unreadable secret (the app's key changed) is no wrong code.
const keyNow = process.env.SENSITIVE_ENCRYPTION_KEY;
process.env.SENSITIVE_ENCRYPTION_KEY = Buffer.alloc(32, 9).toString("base64");
eqJson(await g.checkAuthenticator(P("s1"), "123456", T + 200_000), { ok: false, code: "UNREADABLE" }, "another key: unreadable, said as such");
process.env.SENSITIVE_ENCRYPTION_KEY = keyNow;
// A second person resets it (P1's set_account_access clears the same columns).
await g.clearAuthenticator(P("s1"));
eqJson([P("s1").authenticatorOn, P("s1").authenticatorSecret, g.authenticatorStep(P("s1"))], [false, null, "enrol"], "reset: set up again at the next sign-in");
// The person with "optional": nothing until they turn it on.
rows.set("r1", { id: "r1", email: "rec@x.test", accountType: "Recruiter", sessionVersion: 0, failedSignIns: 0 });
eqJson(g.authenticatorStep(P("r1")), null, "optional and off: nothing asked");
const er = await g.beginEnrolment(P("r1"));
eqJson(er.backupCodes.length, 4, "the rule's own number of backup codes");
await g.checkAuthenticator(P("r1"), a.totp(er.secret, T), T, true);
eqJson(g.authenticatorStep(P("r1")), "code", "turned on: asked like anyone whose app is on");

// ── a sign-in link, finished by its ticket ──
const ticket = g.pendingTicket(P("s1"), T);
eqJson((await g.pendingPerson(ticket, T + 60_000))?.id, "s1", "the ticket stands for the person for ten minutes");
eqJson(await g.pendingPerson(ticket, T + 11 * 60_000), null, "not after");
eqJson(await g.pendingPerson(ticket.replace(/.$/, (c: string) => (c === "a" ? "b" : "a")), T + 60_000), null, "a forged one is nobody");
rows.set("s1", { ...P("s1"), lastSignInAt: new Date(T + 30_000) });
eqJson(await g.pendingPerson(ticket, T + 60_000), null, "the sign-in it finished spends it (one use)");
const ticket2 = g.pendingTicket(P("s1"), T);
rows.set("s1", { ...P("s1"), sessionVersion: 1 });
eqJson(await g.pendingPerson(ticket2, T + 60_000), null, "a reset (the session version) withdraws it");

// ── a new browser or country ──
const D0 = g.noticeDevice({ id: "s2", email: "x" }, "browser-a", "AE", "Chrome on macOS", T);
eqJson([D0.first, D0.known.length], [true, 1], "the first sign-in is remembered, not alerted");
const D1 = g.noticeDevice({ id: "s2", email: "x", knownDevices: D0.known }, "browser-a", "AE", "Chrome on macOS", T + 1);
eqJson([D1.newBrowser, D1.newCountry, D1.known.length], [false, false, 1], "the same browser and country: nothing new");
const D2 = g.noticeDevice({ id: "s2", email: "x", knownDevices: D1.known }, "browser-a", "GB", "Chrome on macOS", T + 2);
eqJson([D2.newBrowser, D2.newCountry], [false, true], "a new country");
const D3 = g.noticeDevice({ id: "s2", email: "x", knownDevices: D2.known }, "browser-b", null, "Safari on iOS", T + 3);
eqJson([D3.newBrowser, D3.newCountry, D3.known.length], [true, false, 2], "a new browser");
ok(!JSON.stringify(D3.known).includes("browser-b"), "only a keyed digest of the browser's mark is kept");
eqJson(g.countryOf({ get: (n: string) => (n === "cf-ipcountry" ? "gb" : null) }), "GB", "the country from Cloudflare's header too");
eqJson(g.countryOf({ get: () => "XX" }), null, "an unknown country is none");
// through rememberSignIn: cookie set, first remembered, then a new country alerts
(globalThis as any).__mailed.length = 0;
const r0 = await g.rememberSignIn(P("s2"), T);
ok(P("s2").lastSignInAt instanceof Date && (globalThis as any).__cookies.size === 1, "when it signed in, and the browser's own mark");
eqJson([r0.alerted, (globalThis as any).__mailed.length], [false, 0], "the first sign-in under the rule: no alert");
(globalThis as any).__headers["x-vercel-ip-country"] = "FR";
const r1 = await g.rememberSignIn(P("s2"), T + 1000);
const mail = (globalThis as any).__mailed[0];
ok(r1.alerted && mail?.to === "lead@ditans.test" && mail.subject === "New sign-in to Ditans Health" && mail.body.includes("in FR")
   && mail.toTheirOwnAddress === true, "a new country: the person is emailed");
(globalThis as any).__mailed.length = 0;
await g.rememberSignIn(P("c1"), T);
ok(!("knownDevices" in P("c1")) && (globalThis as any).__mailed.length === 0, "a candidate: when, nothing more");

// ── the roles told of a pause ──
(globalThis as any).__notified.length = 0;
(globalThis as any).__mailed.length = 0;
rows.set("s3", { id: "s3", email: "agent@ditans.test", accountType: "DITANS Support", failedSignIns: 4, sessionVersion: 0 });
const paused = await g.passwordFailed(P("s3"), T);
ok(paused.pausedUntil === T + 15 * 60_000, "the fifth wrong password pauses");
const n = (globalThis as any).__notified;
ok(n.length === 1 && n[0].role === "DITANS Operations" && n[0].userId === null && !("link" in n[0]) && n[0].message.includes("agent@ditans.test"),
   "the role named is notified, with no link");
eqJson((globalThis as any).__mailed.map((m: any) => m.to).sort(), ["lead@ditans.test", "nadia@ditans.test"], "and each of its people emailed");
eqJson(await g.tellOfPause(P("s3"), T + 15 * 60_000, T + 60_000), { told: 0, mailed: 0 }, "the same pause is told of once");
// A run of pauses: at most ten emails per role an hour; the bell is still told.
g.__forgetPauseAlerts();
(globalThis as any).__mailed.length = 0;
for (let i = 0; i < 8; i++) {
  rows.set(`x${i}`, { id: `x${i}`, email: `x${i}@ditans.test`, accountType: "DITANS Support", failedSignIns: 0 });
  await g.tellOfPause(P(`x${i}`), T + 15 * 60_000, T);
}
eqJson((globalThis as any).__mailed.length, g.PAUSE_MAILS_PER_ROLE_PER_HOUR, "emails stop at the role's hourly cap");
(globalThis as any).__notified.length = 0;
rows.set("c2", { id: "c2", email: "c2@x.test", accountType: "Candidate", failedSignIns: 4 });
await g.passwordFailed(P("c2"), T);
eqJson((globalThis as any).__notified.length, 0, "a candidate's pause tells nobody");

// ── activity on a session ──
rows.set("s4", { id: "s4", email: "s4@x", accountType: "DITANS Operations", signedInDevices: [{ id: "sid1", agent: "", at: new Date(T).toISOString(), via: "password" }] });
eqJson([g.signedInAtOf(P("s4"), "sid1"), g.seenAtOf(P("s4"), "sid1")], [T, T], "a session's sign-in and, until it is active, its activity");
await g.touch("s4", "sid1", T + 120_000);
eqJson(g.seenAtOf(P("s4"), "sid1"), T + 120_000, "activity is kept on the row");
eqJson(g.SIGN_IN_COLUMNS.filter((c: string) => c.startsWith("authenticator") || c === "knownDevices"),
       ["authenticatorSecret", "authenticatorBackupCodes", "authenticatorLastStep", "authenticatorFailures", "knownDevices"], "the new columns never ride in a session");

done("a role signs in by its own rules");
