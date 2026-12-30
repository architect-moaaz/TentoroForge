/**
 * THE SIGN-IN'S GUARD — what stands between a right password and a session.
 *
 *   - SIGN-IN PAUSES after five wrong passwords in a row for one address: for
 *     fifteen minutes no password opens it, the right one included. A right
 *     password (or a password reset) sets the count back to nought.
 *   - TWO-STEP: a person who turned it on gets a six-digit code by email after
 *     the password, and no session exists until it is entered — `auth.ts`
 *     refuses in `authorize`, so there is nothing for a page or the
 *     middleware to forget to check. "Trust this browser" leaves a signed,
 *     httpOnly cookie good for thirty days.
 *   - ONE CODE IN FLIGHT per person for a two-step sign-in, a password reset or
 *     turning two-step on or off; it is kept only as a keyed digest, expires in
 *     ten minutes, takes five wrong tries and is re-sent at most every thirty
 *     seconds. A code asked for one purpose cannot be spent on another.
 *   - EVERY SESSION BY ITS ID on the person's row: "sign out other devices"
 *     drops the others' ids and a session whose id is gone is refused at its
 *     next request. A password reset forgets every session and every trusted
 *     browser (`sessionVersion`).
 *
 *   - A ROLE'S OWN RULES (`signIn.roleRules`, `lib/sign-in-rules.ts`): an
 *     authenticator app after the password or the sign-in link, a session that
 *     ends after so many hours or so long idle, an email when a sign-in comes
 *     from a browser or a country not seen before, and the roles told when a
 *     sign-in pauses. None of it is asked of a person no rule names.
 *
 * The person's row is the users table's; the rules are the Blueprint's.
 *
 * Forge runtime — do not remove.
 */
import { createHmac, randomBytes, randomInt, timingSafeEqual } from "node:crypto";
import { eq, inArray, or } from "drizzle-orm";
import { db } from "@/db";
import { users } from "@/db/schema/user";
import { isSecure, sessionCookiePrefix } from "@/lib/session-cookie";
import * as authn from "@/lib/authenticator";
import { appName, ruleFor } from "@/lib/sign-in-rules";

export const PAUSE_AFTER = 5;
export const PAUSE_MS = 15 * 60_000;
export const CODE_TTL_MS = 10 * 60_000;
export const RESEND_MS = 30_000;
export const CODE_ATTEMPTS = 5;
export const TRUST_MS = 30 * 24 * 60 * 60_000;
export const DEVICES_KEPT = 20;

/** What a code was asked for: a two-step sign-in, a password reset, turning two-step on or off, confirming the address to open an app that is for some people only. */
export type CodeFor = "sign_in" | "reset" | "two_step" | "access";
export type Person = Record<string, any> & { id: string; email: string };

/** Where a person's row is read and written: the users table in an app, a map in a test. */
export interface Store {
  read(id: string): Promise<Person | null>;
  write(id: string, patch: Record<string, unknown>): Promise<void>;
  /** Read the row as it is NOW, work out the change from it and write it, with
   *  nobody else's change in between. Two sign-ins of one person at the same
   *  moment (a phone and a laptop, two tabs, a script's parallel workers) each
   *  read the list of sessions, add their own and wrote the list back — the
   *  later write dropped the earlier session, which was signed out within
   *  thirty seconds (DITANS Test, 2026-11-12: 18 pages of a validation run
   *  landed on the sign-in page). Optional: a store without it reads and writes. */
  update?(id: string, change: (fresh: Person) => Record<string, unknown> | null): Promise<Person | null>;
  /** The people holding any of these roles (by name): who is told of a pause. */
  inRoles?(roles: string[]): Promise<Person[]>;
}
const tableStore: Store = {
  async read(id) {
    const [row] = await db.select().from(users).where(eq(users.id, id)).limit(1);
    return (row as Person | undefined) ?? null;
  },
  async write(id, patch) {
    await db.update(users).set(patch as any).where(eq(users.id, id));
  },
  async update(id, change) {
    return await (db as any).transaction(async (tx: any) => {
      const [row] = await tx.select().from(users).where(eq(users.id, id)).limit(1).for("update");
      if (!row) return null;
      const patch = change(row as Person);
      if (patch) await tx.update(users).set(patch as any).where(eq(users.id, id));
      return { ...(row as Person), ...(patch ?? {}) } as Person;
    });
  },
  async inRoles(roles) {
    const cols = [(users as any).role, (users as any).accountType].filter(Boolean);
    if (!cols.length || !roles.length) return [];
    return (await db.select().from(users).where(or(...cols.map((c: any) => inArray(c, roles)))).limit(100)) as Person[];
  },
};
let store: Store = tableStore;
/** Tests only: read and write rows somewhere else. */
export function __setStore(s: Store | null): void { store = s ?? tableStore; }
export function readPerson(id: string): Promise<Person | null> { return store.read(id); }
/** One change worked out from the row as it is now (see `Store.update`). */
async function change(id: string, fn: (fresh: Person) => Record<string, unknown> | null): Promise<Person | null> {
  if (store.update) return store.update(id, fn);
  const fresh = await store.read(id);
  if (!fresh) return null;
  const patch = fn(fresh);
  if (patch) await store.write(id, patch);
  return { ...fresh, ...(patch ?? {}) } as Person;
}

