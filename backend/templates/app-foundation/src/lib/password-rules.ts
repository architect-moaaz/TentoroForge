/**
 * WHAT A PASSWORD MUST BE — one check, on every route that sets one.
 *
 * DITANS's sign-up page asked for eight characters with an uppercase letter,
 * a number and a symbol, while /api/auth/signup took any six (2026-12-01): a
 * rule a page shows is a hint until the server holds it too. Sign-up, the
 * invited person's set-password and the password reset all call
 * `passwordProblem`; a form may call it as well, so both say the same thing.
 * The rules are the Blueprint's (`signIn.passwordRules`, projected into
 * sign-in-policy.ts); an app projected before they existed gets the defaults.
 *
 * A ROLE MAY HAVE ITS OWN (`signIn.roleRules[].passwordRules`, 2026-12-08):
 * `passwordRules(role)` answers the rules of the person's role, else the
 * app's. Two more checks are theirs to ask for: `notPersonal` (not the
 * person's name or the part of their email before the @) and `leakCheck` (not
 * a password already found in a breach — asked of the public range lookup by
 * the first five characters of its SHA-1 only; unreachable, the password is
 * let through and the miss logged). `passwordRefusal` runs every check a
 * route must, the lookup included.
 *
 * Safe in the browser: it reads only the projected policy.
 *
 * Forge runtime — do not remove.
 */
import * as policyModule from "@/lib/sign-in-policy";
import { ruleFor, strictestPassword } from "@/lib/sign-in-rules";

export interface PasswordRules {
  minLength: number; maxLength: number; upper: boolean; lower: boolean; number: boolean; symbol: boolean;
  leakCheck?: boolean; notPersonal?: boolean;
}
/** Whose password it is, for the rules of their role and `notPersonal`. */
export interface PasswordOwner { email?: string | null; name?: string | null; role?: string | null; accountType?: string | null }

export const DEFAULT_PASSWORD_RULES: PasswordRules = {
  minLength: 8, maxLength: 128, upper: false, lower: false, number: false, symbol: false,
};

/** The app's rules — and, given a role (or the person), that role's own on
 *  top: the stricter of each, so a role's rules tighten the app's, never loosen them. */
export function passwordRules(who?: string | string[] | PasswordOwner | null): PasswordRules {
  const own = who ? ruleFor(who as any)?.passwordRules : undefined;
  const app = (policyModule as unknown as { SIGN_IN?: { passwordRules?: Partial<PasswordRules> } }).SIGN_IN?.passwordRules;
  const base: PasswordRules = { ...DEFAULT_PASSWORD_RULES, ...(app ?? {}) };
  const r: PasswordRules = own ? strictestPassword(base, own) : base;
  const min = Math.max(6, Math.min(Number(r.minLength) || DEFAULT_PASSWORD_RULES.minLength, 128));
  return { ...r, minLength: min, maxLength: Math.max(min, Number(r.maxLength) || DEFAULT_PASSWORD_RULES.maxLength) };
}

/** Each rule and whether this password meets it, in the order a form lists them. */
export function passwordChecks(password: string, rules: PasswordRules = passwordRules()): { rule: string; met: boolean }[] {
  const pw = String(password ?? "");
  const checks = [{ rule: `${rules.minLength}+ characters`, met: [...pw].length >= rules.minLength }];
  if (rules.upper) checks.push({ rule: "an uppercase letter", met: /\p{Lu}/u.test(pw) });
  if (rules.lower) checks.push({ rule: "a lowercase letter", met: /\p{Ll}/u.test(pw) });
  if (rules.number) checks.push({ rule: "a number", met: /\p{Nd}/u.test(pw) });
  if (rules.symbol) checks.push({ rule: "a symbol", met: /[^\p{L}\p{Nd}\s]/u.test(pw) });
  return checks;
}

/** The words of a person a password must not hold (`notPersonal`): the part
 *  of their email before the @ and each part of their name, three letters or more. */
export function personalWords(who: PasswordOwner | null | undefined): string[] {
  const words = new Set<string>();
  const local = String(who?.email ?? "").split("@")[0].toLowerCase();
  if (local.length >= 3) words.add(local);
  for (const part of [local, String(who?.name ?? "")].join(" ").toLowerCase().split(/[^\p{L}\p{Nd}]+/u)) {
    if ([...part].length >= 3) words.add(part);
  }
  return [...words];
}

