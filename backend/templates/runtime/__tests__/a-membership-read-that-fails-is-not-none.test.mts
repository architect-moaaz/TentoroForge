/**
 * The SHIPPED runtime/tenancy.ts: a membership list that cannot be read is
 * "none" to the screens that only show it, but THROWS when the caller asks to
 * be strict — the sign-in judges a role's rules on it and must not read an
 * unreadable list as an empty one (2026-12-08, third review).
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

installHarness({
  stubs: {
    "@/db": "export const db = { execute: async () => { throw new Error('the database is away'); } };",
    "drizzle-orm": "export const sql = Object.assign((s, ...v) => ({ s, v }), { raw: (s) => ({ s }) });",
    "./tenancy-policy": "export const TENANCY = { kind: 'organisation', entity: 'Org', table: 'orgs', nameColumn: 'name', memberRoles: ['Member'], platformRoles: ['Staff'] };",
  },
});
const t: any = await import("../tenancy.ts");
eqJson(await t.membershipsOf("u1"), [], "a screen asking: none, with a log");
let threw = false;
try { await t.membershipsOf("u1", { strict: true }); } catch { threw = true; }
ok(threw, "strict: it throws");
threw = false;
try { await t.resolve({ id: "u1", role: "Member" }, { strict: true }); } catch { threw = true; }
ok(threw, "resolve, strict: it throws too");
eqJson((await t.resolve({ id: "u1", role: "Member" })).memberships, [], "resolve as before for everyone else");
done("a membership read that fails is not none");