const secret = () => process.env.NEXTAUTH_SECRET || "dev-secret";
const mac = (text: string) => createHmac("sha256", secret()).update(text).digest("hex");
const at = (v: unknown) => (v ? new Date(v as string).getTime() : 0);
function same(a: string, b: string): boolean {
  const x = Buffer.from(String(a)), y = Buffer.from(String(b));
  return x.length === y.length && timingSafeEqual(x, y);
}

// ── The refusal the sign-in form reads ─────────────────────────────────────

/** Why a sign-in stopped short of a session. It travels as the `error` that
 *  next-auth hands the form, so it is one JSON string. */
export interface Refusal {
  code: "SIGN_IN_PAUSED" | "TWO_STEP_REQUIRED" | "TWO_STEP_WRONG" | "TWO_STEP_EXPIRED" | "TWO_STEP_TOO_MANY" | "AUTHENTICATOR_ENROL"
    | "AUTHENTICATOR_UNREADABLE" | "SIGN_IN_UNAVAILABLE" | "APP_ACCESS";
  /** APP_ACCESS: the app is for other people in the organisation; where this
   *  one asks to be let in, and the same in words. */
  at?: string;
  message?: string;
  /** AUTHENTICATOR_ENROL: the ticket the form fetches the set-up with
   *  (POST /api/auth/authenticator { setup }) — the secret and the backup codes
   *  travel in that answer's body, never in this error, which next-auth puts
   *  in an address. */
  setup?: string;
  /** TWO_STEP_*: which code is wanted — one emailed (said as absent) or one
   *  from the person's authenticator app, where a backup code is taken too. */
  method?: "authenticator";
  /** `enrolling` on a TWO_STEP_WRONG: the code that was to confirm a new app,
   *  so the form stays on the set-up. */
  enrolling?: boolean;
  /** After a sign-in link, which is spent once: what the next try carries in
   *  place of the link, to finish the same sign-in (ten minutes). */
  pending?: string;
  /** SIGN_IN_PAUSED: when sign-in opens again (epoch ms). */
  until?: number;
  /** TWO_STEP_*: where the code went. */
  sentTo?: string;
  /** TWO_STEP_REQUIRED: a code was sent moments ago; another in this many seconds. */
  wait?: number;
  /** The code could not be emailed (no email service), in words. */
  notice?: string;
  /** TWO_STEP_WRONG: tries left on this code. */
  left?: number;
}
export class SignInRefused extends Error {
  constructor(r: Refusal) { super(JSON.stringify(r)); this.name = "SignInRefused"; }
}
/** The form's side: the refusal inside next-auth's `error`, or null for any other error. */
export function refusalOf(error: unknown): Refusal | null {
  if (typeof error !== "string" || !error.startsWith("{")) return null;
  try {
    const r = JSON.parse(error);
    return r && typeof r.code === "string" ? (r as Refusal) : null;
  } catch { return null; }
}

// ── Pause ──────────────────────────────────────────────────────────────────

/** When sign-in opens again for this person, or null when it is open. */
export function pausedUntil(p: Person, now = Date.now()): number | null {
  const until = at(p.signInPausedUntil);
  return until > now ? until : null;
}

/** A wrong password: counted; the fifth in a row pauses sign-in. */
export async function passwordFailed(p: Person, now = Date.now()): Promise<{ pausedUntil: number | null; left: number }> {
  let out = { pausedUntil: null as number | null, left: PAUSE_AFTER };
  await change(p.id, (fresh) => {
    const failed = Number(fresh.failedSignIns ?? 0) + 1;
    if (failed >= PAUSE_AFTER) {
      const until = now + PAUSE_MS;
      // The count starts again once the pause ends: five more tries, not one.
      out = { pausedUntil: until, left: 0 };
      return { failedSignIns: 0, signInPausedUntil: new Date(until) };
    }
    out = { pausedUntil: null, left: PAUSE_AFTER - failed };
    return { failedSignIns: failed };
  });
  // THE ROLES THE PERSON'S RULE NAMES ARE TOLD (`pauseAlertRoles`).
  if (out.pausedUntil) await tellOfPause(p, out.pausedUntil, now);
  return out;
}

/** A SIGN-IN THAT WENT THROUGH, every step of it: the counts back to nought.
 *  Called only once the second step (an authenticator, an emailed code) has
 *  passed too — a right password alone resets nothing, or a password and a
 *  stream of guessed codes would never reach the pause. */
export async function passwordPassed(p: Person): Promise<void> {
  const patch: Record<string, unknown> = {};
  if (Number(p.failedSignIns ?? 0) || p.signInPausedUntil) Object.assign(patch, { failedSignIns: 0, signInPausedUntil: null });
  if (Number(p.authenticatorFailures ?? 0)) patch.authenticatorFailures = 0;
  if (Object.keys(patch).length) await store.write(p.id, patch);
}

/** A wrong authenticator or backup code: counted apart from wrong passwords
 *  (`authenticatorFailures`), and a right password does not set it back; the
 *  fifth in a row pauses sign-in for the address as five wrong passwords do. */
export async function secondFactorFailed(p: Person, now = Date.now()): Promise<{ pausedUntil: number | null; left: number }> {
  let out = { pausedUntil: null as number | null, left: PAUSE_AFTER };
  await change(p.id, (fresh) => {
    const failed = codeFailures(fresh, now) + 1;
    if (failed >= PAUSE_AFTER) {
      const until = now + PAUSE_MS;
      out = { pausedUntil: until, left: 0 };
      // Kept at PAUSE_AFTER while the pause lasts: a password reset does not lift it.
      return { authenticatorFailures: PAUSE_AFTER, signInPausedUntil: new Date(until) };
    }
    out = { pausedUntil: null, left: PAUSE_AFTER - failed };
    return { authenticatorFailures: failed };
  });
  if (out.pausedUntil) await tellOfPause(p, out.pausedUntil, now);
  return out;
}

