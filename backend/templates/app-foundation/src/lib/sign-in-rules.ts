/**
 * SIGN-IN RULES PER ROLE (`signIn.roleRules`, projected into sign-in-policy.ts
 * by role NAME). A back office signs in more strictly than the people it
 * serves: an authenticator app, its own password rules, a session that ends
 * after so many hours and after so long idle, an email from a new device, and
 * the roles told when a sign-in pauses.
 *
 * A person is held by EVERY rule naming one of their roles — the role on
 * their row, the account type that stands in for it, and the role their
 * organisation gives them in a multi-organisation app (`sessionRole`) — and
 * where several hold, the strictest of each wins. No rule, or an app
 * projected before rules existed: null, and every caller behaves as it
 * always did.
 *
 * Safe in the browser: it reads only the projected policy.
 *
 * Forge runtime — do not remove.
 */
import * as policyModule from "@/lib/sign-in-policy";

export interface RolePasswordRules {
  minLength: number; maxLength: number; upper: boolean; lower: boolean; number: boolean; symbol: boolean;
  leakCheck?: boolean; notPersonal?: boolean;
}
export interface RoleRule {
  roles: string[];
  authenticator: "off" | "optional" | "required";
  backupCodes: number;
  passwordRules?: RolePasswordRules;
  sessionMaxHours?: number;
  idleMinutes?: number;
  newDeviceAlert?: boolean;
  pauseAlertRoles?: string[];
  /** A company identity provider that enforces its own second factor stands in for the authenticator. */
  ssoSatisfiesAuthenticator?: boolean;
}

type Policy = { roleRules?: RoleRule[]; appName?: string };
const policy = (): Policy => ((policyModule as unknown as { SIGN_IN?: Policy }).SIGN_IN ?? {});

/** Every rule the application declares (none: an empty list). */
export function roleRules(): RoleRule[] {
  const list = policy().roleRules;
  return Array.isArray(list) ? list.filter((r) => r && Array.isArray(r.roles)) : [];
}

/** The application's name as an authenticator app shows it. */
export function appName(): string {
  return String(policy().appName ?? "").trim();
}

/** The roles a person holds for these rules: the role, the account type that
 *  stands in for it where the users table has no role, and the role the
 *  session resolved in their organisation (`sessionRole`, or a token's `baseRole`). */
export function rolesOf(who: { role?: unknown; accountType?: unknown; sessionRole?: unknown; baseRole?: unknown } | null | undefined): string[] {
  const out: string[] = [];
  // `sessionRole` may be a list: the role in every organisation the person belongs to.
  for (const v of [who?.role, who?.accountType, who?.sessionRole, who?.baseRole].flat()) if (typeof v === "string" && v && !out.includes(v)) out.push(v);
  return out;
}

/** Two sets of password rules as one: the stricter of each. A role's rules
 *  tighten the app's, never loosen them. */
export function strictestPassword(a: RolePasswordRules, b: RolePasswordRules | null | undefined): RolePasswordRules {
  if (!b) return a;
  const minLength = Math.max(a.minLength, b.minLength);
  return {
    minLength, maxLength: Math.max(minLength, Math.min(a.maxLength, b.maxLength)),
    upper: !!(a.upper || b.upper), lower: !!(a.lower || b.lower), number: !!(a.number || b.number), symbol: !!(a.symbol || b.symbol),
    ...(a.leakCheck || b.leakCheck ? { leakCheck: true } : {}), ...(a.notPersonal || b.notPersonal ? { notPersonal: true } : {}),
  };
}

/** What a rule asks that a session was not issued under: an authenticator it
 *  never passed, or limits it carries no sign-in time for. Null when it holds. */
export function beyond(rule: RoleRule | null, t: { mfa?: unknown; sat?: unknown }): "authenticator" | "limits" | null {
  if (!rule) return null;
  if (rule.authenticator === "required" && t.mfa !== true) return "authenticator";
  if ((rule.idleMinutes || rule.sessionMaxHours) && !Number(t.sat)) return "limits";
  return null;
}

const STRENGTH = { off: 0, optional: 1, required: 2 } as const;

