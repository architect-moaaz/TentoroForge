/**
 * People's accounts are kept by the roles the application names — run against
 * the SHIPPED data route (`templates/data-api-route.ts`) and the SHIPPED
 * `ownership-roles.ts`, with the engine, the session and the projections
 * stubbed.
 *
 * Being allowed to write the accounts table is not keeping accounts: the
 * fields that decide what a person may do are set, and accounts made or
 * removed, only by a keeper; nobody sets them on their own row; where the
 * application lists nobody for accounts, nobody writes one.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const g = globalThis as any;
g.__user = null;
g.__access = {};
g.__rows = {};
g.__calls = [];

const ACCOUNT_NAMES = new Set(["users", "user", "User", "Users", "Member", "members"]);
installHarness({
  stubs: {
    "next/server": `export const NextResponse = { json: (body, init = {}) => new Response(JSON.stringify(body), { status: init.status ?? 200, headers: { "content-type": "application/json" } }) };`,
    "@/lib/api-keys": `export const callerOf = async () => ({ user: globalThis.__user, via: globalThis.__user ? "session" : "none" });
      export const unauthorised = () => new Response("{}", { status: 401 });`,
    "@/lib/data-engine": `
      const accounts = new Set(${JSON.stringify([...ACCOUNT_NAMES])});
      export class ValidationError extends Error {}
      export class NotFoundError extends Error {}
      export const isInitialized = () => true, markInitialized = () => {}, registerEntity = () => {};
      export const entityTableName = (n) => accounts.has(n) ? "users" : (n || null);
      export const scopedRow = async (_e, id) => globalThis.__rows[id] ?? null;
      export const findById = async (_e, id) => globalThis.__rows[id] ?? null;
      export const query = async () => ({ data: [] }), stats = async () => ({});
      export const create = async (e, body) => { globalThis.__calls.push(["create", e, body]); return { data: body }; };
      export const update = async (e, id, body) => { globalThis.__calls.push(["update", e, id, body]); return { data: body }; };
      export const remove = async (e, id) => { globalThis.__calls.push(["delete", e, id]); return { data: { id } }; };`,
    "@/lib/append-only-entities": "export const isAppendOnly = () => false;",
    "@/lib/server-written": "export const withoutServerWritten = () => {};",
    "@/lib/error_reporter": "export const measured = async (_w, fn) => fn();",
    "@/lib/entity-access": `export const ENTITY_ACCESS = new Proxy({}, {
      get: (_t, k) => globalThis.__access[k],
      has: (_t, k) => k in globalThis.__access,
      ownKeys: () => Reflect.ownKeys(globalThis.__access),
      getOwnPropertyDescriptor: (_t, k) => Object.getOwnPropertyDescriptor(globalThis.__access, k),
    });`,
    "@/lib/permissions": `export const roleOf = (r) => String(r ?? "");`,
    "@/lib/account": `export let ACCOUNT_KEEPERS = undefined, SIGNUP_ROLE = null, SIGNUP_ROLES = [];
      export function __set(k, s, ss) { ACCOUNT_KEEPERS = k; SIGNUP_ROLE = s; SIGNUP_ROLES = ss; }`,
    "@/lib/ownership-rules": `export let OWNERSHIP_RULES = {};
      export function __setRules(r) { OWNERSHIP_RULES = r; }
      export const ownershipRulesFor = (e) => (${JSON.stringify([...ACCOUNT_NAMES])}.includes(e) ? OWNERSHIP_RULES.users : OWNERSHIP_RULES[e]) ?? [];`,
    "@/lib/app-hooks/access": "export {};",
  },
  redirect: { "@/lib/ownership-roles": new URL("../ownership-roles.ts", import.meta.url).pathname },
});

const route: any = await import("../../data-api-route.ts");
const account: any = await import("@/lib/account");
const ownership: any = await import("@/lib/ownership-rules");

const ME = "11111111-1111-1111-1111-111111111111", OTHER = "22222222-2222-2222-2222-222222222222";
function app(o: { access?: any; rules?: any[]; keepers?: string[] | null; signup?: string | null; signups?: string[]; otherRules?: any }) {
  g.__access = o.access ?? {};
  ownership.__setRules({ users: o.rules ?? [], ...(o.otherRules ?? {}) });
  account.__set(o.keepers === undefined ? undefined : o.keepers, o.signup ?? null, o.signups ?? []);
  g.__rows = {
    [ME]: { id: ME, role: g.__user?.role ?? "Member", email: "me@example.com", accountType: "person", isActive: true, name: "Me" },
    [OTHER]: { id: OTHER, role: "Member", email: "other@example.com", accountType: "person", isActive: true, name: "Other" },
  };
  g.__calls = [];
}
const as = (role: string | null) => { g.__user = role == null ? null : { id: ME, role, email: "me@example.com" }; };
const p = (path: string[]) => ({ params: Promise.resolve({ path }) });
const req = (method: string, body?: unknown) => new Request("https://app.example/api/data/x", {
  method, headers: { "content-type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
async function put(entity: string, id: string, body: any) { const r = await route.PUT(req("PUT", body), p([entity, id])); return { status: r.status, body: await r.json() }; }
async function post(entity: string, body: any) { const r = await route.POST(req("POST", body), p([entity])); return { status: r.status, body: await r.json() }; }
async function del(entity: string, id: string) { const r = await route.DELETE(req("DELETE"), p([entity, id])); return { status: r.status, body: await r.json() }; }
const said = (r: { body: any }) => String(r.body?.error?.message ?? r.body?.error ?? "");

const EVERYDAY = { users: { read: ["Member", "Admin"], write: ["Member", "Admin"] } };
const STAR = { users: { read: ["*"], write: ["*", "Admin", "Member"] } };

console.log("an everyday role on the write list, no ownership rule");
as("Member"); app({ access: EVERYDAY });
let r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403 && said(r).includes("role"), "cannot change another person's role");
r = await put("users", OTHER, { accountType: "staff" });
ok(r.status === 403, "nor their account type");
r = await put("users", OTHER, { email: "mine-now@example.com" });
ok(r.status === 403 && said(r).includes("email"), "nor the address they sign in with");
r = await put("users", OTHER, { isActive: false });
ok(r.status === 403, "nor whether they are active");
r = await put("users", OTHER, { status: "suspended" });
ok(r.status === 403 && said(r).includes("status"), "nor their status");
r = await put("users", OTHER, { account_type: "staff" });
ok(r.status === 403, "a field sent by its database name is the same field: account_type");
r = await put("users", OTHER, { is_active: false, "Account-Type": "staff" });
ok(r.status === 403, "is_active and any other spelling too");
r = await put("users", OTHER, { account_type: "person", is_active: true });
ok(r.status === 200, "sent back unchanged under its database name, it is dropped, not refused");
eqJson(g.__calls.at(-1)?.[3], {}, "and nothing of it reaches the engine");
r = await put("users", OTHER, { name: "Renamed" });
ok(r.status === 200, "a field that decides nothing is written as the list allows");
r = await post("users", { email: "new@example.com", role: "Admin" });
ok(r.status === 403 && said(r).includes("makes"), "cannot make an account, with a high role or any");
r = await post("users", { email: "new@example.com" });
ok(r.status === 403, "not even one with no role named");
r = await del("users", OTHER);
ok(r.status === 403 && said(r).includes("removes"), "cannot remove another person's account");
ok(g.__calls.every((c: any[]) => c[0] === "update" && !Object.keys(c[3]).some((k) => /role|type|active|status|email/i.test(k))),
   "nothing refused reached the engine, and no access field did");

console.log("their own row");
r = await put("users", ME, { role: "Admin" });
ok(r.status === 403 && said(r).includes("your own account"), "nobody raises their own role");
r = await put("users", ME, { email: "new-me@example.com" });
ok(r.status === 403, "nor changes their own sign-in address here");
r = await put("users", ME, { role: "Member", email: "me@example.com", accountType: "person", isActive: true, name: "New name" });
ok(r.status === 200, "a form that sends the whole record back, access fields unchanged, still saves");
eqJson(g.__calls.at(-1)?.[3], { name: "New name" }, "and only what changed reaches the engine");
r = await del("users", ME);
ok(r.status === 403, "an account is not removed here by the person who holds it");

console.log('"*" on the write list');
as("Member"); app({ access: STAR });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, '"*" makes nobody a keeper');
as("Admin"); app({ access: STAR });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "nor does a role beside it that no rule exempts");

console.log("a keeper by an ownership rule that exempts it");
const OWN_ROW = [{ column: "id", scope: "user", roles: ["Member"], unscopedRoles: ["Admin"] }];
as("Admin"); app({ access: EVERYDAY, rules: OWN_ROW });
r = await put("users", OTHER, { role: "Admin", isActive: false });
ok(r.status === 200, "the exempt role on the write list changes another person's access");
r = await post("users", { email: "new@example.com", role: "Member" });
ok(r.status === 201, "makes an account");
r = await del("users", OTHER);
ok(r.status === 200, "and removes one");
r = await put("users", ME, { role: "Owner" });
ok(r.status === 403, "but not on their own row");
as("Member"); app({ access: EVERYDAY, rules: OWN_ROW });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "an own-row rule with an everyday role on the list: that role stays off others' access");
r = await post("users", { email: "x@example.com", role: "Admin" });
ok(r.status === 403, "makes no account");
r = await del("users", OTHER);
ok(r.status === 403, "removes none");

console.log("what does not make a keeper");
as("Member"); app({ access: EVERYDAY, rules: [{ column: "workspaceId", scope: "workspace", roles: ["Member"], unscopedRoles: [] }] });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "a workspace rule's `roles` restricts them; it does not make them keepers");
as("Member"); app({ access: EVERYDAY, rules: [{ column: "workspaceId", scope: "workspace", unscopedRoles: [] }] });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "a rule naming no role makes nobody a keeper");
as("Auditor"); app({ access: EVERYDAY, rules: [{ column: "id", scope: "user", unscopedRoles: ["Auditor"] }] });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "a role exempt for reading but not on the write list is no keeper");
as("Member"); app({ access: EVERYDAY, rules: [{ column: "id", scope: "user", unscopedRoles: ["Member"] }], signup: "Member" });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "a role anyone takes at signup is never a keeper, whoever exempts it");
as("Member"); app({ access: EVERYDAY, keepers: ["Member"], signups: ["Member", "Partner"] });
r = await post("users", { email: "x@example.com", role: "Admin" });
ok(r.status === 403, "not even when the application names it");

console.log("the application's own answer");
as("Member"); app({ access: EVERYDAY, rules: OWN_ROW.map((x) => ({ ...x, unscopedRoles: ["Member"] })), keepers: [] });
r = await put("users", OTHER, { role: "Admin" });
ok(r.status === 403, "an empty `accountKeepers` is nobody, over what a rule exempts");
as("Admin"); app({ access: EVERYDAY, keepers: ["Admin"] });
r = await put("users", OTHER, { role: "Member", email: "moved@example.com" });
ok(r.status === 200, "a named keeper changes another person's access and address");
r = await put("users", ME, { isActive: false });
ok(r.status === 403, "and still not their own");

console.log("a column a rule reads a person's reach from");
as("Member"); app({ access: EVERYDAY, otherRules: { projects: [{ column: "teamId", scope: "workspace", actorColumn: "teamId", unscopedRoles: [] }] } });
r = await put("users", OTHER, { teamId: "team-b" });
ok(r.status === 403 && said(r).includes("teamId"), "is an access field too");

console.log("no list for accounts");
as("Admin"); app({ access: { orders: { read: ["Admin"], write: ["Admin"] } }, keepers: ["Admin"] });
r = await put("users", OTHER, { name: "x" });
ok(r.status === 403, "nobody writes an account, keeper or not");
r = await post("users", { email: "x@example.com" });
ok(r.status === 403, "nor makes one");
r = await del("users", OTHER);
ok(r.status === 403, "nor removes one");
const read = await route.GET(req("GET"), p(["users"]));
ok(read.status === 200, "reading is as it was");

console.log("another name for the same accounts");
as("Member"); app({ access: EVERYDAY });
r = await put("User", OTHER, { role: "Admin" });
ok(r.status === 403, "an address spelling the accounts another way gets the same answer");
r = await put("Member", OTHER, { role: "Admin" });
ok(r.status === 403, "and so does one naming them by their entity");

console.log("other records");
as("Member"); app({ access: { ...EVERYDAY, orders: { read: ["Member"], write: ["Member"] } } });
r = await put("orders", "o1", { role: "anything", status: "paid" });
ok(r.status === 200, "a field called role on another record is that record's own business");

done("an account is kept by the roles named");
