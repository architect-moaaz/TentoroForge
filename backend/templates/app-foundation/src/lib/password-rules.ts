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
 * Safe in the browser: it reads only the projected policy.
 *
 * Forge runtime — do not remove.
 */
import * as policyModule from "@/lib/sign-in-policy";

export interface PasswordRules { minLength: number; maxLength: number; upper: boolean; lower: boolean; number: boolean; symbol: boolean }

export const DEFAULT_PASSWORD_RULES: PasswordRules = {
  minLength: 8, maxLength: 128, upper: false, lower: false, number: false, symbol: false,
};

export function passwordRules(): PasswordRules {
  const said = (policyModule as unknown as { SIGN_IN?: { passwordRules?: Partial<PasswordRules> } }).SIGN_IN?.passwordRules;
  const r: PasswordRules = { ...DEFAULT_PASSWORD_RULES, ...(said ?? {}) };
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

/** What is wrong with this password, in words; null when it meets every rule. */
export function passwordProblem(password: string, rules: PasswordRules = passwordRules()): string | null {
  const pw = String(password ?? "");
  if ([...pw].length > rules.maxLength) return `Choose a password of at most ${rules.maxLength} characters.`;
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
  return `At least ${rules.minLength} characters${tail}.`;
}