// ── Codes ──────────────────────────────────────────────────────────────────

/** The stored form of a code: keyed by the app's secret, the person and the
 *  purpose, so a leaked row cannot be turned back into the code by trying a
 *  million, nor a reset code spent on a sign-in. */
export function codeDigest(id: string, purpose: CodeFor, code: string): string {
  return mac(`code:${id}:${purpose}:${code}`);
}

/** A fresh code for `purpose`, its digest on the row — or how long to wait
 *  when one for the same purpose went out under thirty seconds ago. */
export async function issueCode(p: Person, purpose: CodeFor, now = Date.now()): Promise<{ code: string } | { wait: number }> {
  const last = at(p.signInCodeSentAt);
  if (p.signInCodeFor === purpose && now - last < RESEND_MS) return { wait: Math.ceil((RESEND_MS - (now - last)) / 1000) };
  const code = String(randomInt(0, 1_000_000)).padStart(6, "0");
  await store.write(p.id, {
    signInCodeHash: codeDigest(p.id, purpose, code), signInCodeFor: purpose,
    signInCodeExpiresAt: new Date(now + CODE_TTL_MS), signInCodeSentAt: new Date(now), signInCodeAttempts: 0,
  });
  return { code };
}

const MAIL: Record<CodeFor, { subject: (c: string) => string; body: (c: string) => string }> = {
  sign_in: {
    subject: (c) => `${c} is your sign-in code`,
    body: (c) => `Your sign-in code is ${c}. It expires in 10 minutes. If you did not just enter your password, change it now.`,
  },
  reset: {
    subject: (c) => `${c} is your password reset code`,
    body: (c) => `Your password reset code is ${c}. It expires in 10 minutes. If you did not ask to reset your password, ignore this email.`,
  },
  two_step: {
    subject: (c) => `${c} is your verification code`,
    body: (c) => `Your code to change two-step sign-in is ${c}. It expires in 10 minutes.`,
  },
  access: {
    subject: (c) => `${c} is your verification code`,
    body: (c) => `Your code to confirm this address is ${c}. It expires in 10 minutes. If you did not just sign in, ignore this email.`,
  },
};

/** Issue a code and email it to the person's own address, by the step a
 *  process sends with. `notice` says it was not emailed, when it was not. */
export async function sendCode(p: Person, purpose: CodeFor, now = Date.now()): Promise<{ sentTo: string; wait?: number; notice?: string }> {
  const issued = await issueCode(p, purpose, now);
  if ("wait" in issued) return { sentTo: p.email, wait: issued.wait };
  const kind = purpose === "sign_in" ? "sign_in_code" : purpose === "reset" ? "password_reset" : "two_step_code";
  const notice = await mailTo(p.email, MAIL[purpose].subject(issued.code), MAIL[purpose].body(issued.code), true, "code",
                              { type: kind, vars: { code: issued.code, content: MAIL[purpose].body("this code").replace(/^Your (.*?) is this code\. /, "Enter this code to finish. ") } });
  return { sentTo: p.email, ...(notice ? { notice } : {}) };
}

/** An email by the step a process sends with; why it did not go, or null.
 *  `own`: to the person's own address, about their own sign-in. */
/** `mail.type`: which kind of email this is, for the owner's design (Forge's
 *  email designer); `mail.vars`: the code or link it carries, which the design
 *  may show on its own. */
async function mailTo(to: string, subject: string, body: string, own: boolean, what = "email",
                      mail: { type?: string; vars?: Record<string, string> } = {}): Promise<string | null> {
  const wf = await import("@/lib/workflows");
  wf.registerDefaultActions();
  const send = wf.getActionHandler("send_email");
  const none = `the ${what} could not be sent: no email service is connected`;
  if (!send) return none;
  const out: any = await send({ to, ...(own ? { toTheirOwnAddress: true } : {}), __private: true, subject, body,
                                ...(mail.type ? { __mailType: mail.type } : {}), ...(mail.vars ? { __mailVars: mail.vars } : {}) },
                              { input: {}, variables: {}, log: [] } as any);
  return out?.sent ? null : String(out?.notice ?? out?.reason ?? none);
}

export type CodeCheck =
  | { ok: true }
  | { ok: false; code: "NO_CODE" | "EXPIRED" | "TOO_MANY" | "WRONG_CODE" | "MALFORMED"; left?: number };

/** The code entered, against the one in flight for `purpose`. A match spends
 *  it; a wrong one costs a try; a malformed one costs nothing. */
export async function checkCode(p: Person, purpose: CodeFor, entered: unknown, now = Date.now(), opts: { keep?: boolean } = {}): Promise<CodeCheck> {
  const digits = String(entered ?? "").replace(/\D/g, "");
  if (digits.length !== 6) return { ok: false, code: "MALFORMED" };
  if (!p.signInCodeHash || p.signInCodeFor !== purpose) return { ok: false, code: "NO_CODE" };
  if (at(p.signInCodeExpiresAt) < now) return { ok: false, code: "EXPIRED" };
  const tries = Number(p.signInCodeAttempts ?? 0);
  if (tries >= CODE_ATTEMPTS) return { ok: false, code: "TOO_MANY", left: 0 };
  if (!same(codeDigest(p.id, purpose, digits), String(p.signInCodeHash))) {
    await store.write(p.id, { signInCodeAttempts: tries + 1 });
    const left = CODE_ATTEMPTS - tries - 1;
    return left > 0 ? { ok: false, code: "WRONG_CODE", left } : { ok: false, code: "TOO_MANY", left: 0 };
  }
  // `keep`: right, but not spent yet — the caller has more to check first.
  if (opts.keep) return { ok: true };
  await store.write(p.id, { signInCodeHash: null, signInCodeFor: null, signInCodeExpiresAt: null, signInCodeAttempts: 0 });
  return { ok: true };
}

