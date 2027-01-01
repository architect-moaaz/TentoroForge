/**
 * Which ownership rules a person's role is held to.
 *
 * One entity is often reached differently by different roles: in a food-delivery app an order is a customer's (by
 * `customerId`), a restaurant's (by `restaurantId`) and the driver's who carries it (by `driverId`). A rule that names `roles`
 * applies only to people holding one of them, so those three are three rules on one entity, each for its own role.
 *
 * The rules are applied to a person as follows. A rule that names no `roles` applies to everyone, as before. A rule with `roles`
 * applies to the people who hold one of them. A person who holds NONE of the roles any such rule names, and is exempt from none
 * of them (`unscopedRoles`), reaches NOTHING: a role left out is never handed every row by having been left out.
 *
 * Pure: no imports, so it is tested alone. Used by the data engine (`data-engine.ts`).
 *
 * Forge runtime — do not remove.
 */

export interface RoleAddressed {
  roles?: string[];
  unscopedRoles?: string[];
}

/** True when the rule applies to a person holding `role` (a rule with no `roles` applies to everyone). */
export function appliesTo(rule: RoleAddressed, role: string | undefined | null): boolean {
  const roles = rule.roles ?? [];
  if (roles.length === 0) return true;
  return !!role && roles.includes(role);
}

/**
 * True when the entity's rules address roles, and this person is in none of them and exempt from none: they reach no rows.
 * An entity whose rules name no roles is never "nothing" by this test.
 */
export function reachesNothing(rules: RoleAddressed[], role: string | undefined | null): boolean {
  const addressed = rules.filter((r) => (r.roles ?? []).length > 0);
  if (addressed.length === 0) return false;
  if (!role) return true;
  return !addressed.some((r) => (r.roles ?? []).includes(role) || (r.unscopedRoles ?? []).includes(role));
}

// ── WHO KEEPS PEOPLE'S ACCOUNTS ──────────────────────────────────────────────
// Being allowed to write the accounts table is not the same as looking after
// other people's accounts. What decides what a person may do (their role,
// their account type, whether they are active, which workspace they act in,
// the address they sign in with) is set through a data address only by a role
// the application names as keeping accounts, and by nobody on their own row.

/** The fields of an account that decide what its holder may do or reach. */
export const ACCESS_FIELDS: readonly string[] = [
  "role", "roles", "roleId", "permissions", "isAdmin", "accountType", "isActive", "status",
  "activeOrgId", "workspaceId", "email", "emailVerification",
];

interface KeeperRule extends RoleAddressed { kind?: string; actorColumn?: string }

/**
 * The roles that keep other people's accounts. The application's own answer
 * (`security.accountKeepers`) when it gave one; otherwise the roles an
 * ownership rule on accounts exempts (`unscopedRoles`). A rule's `roles` are
 * the people it restricts, so they never make a keeper. A role anyone can
 * give themselves at signup never keeps accounts, whoever names it.
 */
export function accountKeepers(opts: {
  named?: readonly string[] | null;
  accountRules: readonly KeeperRule[];
  signupRoles: readonly (string | null | undefined)[];
}): Set<string> {
  const open = new Set(opts.signupRoles.filter(Boolean).map(String));
  const from = opts.named != null
    ? [...opts.named]
    : opts.accountRules.filter((r) => r.kind !== "attribution").flatMap((r) => r.unscopedRoles ?? []);
  return new Set(from.map(String).filter((r) => r && r !== "*" && !r.startsWith("@") && !open.has(r)));
}

/** Every column an ownership rule reads a person's reach from, on any record. */
export function reachColumns(rules: readonly KeeperRule[]): string[] {
  return [...new Set(rules.map((r) => r.actorColumn).filter((c): c is string => !!c))];
}

const sameValue = (a: unknown, b: unknown): boolean =>
  JSON.stringify(a ?? null) === JSON.stringify(b ?? null) || String(a ?? "") === String(b ?? "");

/**
 * What a write to an account through a data address may do. `before` is the
 * row as it stands (null for a new one). Returns the refusal in words, or
 * null — and drops from `body` the access fields sent back unchanged, so a
 * form that posts the whole record still saves the rest.
 */
export function accountWriteRefusal(a: {
  op: "create" | "update" | "delete";
  keeper: boolean;
  ownRow: boolean;
  before: Record<string, unknown> | null;
  body: Record<string, unknown> | null;
  fields: readonly string[];
}): string | null {
  if (a.op !== "update") {
    if (a.ownRow && a.op === "delete") return "An account is not removed here by the person who holds it.";
    return a.keeper ? null
      : `Only a role that keeps people's accounts ${a.op === "create" ? "makes" : "removes"} one.`;
  }
  const body = a.body && typeof a.body === "object" ? a.body : {};
  // A field is its name in any spelling: `account_type` and `is_active`, as the
  // database writes them, are `accountType` and `isActive`.
  const canon = (k: string) => k.toLowerCase().replace(/[^a-z0-9]/g, "");
  const access = new Set(a.fields.map(canon));
  const stored = (k: string) => {
    if (!a.before) return undefined;
    const hit = Object.keys(a.before).find((b) => canon(b) === canon(k));
    return hit === undefined ? undefined : a.before[hit];
  };
  const changed: string[] = [];
  for (const f of Object.keys(body)) {
    if (!access.has(canon(f))) continue;
    if (a.before && sameValue(body[f], stored(f))) { delete body[f]; continue; }
    changed.push(f);
  }
  if (!changed.length) return null;
  if (a.ownRow) return `${changed.join(", ")} of your own account ${changed.length > 1 ? "are" : "is"} not changed here.`;
  if (a.keeper) return null;
  return `Only a role that keeps people's accounts changes ${changed.join(", ")}.`;
}
