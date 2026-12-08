/**
 * SIGN-IN RULES PER ROLE (`signIn.roleRules`, projected into sign-in-policy.ts
 * by role NAME). A back office signs in more strictly than the people it
 * serves: an authenticator app, its own password rules, a session that ends
 * after so many hours and after so long idle, an email from a new device, and
 * the roles told when a sign-in pauses.
 *
 * A person is held by the FIRST rule naming their role (or the account type
 * that stands in for it). No rule, or an app projected before rules existed:
 * null, and every caller behaves as it always did.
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

/** The roles a person holds for these rules: the role, and the account type
 *  that stands in for it where the users table has no role. */
export function rolesOf(who: { role?: unknown; accountType?: unknown } | null | undefined): string[] {
  const out: string[] = [];
  for (const v of [who?.role, who?.accountType]) if (typeof v === "string" && v && !out.includes(v)) out.push(v);
  return out;
}

/** The rule that holds a person, or null. */
/** A person (their row or session user), a role, or several roles. */
export type RoleHolder = { role?: unknown; accountType?: unknown } | Record<string, any> | string | string[] | null | undefined;

export function ruleFor(who: RoleHolder): RoleRule | null {
  const roles = typeof who === "string" ? [who] : Array.isArray(who) ? who.map(String) : rolesOf(who as { role?: unknown; accountType?: unknown });
  if (!roles.length) return null;
  const lower = roles.map((r) => r.toLowerCase());
  return roleRules().find((r) => r.roles.some((x) => lower.includes(String(x).toLowerCase()))) ?? null;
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