/** A failed check, in words. */
export function codeProblem(c: CodeCheck): string {
  if (c.ok) return "";
  switch (c.code) {
    case "MALFORMED": return "Enter the 6-digit code from the email.";
    case "NO_CODE": return "Ask for a code first.";
    case "EXPIRED": return "That code has expired. Ask for a new one.";
    case "TOO_MANY": return "Too many wrong codes. Ask for a new one.";
    default: return `That code is not right. ${c.left} ${c.left === 1 ? "try" : "tries"} left.`;
  }
}

// ── A trusted browser ──────────────────────────────────────────────────────

/** One cookie per person, so two people sharing a browser each keep theirs. */
export function trustCookieName(p: Person): string {
  return `${sessionCookiePrefix()}.trusted-${mac(`trusted:${p.id}`).slice(0, 12)}`;
}

function trustSignature(p: Person, expires: number): string {
  return mac(`trust:${p.id}:${expires}:${Number(p.sessionVersion ?? 0)}`);
}

/** The cookie that skips the code on this browser for thirty days. Signed
 *  with the app's secret over the person, its expiry and the session
 *  version, so a reset or "sign out other devices" withdraws it. */
export function trustCookie(p: Person, now = Date.now()) {
  const expires = now + TRUST_MS;
  return {
    name: trustCookieName(p),
    value: `${expires}.${trustSignature(p, expires)}`,
    options: { httpOnly: true, sameSite: "lax" as const, path: "/", secure: isSecure(), maxAge: Math.floor(TRUST_MS / 1000) },
  };
}

function cookieValue(header: string, name: string): string | null {
  for (const part of String(header ?? "").split(";")) {
    const i = part.indexOf("=");
    if (i > 0 && part.slice(0, i).trim() === name) return decodeURIComponent(part.slice(i + 1).trim());
  }
  return null;
}

/** This browser was trusted by this person, within thirty days, since their last reset. */
export function trusted(p: Person, cookieHeader: string, now = Date.now()): boolean {
  const value = cookieValue(cookieHeader, trustCookieName(p));
  if (!value) return false;
  const [expires, signature] = value.split(".");
  const exp = Number(expires);
  return Number.isFinite(exp) && exp > now && exp - now <= TRUST_MS && same(signature ?? "", trustSignature(p, exp));
}

/** Set the trusted-browser cookie on the response being written (a route
 *  handler, next-auth's own included). */
export async function trustThisBrowser(p: Person, now = Date.now()): Promise<void> {
  const { cookies } = await import("next/headers");
  const c = trustCookie(p, now);
  (await cookies()).set(c.name, c.value, c.options);
}

// ── Sessions ───────────────────────────────────────────────────────────────

export interface Device { id: string; agent: string; at: string; via: string; seenAt?: string }