/** What is wrong with this password, in words; null when it meets every rule.
 *  `who` adds the "not your name or email" check where the rules ask for it. */
export function passwordProblem(password: string, rules: PasswordRules = passwordRules(), who?: PasswordOwner | null): string | null {
  const pw = String(password ?? "");
  if ([...pw].length > rules.maxLength) return `Choose a password of at most ${rules.maxLength} characters.`;
  if (rules.notPersonal && who) {
    const lower = pw.toLowerCase();
    if (personalWords(who).some((w) => lower.includes(w))) return "Choose a password that does not contain your name or email address.";
  }
  const missing = passwordChecks(pw, rules).filter((c) => !c.met);
  if (missing.length === 0) return null;
  const needs = [`at least ${rules.minLength} characters`, ...passwordChecks(pw, rules).slice(1).map((c) => c.rule)];
  const list = needs.length === 1 ? needs[0] : `${needs.slice(0, -1).join(", ")} and ${needs[needs.length - 1]}`;
  return `Choose a password with ${list}.`;
}

/** The rules as a form's hint: "At least 8 characters, with a number and a symbol." */
export function passwordHint(rules: PasswordRules = passwordRules()): string {
  const extra = passwordChecks("", rules).slice(1).map((c) => c.rule);
  const tail = extra.length === 0 ? "" : `, with ${extra.length === 1 ? extra[0] : `${extra.slice(0, -1).join(", ")} and ${extra[extra.length - 1]}`}`;
  const not = [rules.notPersonal ? "your name or email" : "", rules.leakCheck ? "a password known from a data breach" : ""].filter(Boolean);
  return `At least ${rules.minLength} characters${tail}.` + (not.length ? ` Not ${not.join(", nor ")}.` : "");
}

// ── A password already leaked ───────────────────────────────────────────────

/** Where the range lookup asks; a test points it elsewhere. */
export const LEAK_RANGE_URL = "https://api.pwnedpasswords.com/range/";

async function sha1Hex(text: string): Promise<string> {
  const digest = await globalThis.crypto.subtle.digest("SHA-1", new TextEncoder().encode(text));
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("").toUpperCase();
}

/** Found in a known breach: true / false, or null when the lookup could not be
 *  asked (then the caller lets the password through). Only the first five
 *  characters of the SHA-1 leave; the rest is matched here. */
export async function passwordLeaked(password: string, opts: { fetch?: typeof fetch; timeoutMs?: number } = {}): Promise<boolean | null> {
  try {
    const hash = await sha1Hex(String(password ?? ""));
    const ask = opts.fetch ?? globalThis.fetch;
    const res = await ask(LEAK_RANGE_URL + hash.slice(0, 5), {
      headers: { "Add-Padding": "true" },
      signal: AbortSignal.timeout(opts.timeoutMs ?? 4000),
    } as RequestInit);
    if (!res.ok) throw new Error(`the range lookup answered ${res.status}`);
    const rest = hash.slice(5);
    for (const line of (await res.text()).split(/\r?\n/)) {
      const [suffix, count] = line.trim().split(":");
      if (suffix === rest && Number(count) > 0) return true;
    }
    return false;
  } catch (err) {
    console.warn("[auth] the known-leak check could not be made; the password is let through:", err instanceof Error ? err.message : err);
    return null;
  }
}

/** EVERY CHECK A ROUTE THAT SETS A PASSWORD MAKES: the rules of the person's
 *  role (else the app's), not their name or email when asked, not a leaked
 *  password when asked. The problem in words, or null. */
export async function passwordRefusal(password: string, who?: PasswordOwner | null, opts: { fetch?: typeof fetch } = {}): Promise<string | null> {
  const rules = passwordRules(who ?? undefined);
  const problem = passwordProblem(password, rules, who);
  if (problem) return problem;
  if (rules.leakCheck && (await passwordLeaked(password, opts)) === true) {
    return "That password has appeared in a known data breach. Choose another.";
  }
  return null;
}