/** Several rules holding one person, as one: the strongest authenticator, the
 *  most backup codes, the shortest session and idle time, any alert, every
 *  role told, an identity provider accepted only if every rule accepts it, and
 *  the strictest of each password rule. */
export function strictest(rules: RoleRule[]): RoleRule | null {
  if (!rules.length) return null;
  if (rules.length === 1) return rules[0];
  const min = (xs: (number | undefined)[]) => { const v = xs.filter((x): x is number => typeof x === "number" && x > 0); return v.length ? Math.min(...v) : undefined; };
  const auth = rules.map((r) => r.authenticator).reduce((a, b) => (STRENGTH[b] > STRENGTH[a] ? b : a), "off" as RoleRule["authenticator"]);
  const pws = rules.map((r) => r.passwordRules).filter((x): x is RolePasswordRules => !!x);
  const out: RoleRule = { roles: [...new Set(rules.flatMap((r) => r.roles))], authenticator: auth,
    backupCodes: Math.max(...rules.map((r) => Number(r.backupCodes) || 0)) };
  if (pws.length) out.passwordRules = pws.reduce((a, b) => strictestPassword(a, b));
  const maxH = min(rules.map((r) => r.sessionMaxHours)), idle = min(rules.map((r) => r.idleMinutes));
  if (maxH) out.sessionMaxHours = maxH;
  if (idle) out.idleMinutes = idle;
  if (rules.some((r) => r.newDeviceAlert)) out.newDeviceAlert = true;
  const told = [...new Set(rules.flatMap((r) => r.pauseAlertRoles ?? []))];
  if (told.length) out.pauseAlertRoles = told;
  if (rules.every((r) => r.ssoSatisfiesAuthenticator)) out.ssoSatisfiesAuthenticator = true;
  return out;
}

/** The rule that holds a person, or null. */
/** A person (their row or session user), a role, or several roles. */
export type RoleHolder = { role?: unknown; accountType?: unknown } | Record<string, any> | string | string[] | null | undefined;

export function ruleFor(who: RoleHolder): RoleRule | null {
  const roles = typeof who === "string" ? [who] : Array.isArray(who) ? who.map(String) : rolesOf(who as { role?: unknown; accountType?: unknown });
  if (!roles.length) return null;
  const lower = roles.map((r) => r.toLowerCase());
  return strictest(roleRules().filter((r) => r.roles.some((x) => lower.includes(String(x).toLowerCase()))));
}

/** "off" | "optional" | "required" for a person. */
export function authenticatorFor(who: RoleHolder): RoleRule["authenticator"] {
  const a = ruleFor(who)?.authenticator;
  return a === "optional" || a === "required" ? a : "off";
}

/** Why a session is over, or null while it holds. `signedInAt` is when the
 *  sign-in happened, `seenAt` the last activity on it (epoch ms). */
export function sessionOver(rule: RoleRule | null, t: { signedInAt?: number | null; seenAt?: number | null }, now = Date.now()):
  "expired" | "idle" | null {
  if (!rule) return null;
  const signedIn = Number(t.signedInAt ?? 0);
  if (rule.sessionMaxHours && signedIn > 0 && now - signedIn >= rule.sessionMaxHours * 3_600_000) return "expired";
  const seen = Math.max(Number(t.seenAt ?? 0), signedIn);
  if (rule.idleMinutes && seen > 0 && now - seen >= rule.idleMinutes * 60_000) return "idle";
  return null;
}

/** What the browser is told of its session's limits (the SDK's timer), or
 *  null when none holds. */
export function limitsOf(rule: RoleRule | null, signedInAt: number | null | undefined): { idleMinutes?: number; endsAt?: number } | null {
  if (!rule || (!rule.idleMinutes && !rule.sessionMaxHours)) return null;
  return {
    ...(rule.idleMinutes ? { idleMinutes: rule.idleMinutes } : {}),
    ...(rule.sessionMaxHours && signedInAt ? { endsAt: Number(signedInAt) + rule.sessionMaxHours * 3_600_000 } : {}),
  };
}