/** "Chrome on macOS": enough to recognise a device, nothing more kept. */
export function agentOf(ua: unknown): string {
  const s = String(ua ?? "");
  if (!s) return "";
  const browser = /Edg\//.test(s) ? "Edge" : /OPR\/|Opera/.test(s) ? "Opera" : /Firefox\//.test(s) ? "Firefox"
    : /Chrome\//.test(s) ? "Chrome" : /Safari\//.test(s) ? "Safari" : /node|undici|curl/i.test(s) ? "A script" : "A browser";
  const os = /iPhone|iPad|iOS/.test(s) ? "iOS" : /Android/.test(s) ? "Android" : /Mac OS X|Macintosh/.test(s) ? "macOS"
    : /Windows/.test(s) ? "Windows" : /Linux/.test(s) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

export function devicesOf(p: Person | null): Device[] {
  const list = p?.signedInDevices;
  return Array.isArray(list) ? list.filter((d): d is Device => !!d && typeof d.id === "string") : [];
}

/** A new session: its id on the person's row, newest first, the oldest let go past twenty. */
export async function addDevice(p: Person, how: { agent?: unknown; via: string }, now = Date.now()): Promise<string> {
  const id = randomBytes(12).toString("base64url");
  const fresh: Device = { id, agent: agentOf(how.agent), at: new Date(now).toISOString(), via: how.via };
  await change(p.id, (now) => ({ signedInDevices: [fresh, ...devicesOf(now)].slice(0, DEVICES_KEPT) }));
  return id;
}

/** Signing out: the session's id off the row. */
export async function dropDevice(personId: string, sid: string): Promise<void> {
  await change(personId, (p) => {
    const list = devicesOf(p);
    return list.some((d) => d.id === sid) ? { signedInDevices: list.filter((d) => d.id !== sid) } : null;
  });
}

/** Sign out every other session: only `sid` stays, and the version moves on
 *  so a session from before ids and every trusted browser are withdrawn too. */
export async function keepOnly(p: Person, sid: string): Promise<number> {
  let version = Number(p.sessionVersion ?? 0) + 1;
  await change(p.id, (now) => {
    version = Number(now.sessionVersion ?? 0) + 1;
    return { signedInDevices: devicesOf(now).filter((d) => d.id === sid), sessionVersion: version };
  });
  return version;
}

/** The session is still one this person holds: its id is on their row — or,
 *  a session from before ids, the version it was issued under is current. */
export function stillSignedIn(p: Person | null, t: { sid?: unknown; sv?: unknown }): boolean {
  if (!p) return false;
  if ("isActive" in p && p.isActive === false) return false;
  if (typeof t.sid === "string" && t.sid) return devicesOf(p).some((d) => d.id === t.sid);
  return Number(t.sv ?? 0) === Number(p.sessionVersion ?? 0);
}

/** A password set by a reset code: the pause lifted, every session and
 *  trusted browser withdrawn, the address proven by the code. */
export function afterReset(p: Person, passwordHash: string, now = Date.now()): Record<string, unknown> {
  // A PAUSE THE CODES CAUSED OUTLASTS A NEW PASSWORD: a reset proves the
  // mailbox, not the authenticator (`authenticatorFailures` is left alone).
  const codePause = Number(p.authenticatorFailures ?? 0) >= PAUSE_AFTER && at(p.signInPausedUntil) > now;
  return {
    password: passwordHash, failedSignIns: 0, ...(codePause ? {} : { signInPausedUntil: null }),
    signedInDevices: [], sessionVersion: Number(p.sessionVersion ?? 0) + 1,
    ...("emailVerification" in p ? { emailVerification: provedMark(p.email) } : {}),
  };
}

// ── An address the person has proved is theirs ─────────────────────────────

/** What `emailVerification` holds once a person proved their address: bound to
 *  THAT address with the app's secret. The column may be written like any other
 *  and an address may be changed later; neither makes somebody the holder of a
 *  colleague's address, which is what opens an app that is for some only. */
export function provedMark(email: string): string {
  return `verified:${mac(`address:${String(email).trim().toLowerCase()}`).slice(0, 32)}`;
}
export function addressProved(p: Person): boolean {
  return typeof p.emailVerification === "string" && same(p.emailVerification, provedMark(p.email));
}
/** Remember that a link, a code or their provider proved it. Never stops a sign-in. */
export async function rememberProved(p: Person): Promise<void> {
  if (!("emailVerification" in p) || addressProved(p)) return;
  try { await store.write(p.id, { emailVerification: provedMark(p.email) }); }
  catch (err) { console.warn("[auth] a proved address could not be remembered:", err instanceof Error ? err.message : err); }
}

/** The columns of the users row that are the sign-in's alone: never in a
 *  session, never answered by the data API. A role's own rules (2026-12-08)
 *  add the authenticator's sealed secret, the digests of its backup codes, the
 *  last code step taken and the browsers a person is known on. */
export const SIGN_IN_COLUMNS = [
  "password", "passwordHash", "emailCodeHash", "emailCodeExpiresAt", "emailCodeSentAt", "emailCodeAttempts",
  "signInCodeHash", "signInCodeFor", "signInCodeExpiresAt", "signInCodeSentAt", "signInCodeAttempts",
  "failedSignIns", "signInPausedUntil", "signedInDevices", "sessionVersion",
  "authenticatorSecret", "authenticatorBackupCodes", "authenticatorLastStep", "authenticatorFailures", "knownDevices",
] as const;

// ── A role's own rules: the authenticator ──────────────────────────────────

/** What the authenticator asks of this sign-in: a code (it is on), to be set
 *  up first (the person's rule requires it and it is not on yet), or nothing. */
export function authenticatorStep(p: Person): "code" | "enrol" | null {
  if (p.authenticatorOn === true && p.authenticatorSecret) return "code";
  return ruleFor(p)?.authenticator === "required" ? "enrol" : null;
}

export interface Enrolment { secret: string; uri: string; backupCodes: string[] }

/** SETTING ONE UP: a NEW secret every time it is asked for, and a fresh list
 *  of backup codes whose digests replace any before; only the newest secret
 *  is confirmed. Reusing an unconfirmed secret let anyone who had the password
 *  and saw the set-up once keep a working generator after the real person
 *  confirmed it. Nothing is on until a code from the app confirms it
 *  (`checkAuthenticator(…, enrolling)`). */
export async function beginEnrolment(p: Person): Promise<Enrolment> {
  const secret = authn.newSecret();
  const patch: Record<string, unknown> = { authenticatorOn: false, authenticatorSecret: await authn.sealSecret(secret), authenticatorLastStep: null };
  const backupCodes = authn.newBackupCodes(ruleFor(p)?.backupCodes ?? 10);
  patch.authenticatorBackupCodes = authn.backupCodeDigests(p.id, backupCodes);
  await store.write(p.id, patch);
  return { secret, uri: authn.otpauthUri({ issuer: appName() || "Sign-in", account: p.email, secret }), backupCodes };
}

export type AuthenticatorCheck =
  | { ok: true; via: "app" | "backup"; left?: number }
  | { ok: false; code: "MALFORMED" | "NOT_SET_UP" | "UNREADABLE" | "STALE" }
  | { ok: false; code: "WRONG_CODE"; left: number; pausedUntil: number | null }
  | { ok: false; code: "PAUSED"; pausedUntil: number };

/** Wrong codes so far, as the row keeps them: a pause the codes caused that
 *  is over starts the count again (the row keeps PAUSE_AFTER while it lasts,
 *  so a password reset can tell such a pause from a password one). */
function codeFailures(p: Person, now: number): number {
  const n = Number(p.authenticatorFailures ?? 0);
  return n >= PAUSE_AFTER && at(p.signInPausedUntil) <= now ? 0 : n;
}

/**
 * A code from the app — or, once it is on, a backup code — for this person,
 * worked out IN ONE LOCKED CHANGE of the row as it is now:
 *   - paused now (by another try a moment ago) — refused, nothing checked;
 *   - the secret is not the one this try read (a newer set-up, a reset) —
 *     refused as STALE, nothing counted;
 *   - right: spent (the app's step kept so it is not taken twice, a backup
 *     code off the list) and the wrong-code count back to nought;
 *   - wrong: counted, and the fifth in a row pauses the address.
 * So a burst of tries at once is held to the same five as tries in a row.
 * `enrolling`: the first code, which turns the app on.
 */
export async function checkAuthenticator(p: Person, entered: unknown, now = Date.now(), enrolling = false): Promise<AuthenticatorCheck> {
  if (!p.authenticatorSecret) return { ok: false, code: "NOT_SET_UP" };
  // A SECRET THAT CANNOT BE OPENED (the app's key changed) is no wrong code:
  // nobody could give a right one. It needs setting up again, by a reset.
  const secret = await authn.openSecret(p.authenticatorSecret);
  if (!secret) return { ok: false, code: "UNREADABLE" };
  const backup = !enrolling && authn.isBackupCode(entered);
  const digits = String(entered ?? "").replace(/\s/g, "");
  if (!backup && !/^\d{6}$/.test(digits)) return { ok: false, code: "MALFORMED" };
  let out: AuthenticatorCheck = { ok: false, code: "STALE" };
  await change(p.id, (fresh) => {
    const paused = at(fresh.signInPausedUntil);
    if (paused > now) { out = { ok: false, code: "PAUSED", pausedUntil: paused }; return null; }
    if (String(fresh.authenticatorSecret ?? "") !== String(p.authenticatorSecret)) { out = { ok: false, code: "STALE" }; return null; }
    if (backup) {
      const rest = authn.spendBackupCode(p.id, fresh.authenticatorBackupCodes, entered);
      if (rest) { out = { ok: true, via: "backup", left: rest.length }; return { authenticatorBackupCodes: rest, authenticatorFailures: 0 }; }
    } else {
      const last = fresh.authenticatorLastStep == null ? null : Number(fresh.authenticatorLastStep);
      const step = authn.checkTotp(secret, digits, now, last);
      if (step !== null) {
        out = { ok: true, via: "app" };
        return { authenticatorLastStep: step, authenticatorFailures: 0, ...(enrolling ? { authenticatorOn: true } : {}) };
      }
    }
    const failed = codeFailures(fresh, now) + 1;
    if (failed >= PAUSE_AFTER) {
      out = { ok: false, code: "WRONG_CODE", left: 0, pausedUntil: now + PAUSE_MS };
      return { authenticatorFailures: PAUSE_AFTER, signInPausedUntil: new Date(now + PAUSE_MS) };
    }
    out = { ok: false, code: "WRONG_CODE", left: PAUSE_AFTER - failed, pausedUntil: null };
    return { authenticatorFailures: failed };
  });
  const o = out as AuthenticatorCheck;
  if (!o.ok && o.code === "WRONG_CODE" && o.pausedUntil) await tellOfPause(p, o.pausedUntil, now);
  return o;
}

/** A fresh list of backup codes for a person whose authenticator is on; the old ones stop working. */
export async function renewBackupCodes(p: Person): Promise<string[]> {
  const codes = authn.newBackupCodes(ruleFor(p)?.backupCodes ?? 10);
  await store.write(p.id, { authenticatorBackupCodes: authn.backupCodeDigests(p.id, codes) });
  return codes;
}

/** The authenticator off and forgotten: turned off where the rule allows, or
 *  reset by someone else (then the person sets one up again). */
export const AUTHENTICATOR_CLEARED = { authenticatorSecret: null, authenticatorOn: false, authenticatorBackupCodes: [], authenticatorLastStep: null };
export async function clearAuthenticator(p: Person): Promise<void> {
  await store.write(p.id, { ...AUTHENTICATOR_CLEARED });
}

/** The person with every role they hold for the rules: the row's, and the one
 *  in every organisation they belong to (`sessionRole`, a list). Throws when
 *  the organisations cannot be read — the caller refuses rather than guess. */
export async function withAllRoles(p: Person): Promise<Person> {
  const stored = p.role || p.accountType || "user";
  const tenancy = await import("@/lib/tenancy");
  // `strict`: memberships that cannot be read throw here, never read as "none".
  const inOrg: any = await (tenancy.resolve as any)({ id: String(p.id), role: stored, activeOrgId: p.activeOrgId ?? null }, { strict: true });
  const roles = [inOrg.role || stored, ...((inOrg.memberships ?? []) as { role?: string }[]).map((m) => String(m.role ?? ""))].filter(Boolean);
  return { ...p, sessionRole: [...new Set(roles)] };
}

// ── Finishing a sign-in that was spent (a sign-in link) ────────────────────

/** What the next try carries, in place of a sign-in link already spent, to
 *  finish the same sign-in: the person, ten minutes, the session version (a
 *  reset withdraws it), signed with the app's secret. It opens the code step
 *  only — the code is still asked. */
/** ONE USE: a ticket names the person's last sign-in, so the sign-in it
 *  finishes (which moves `lastSignInAt` on) spends it. */
/** What a ticket is for: finishing a spent sign-in link, or fetching the
 *  set-up of an authenticator after a right password or link, or asking to be
 *  let in to an app that is for others — one is not another. */
export type TicketFor = "link" | "setup" | "access";
function ticketMac(p: Person, exp: string | number, purpose: TicketFor): string {
  return mac(`pending:${purpose}:${p.id}:${exp}:${Number(p.sessionVersion ?? 0)}:${at(p.lastSignInAt)}`);
}
export function pendingTicket(p: Person, now = Date.now(), purpose: TicketFor = "link"): string {
  const exp = now + CODE_TTL_MS;
  return `${p.id}.${exp}.${ticketMac(p, exp, purpose)}`;
}

/** The person a ticket was made for, while it holds; else null. */
export async function pendingPerson(ticket: unknown, now = Date.now(), purpose: TicketFor = "link"): Promise<Person | null> {
  const [id, exp, sig] = String(ticket ?? "").split(".");
  if (!id || !sig || !(Number(exp) > now) || Number(exp) - now > CODE_TTL_MS) return null;
  const p = await store.read(id);
  if (!p) return null;
  return same(sig, ticketMac(p, exp, purpose)) ? p : null;
}

// ── Known browsers and countries, and the alert from a new one ─────────────

export interface KnownDevice { id: string; agent: string; countries: string[]; firstAt: string; lastAt: string }
export const KNOWN_DEVICES_KEPT = 20;
const DEVICE_COOKIE_MS = 400 * 24 * 60 * 60_000;

/** This browser's own long-lived mark: random, httpOnly; only its keyed digest is kept on the row. */
export function deviceCookieName(): string {
  return `${sessionCookiePrefix()}.device`;
}

export function knownDevicesOf(p: Person | null): KnownDevice[] {
  const list = p?.knownDevices;
  return Array.isArray(list) ? list.filter((d): d is KnownDevice => !!d && typeof d.id === "string") : [];
}

/** This sign-in against what the person's row knows: is the browser new, is
 *  the country new, and the list as it is to be kept. A person with no list
 *  yet is "first": remembered, not alerted (every account would be alerted
 *  the first time the rule held for it). */
export function noticeDevice(p: Person, browser: string, country: string | null, agent: string, now = Date.now()):
  { known: KnownDevice[]; newBrowser: boolean; newCountry: boolean; first: boolean } {
  const known = knownDevicesOf(p);
  const id = mac(`device:${browser}`).slice(0, 32);
  const at = new Date(now).toISOString();
  const c = country ? country.toUpperCase() : null;
  const hit = known.find((d) => d.id === id);
  const newCountry = !!c && !known.some((d) => d.countries.includes(c));
  const entry: KnownDevice = hit
    ? { ...hit, agent: agent || hit.agent, lastAt: at, countries: c && !hit.countries.includes(c) ? [...hit.countries, c].slice(-10) : hit.countries }
    : { id, agent, countries: c ? [c] : [], firstAt: at, lastAt: at };
  return { known: [entry, ...known.filter((d) => d.id !== id)].slice(0, KNOWN_DEVICES_KEPT),
           newBrowser: !hit, newCountry, first: known.length === 0 };
}

/** The country a request came from, when the host says (Vercel, Cloudflare). */
export function countryOf(h: { get(name: string): string | null } | null | undefined): string | null {
  const v = String(h?.get("x-vercel-ip-country") || h?.get("cf-ipcountry") || "").trim().toUpperCase();
  return /^[A-Z]{2}$/.test(v) && v !== "XX" ? v : null;
}

/**
 * A SIGN-IN THAT WENT THROUGH, every way in alike: when (`lastSignInAt`), and
 * — where the person's rule asks (`newDeviceAlert`) — the browser and country
 * remembered and the person emailed when either is new. Never stops a sign-in.
 */
export async function rememberSignIn(p: Person, now = Date.now()): Promise<{ alerted: boolean; notice?: string }> {
  try {
    if ("lastSignInAt" in (users as unknown as Record<string, unknown>)) await store.write(p.id, { lastSignInAt: new Date(now) });
  } catch (err) {
    console.warn("[auth] when the person last signed in could not be written:", err instanceof Error ? err.message : err);
  }
  if (!ruleFor(p)?.newDeviceAlert) return { alerted: false };
  try {
    const { cookies, headers } = await import("next/headers");
    const jar = await cookies(), h = await headers();
    let browser = jar.get(deviceCookieName())?.value ?? "";
    if (!/^[A-Za-z0-9_-]{16,64}$/.test(browser)) {
      browser = randomBytes(18).toString("base64url");
      jar.set(deviceCookieName(), browser, { httpOnly: true, sameSite: "lax", path: "/", secure: isSecure(), maxAge: Math.floor(DEVICE_COOKIE_MS / 1000) });
    }
    const country = countryOf(h);
    const agent = agentOf(h.get("user-agent"));
    let seen: ReturnType<typeof noticeDevice> | null = null;
    await change(p.id, (fresh) => { seen = noticeDevice(fresh, browser, country, agent, now); return { knownDevices: seen.known }; });
    const s = seen as ReturnType<typeof noticeDevice> | null;
    if (!s || s.first || (!s.newBrowser && !s.newCountry)) return { alerted: false };
    const app = appName() || "your account";
    const where = [agent || "a browser", country ? `in ${country}` : ""].filter(Boolean).join(" ");
    const when = new Date(now).toISOString().replace("T", " ").slice(0, 16) + " UTC";
    const notice = await mailTo(p.email, `New sign-in to ${app}`,
      `Your account was signed in to from ${s.newBrowser ? "a browser" : "a country"} not seen before: ${where}, at ${when}. ` +
      "If this was you, there is nothing to do. If it was not, reset your password now and tell your administrator.", true,
      "email", { type: "new_device" });
    if (notice) console.warn(`[auth] a new-device alert was not emailed: ${notice}`);
    return { alerted: !notice, ...(notice ? { notice } : {}) };
  } catch (err) {
    console.warn("[auth] the browser could not be remembered:", err instanceof Error ? err.message : err);
    return { alerted: false };
  }
}

// ── The roles told when a sign-in pauses ───────────────────────────────────

/** A sign-in paused: a notification to each role the person's rule names
 *  (`pauseAlertRoles`) — the bell of everyone in it — and an email to each of
 *  them where one can be sent. It names the account and when it opens again,
 *  and links nowhere. Never stops the pause. */
export const PAUSE_MAILS_PER_ROLE_PER_HOUR = 10;
const pauseTold = new Map<string, number>();
/** And at most so many bell notifications per role an hour. */
export const PAUSE_NOTES_PER_ROLE_PER_HOUR = 10;
const roleMailed = new Map<string, { hour: number; n: number }>();
const roleNoted = new Map<string, { hour: number; n: number }>();
/** Tests only: forget who was told. */
export function __forgetPauseAlerts(): void { pauseTold.clear(); roleMailed.clear(); roleNoted.clear(); }
function within(counts: Map<string, { hour: number; n: number }>, cap: number, role: string, now: number): boolean {
  const hour = Math.floor(now / 3_600_000);
  const seen = counts.get(role);
  const n = seen && seen.hour === hour ? seen.n : 0;
  if (n >= cap) return false;
  counts.set(role, { hour, n: n + 1 });
  return true;
}
const mayMailRole = (role: string, now: number) => within(roleMailed, PAUSE_MAILS_PER_ROLE_PER_HOUR, role, now);

export async function tellOfPause(p: Person, until: number, now = Date.now()): Promise<{ told: number; mailed: number }> {
  const roles = ruleFor(p)?.pauseAlertRoles ?? [];
  if (!roles.length) return { told: 0, mailed: 0 };
  // ONCE PER PAUSE: a pause already told of is not told again.
  if ((pauseTold.get(p.id) ?? 0) > now) return { told: 0, mailed: 0 };
  if (pauseTold.size > 5000) pauseTold.clear();
  pauseTold.set(p.id, until);
  const title = "A sign-in was paused";
  const message = `Sign-in for ${p.email} was paused after ${PAUSE_AFTER} wrong attempts in a row. It opens again at `
    + `${new Date(until).toISOString().replace("T", " ").slice(0, 16)} UTC.`;
  let told = 0, mailed = 0;
  try {
    const schema: any = await import("@/db/schema");
    const table = schema.forgeNotifications;
    if (table) {
      for (const role of roles) {
        if (!within(roleNoted, PAUSE_NOTES_PER_ROLE_PER_HOUR, role, now)) continue;
        await (db as any).insert(table).values({ title, message, userId: null, role, type: "warning", read: false });
        told++;
      }
    }
  } catch (err) {
    console.warn("[auth] the pause could not be notified:", err instanceof Error ? err.message : err);
  }
  try {
    // AT MOST SO MANY EMAILS PER ROLE AN HOUR: a run of pauses (a script
    // trying addresses) fills nobody's inbox; the notifications still say it.
    const people = store.inRoles ? await store.inRoles(roles) : [];
    for (const who of people) {
      if (!who.email || who.id === p.id || ("isActive" in who && who.isActive === false)) continue;
      const role = roles.find((r) => [who.role, who.accountType].some((x) => String(x) === r));
      if (!role || !mayMailRole(role, now)) continue;
      if (!(await mailTo(String(who.email), title, message, false, "email", { type: "sign_in_paused" }))) mailed++;
    }
  } catch (err) {
    console.warn("[auth] the pause could not be emailed:", err instanceof Error ? err.message : err);
  }
  return { told, mailed };
}

// ── How long a session lasts ───────────────────────────────────────────────

/** When this session was last active, as the person's row keeps it (epoch ms). */
export function seenAtOf(p: Person | null, sid: string): number | null {
  const d = devicesOf(p).find((x) => x.id === sid);
  const t = d ? new Date((d as Device).seenAt ?? d.at).getTime() : NaN;
  return Number.isFinite(t) ? t : null;
}

/** When this session signed in, as the row keeps it (epoch ms). */
export function signedInAtOf(p: Person | null, sid: string): number | null {
  const d = devicesOf(p).find((x) => x.id === sid);
  const t = d ? new Date(d.at).getTime() : NaN;
  return Number.isFinite(t) ? t : null;
}

/** Activity on a session, on the row: what an idle limit is measured from. */
export async function touch(personId: string, sid: string, now = Date.now()): Promise<void> {
  await change(personId, (p) => {
    const list = devicesOf(p);
    if (!list.some((d) => d.id === sid)) return null;
    return { signedInDevices: list.map((d) => (d.id === sid ? { ...d, seenAt: new Date(now).toISOString() } : d)) };
  });
}
