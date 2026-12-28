/**
 * Row-level scoping in the data engine — the predicate that keeps one signed-in
 * user out of another's rows, on every path that reads them.
 *
 * These run the SHIPPED data-engine.ts, not a transcription of it. The module
 * imports `@/db`, `drizzle-orm` and the per-app manifests, none of which exist
 * in this repo, so a module resolve hook supplies them: a fake `db` that really
 * evaluates the WHERE tree it is handed against in-memory rows, and a drizzle
 * stub that builds that tree. `./ownership-rules` resolves to the file the real
 * projection just rendered from ownership-fixture.blueprint.json (argv[2]), so
 * the manifest, its lookup and the engine's use of it are all under test at once.
 *
 * The fake `.where()` REPLACES a previous call, exactly as Drizzle's does. That
 * is what makes the search+filter case below a real regression test rather than
 * a description of one.
 *
 * Run via __tests__/run-ownership-tests.sh. Exits non-zero on any failure.
 */

import { installHarness, ok, eqJson, throwsNamed, done } from "./_harness.mts";
import { readFileSync, mkdtempSync, mkdirSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const HERE = dirname(fileURLToPath(import.meta.url));
const MANIFEST = process.argv[2];
if (!MANIFEST) {
  console.error("usage: ownership-scope.test.mts <path to generated ownership-rules.ts>");
  process.exit(1);
}
const FIXTURE = JSON.parse(
  readFileSync(join(HERE, "ownership-fixture.blueprint.json"), "utf8"),
);

// ── Condition tree ─────────────────────────────────────────────────────────
// The drizzle stubs build this; the fake db evaluates it. Keeping it a plain
// data structure is what lets one assertion cover "the predicate was applied"
// and "it was applied correctly" at the same time.

type Cond =
  | { op: "eq" | "ne" | "gte" | "gt" | "lte" | "lt"; col: string; val: unknown }
  | { op: "ilike"; col: string; pat: string }
  | { op: "in"; col: string; vals: unknown[] }
  | { op: "isNull" | "isNotNull"; col: string }
  | { op: "and"; conds: Cond[] }
  | { op: "or"; conds: Cond[] }
  | { op: "not"; cond: Cond }
  | { op: "raw"; text: string };

function matches(row: any, c: Cond | undefined): boolean {
  if (!c) return true;
  switch (c.op) {
    case "eq": return row[c.col] === c.val;
    case "ne": return row[c.col] !== c.val;
    case "gte": return row[c.col] >= (c.val as any);
    case "gt": return row[c.col] > (c.val as any);
    case "lte": return row[c.col] <= (c.val as any);
    case "lt": return row[c.col] < (c.val as any);
    // A subquery (`inArray(col, db.select(...).from(...).where(...))`) is
    // evaluated against the same in-memory rows, its ids the set.
    // The set is the column the subquery selects (`{ id }`, `{ v: organisationId }`).
    case "in": {
      if (Array.isArray(c.vals)) return c.vals.includes(row[c.col]);
      const st = (c.vals as any).__state;
      const key = Object.keys(st.shape ?? {})[0] ?? "id";
      return runQuery(st).map((r) => r[key]).includes(row[c.col]);
    }
    case "isNull": return row[c.col] == null;
    case "isNotNull": return row[c.col] != null;
    case "not": return !matches(row, c.cond);
    case "ilike": {
      const needle = c.pat.replace(/%/g, "").toLowerCase();
      return String(row[c.col] ?? "").toLowerCase().includes(needle);
    }
    case "and": return c.conds.every((x) => matches(row, x));
    case "or": return c.conds.some((x) => matches(row, x));
    // `sql\`false\`` is how scopeConditions fails closed; everything else a
    // template emits (date_trunc, tsquery) is not exercised here.
    // `lower(col) = lower(value)`: a member found by their email, any case.
    case "raw": {
      if (/^lower\(\?\) = lower\(\?\)$/.test(c.text.trim())) {
        const [col, val] = (c as any).values;
        return String(row[col.__col] ?? "").toLowerCase() === String(val).toLowerCase();
      }
      return c.text.trim() !== "false";
    }
  }
}

// ── Fixture tables + rows ──────────────────────────────────────────────────

const ALICE = "user-alice";
const BOB = "user-bob";

function makeTable(name: string, cols: string[]) {
  const t: any = {};
  for (const c of cols) t[c] = { __col: c, __table: name };
  // Non-enumerable so Object.keys(table) sees columns only, as drizzle does.
  Object.defineProperty(t, "__name", { value: name, enumerable: false });
  return t;
}

const entities = FIXTURE.data.entities as Array<{ name: string; table: string; fields: Array<{ name: string }> }>;
const fieldsOf = (n: string) =>
  entities.find((e) => e.name === n)!.fields.map((f) => f.name);
const tableOf = (n: string) => entities.find((e) => e.name === n)!.table;

const invoices = makeTable(tableOf("Invoice"), fieldsOf("Invoice"));
const announcements = makeTable(tableOf("Announcement"), fieldsOf("Announcement"));
// Ticket's rule names ownerId; the table deliberately does not carry it.
const tickets = makeTable(tableOf("Ticket"), fieldsOf("Ticket"));
// RefundCase is workspace-scoped; the rule names the users column that IS the workspace.
const refundCases = makeTable(tableOf("RefundCase"), fieldsOf("RefundCase"));
const children = makeTable(tableOf("Child"), fieldsOf("Child"));
const appointments = makeTable(tableOf("Appointment"), fieldsOf("Appointment"));
const carts = makeTable(tableOf("Cart"), fieldsOf("Cart"));
const cartItems = makeTable(tableOf("CartItem"), fieldsOf("CartItem"));
// Listing: everyone reads, the vendor writes (`reads: "everyone"`).
const listings = makeTable(tableOf("Listing"), fieldsOf("Listing"));
// Opening: an organisation's, reached by its members (OrgMember by email).
const orgMembers = makeTable(tableOf("OrgMember"), fieldsOf("OrgMember"));
const openings = makeTable(tableOf("Opening"), fieldsOf("Opening"));
// Application: a candidate's; the opening it is for stays readable to them after it closes.
const applications = makeTable(tableOf("Application"), fieldsOf("Application"));
// Organisation: everyone reads its profile; its signatory's address is its own members' to read.
const organisations = makeTable(tableOf("Organisation"), fieldsOf("Organisation"));
const postings = makeTable(tableOf("Posting"), fieldsOf("Posting"));
const BURJEEL = "org-burjeel";
const MEDSTAFF = "org-medstaff";
const GUEST_ONE = "6f1c2b8e-0000-4000-8000-000000000001";
const GUEST_TWO = "6f1c2b8e-0000-4000-8000-000000000002";
const ST_GILES = "prop-st-giles";
const ROYAL = "prop-royal";

const d = (n: number) => new Date(2026, 0, n);
const ROWS: Record<string, any[]> = {
  [invoices.__name]: [
    { id: "i1", ownerId: ALICE, title: "Alice roofing", status: "paid", createdAt: d(1) },
    { id: "i2", ownerId: ALICE, title: "Alice plumbing", status: "open", createdAt: d(2) },
    { id: "i3", ownerId: BOB, title: "Bob roofing", status: "open", createdAt: d(3) },
  ],
  [announcements.__name]: [
    { id: "a1", postedByUserId: ALICE, title: "Office closed Monday", createdAt: d(1) },
    { id: "a2", postedByUserId: BOB, title: "New expenses policy", createdAt: d(2) },
  ],
  [tickets.__name]: [
    { id: "t1", title: "Printer jammed", createdAt: d(1) },
  ],
  [children.__name]: [
    { id: "c-ava", parentId: ALICE, fullName: "Ava", createdAt: d(1) },
    { id: "c-eli", parentId: ALICE, fullName: "Eli", createdAt: d(2) },
    { id: "c-max", parentId: BOB, fullName: "Max", createdAt: d(3) },
  ],
  [appointments.__name]: [
    { id: "ap1", childId: "c-ava", status: "booked", createdAt: d(1) },
    { id: "ap2", childId: "c-eli", status: "done", createdAt: d(2) },
    { id: "ap3", childId: "c-max", status: "booked", createdAt: d(3) },
  ],
  [carts.__name]: [
    { id: "cart-g1", customerId: null, guestToken: GUEST_ONE, status: "open", createdAt: d(1) },
    { id: "cart-g2", customerId: null, guestToken: GUEST_TWO, status: "open", createdAt: d(2) },
    { id: "cart-bob", customerId: BOB, guestToken: null, status: "open", createdAt: d(3) },
  ],
  [cartItems.__name]: [
    { id: "ci1", cartId: "cart-g1", quantity: 1, createdAt: d(1) },
    { id: "ci2", cartId: "cart-g2", quantity: 2, createdAt: d(2) },
    { id: "ci3", cartId: "cart-bob", quantity: 3, createdAt: d(3) },
  ],
  [listings.__name]: [
    { id: "l1", vendorId: ALICE, title: "Alice lamp", createdAt: d(1) },
    { id: "l2", vendorId: BOB, title: "Bob rug", createdAt: d(2) },
  ],
  [orgMembers.__name]: [
    { id: "m1", organisationId: BURJEEL, email: "Rania@Burjeel.example", createdAt: d(1) },
    { id: "m2", organisationId: MEDSTAFF, email: "ops@medstaff.example", createdAt: d(2) },
    { id: "m3", organisationId: BURJEEL, email: "both@example.test", createdAt: d(3) },
    { id: "m4", organisationId: MEDSTAFF, email: "both@example.test", createdAt: d(4) },
  ],
  [openings.__name]: [
    { id: "o1", organisationId: BURJEEL, title: "ICU Staff Nurse", status: "live", createdAt: d(1) },
    { id: "o2", organisationId: BURJEEL, title: "Charge Nurse", status: "draft", createdAt: d(2) },
    { id: "o3", organisationId: MEDSTAFF, title: "Locum Pharmacist", status: "closed", createdAt: d(3) },
  ],
  [organisations.__name]: [
    { id: BURJEEL, name: "Burjeel", signatoryEmail: "signatory@burjeel.example", alwaysConfidential: false, createdAt: d(1) },
    { id: MEDSTAFF, name: "MedStaff", signatoryEmail: "signatory@medstaff.example", alwaysConfidential: true, createdAt: d(2) },
  ],
  [applications.__name]: [
    { id: "app1", candidateId: ALICE, openingId: "o3", createdAt: d(4) },
  ],
  [refundCases.__name]: [
    { id: "r1", propertyId: ST_GILES, guestName: "Patel", createdAt: d(1) },
    { id: "r2", propertyId: ST_GILES, guestName: "Okafor", createdAt: d(2) },
    { id: "r3", propertyId: ROYAL, guestName: "Lindqvist", createdAt: d(3) },
  ],
};

// ── Fake db ────────────────────────────────────────────────────────────────

type Shape = Record<string, any> | undefined;

function runQuery(state: any): any[] {
  const rows = (ROWS[state.table.__name] ?? []).filter((r) => matches(r, state.where));
  const shape: Shape = state.shape;

  // select({ total: count() }) — the count query.
  if (shape && Object.values(shape).some((v: any) => v?.__agg === "count") && !shape.label) {
    const key = Object.keys(shape).find((k) => (shape as any)[k]?.__agg === "count")!;
    return [{ [key]: rows.length }];
  }
  // select({ label, value }) — a grouped series.
  if (shape && shape.label && shape.value) {
    const groups = new Map<string, number>();
    for (const r of rows) {
      const k = String(r[shape.label.__col]);
      groups.set(k, (groups.get(k) ?? 0) + 1);
    }
    return [...groups].map(([label, value]) => ({ label, value }));
  }
  // Plain row select; `select({ v: table.col })` picks those columns, as drizzle does.
  const picks = shape && Object.values(shape).every((v: any) => v?.__col)
    ? Object.entries(shape).map(([k, v]: [string, any]) => [k, v.__col]) : null;
  let out = rows.map((r) => picks ? Object.fromEntries(picks.map(([k, c]) => [k, r[c]])) : { ...r });
  if (state.offset) out = out.slice(state.offset);
  if (state.limit != null) out = out.slice(0, state.limit);
  return out;
}

function insertBuilder() {
  const state: any = { table: null, values: null };
  const b: any = {
    values(v: any) { state.values = v; return b; },
    returning() { return b; },
    then(res: any, rej: any) {
      const row = { id: `new-${(ROWS[state.table.__name] ?? []).length + 1}`, ...state.values };
      (ROWS[state.table.__name] ??= []).push(row);
      return Promise.resolve([{ ...row }]).then(res, rej);
    },
  };
  return { into: (t: any) => { state.table = t; return b; }, _b: b, _state: state };
}

function builder(shape: Shape) {
  const state: any = { shape, table: null, where: undefined, limit: null, offset: 0 };
  const b: any = {
    __state: state,
    from(t: any) { state.table = t; return b; },
    // REPLACES, exactly like drizzle. A second .where() drops the first.
    where(c: Cond) { state.where = c; return b; },
    orderBy() { return b; },
    groupBy() { return b; },
    limit(n: number) { state.limit = n; return b; },
    offset(n: number) { state.offset = n; return b; },
    returning() { return b; },
    then(res: any, rej: any) { return Promise.resolve(runQuery(state)).then(res, rej); },
  };
  return b;
}

function writeBuilder(kind: "update" | "delete", table: any) {
  const state: any = { table, patch: null, where: undefined };
  const apply = () => {
    const rows = ROWS[state.table.__name] ?? [];
    const hit = rows.filter((r) => matches(r, state.where));
    if (kind === "delete") {
      ROWS[state.table.__name] = rows.filter((r) => !hit.includes(r));
    } else {
      // A raw SQL value (`id = id`) is the database's to evaluate; here it
      // leaves the column as it is, which is what `id = id` does.
      const plain = Object.fromEntries(Object.entries(state.patch ?? {})
        .filter(([, v]) => !(v && typeof v === "object" && (v as any).op === "raw")));
      for (const r of hit) Object.assign(r, plain);
    }
    return hit.map((r) => ({ ...r }));
  };
  const b: any = {
    set(p: any) { state.patch = p; (globalThis as any).__LAST_SET__ = p; return b; },
    where(c: Cond) { state.where = c; return b; },
    returning() { return b; },
    then(res: any, rej: any) { return Promise.resolve(apply()).then(res, rej); },
  };
  return b;
}

const fakeDb = {
  select: (shape?: Shape) => builder(shape),
  insert: (t: any) => { const i = insertBuilder(); i._state.table = t; return i._b; },
  update: (t: any) => writeBuilder("update", t),
  delete: (t: any) => writeBuilder("delete", t),
};

// ── Stub modules the engine imports ────────────────────────────────────────

const DRIZZLE = `
export const eq = (col, val) => ({ op: "eq", col: col.__col, val });
export const ne = (col, val) => ({ op: "ne", col: col.__col, val });
export const gte = (col, val) => ({ op: "gte", col: col.__col, val });
export const gt = (col, val) => ({ op: "gt", col: col.__col, val });
export const lte = (col, val) => ({ op: "lte", col: col.__col, val });
export const lt = (col, val) => ({ op: "lt", col: col.__col, val });
export const ilike = (col, pat) => ({ op: "ilike", col: col.__col, pat });
export const isNull = (col) => ({ op: "isNull", col: col.__col });
export const isNotNull = (col) => ({ op: "isNotNull", col: col.__col });
export const not = (cond) => ({ op: "not", cond });
export const and = (...conds) => ({ op: "and", conds: conds.filter(Boolean) });
export const or = (...conds) => ({ op: "or", conds: conds.filter(Boolean) });
export const desc = (c) => c;
export const asc = (c) => c;
export const count = () => ({ __agg: "count" });
export const countDistinct = (c) => ({ __agg: "countDistinct", c });
export const sum = (c) => ({ __agg: "sum", c, mapWith() { return this; } });
export const avg = (c) => ({ __agg: "avg", c, mapWith() { return this; } });
export const min = (c) => ({ __agg: "min", c, mapWith() { return this; } });
export const max = (c) => ({ __agg: "max", c, mapWith() { return this; } });
export const inArray = (col, vals) => ({ op: "in", col: col.__col, vals });
export const getTableName = (t) => t.__name;
export const getTableColumns = (t) => ({ ...t });
export function sql(strings, ...values) {
  return { op: "raw", text: strings.raw.join("?"), values, mapWith() { return this; } };
}
sql.join = (parts) => ({ op: "raw", text: "join", parts });
sql.raw = (text) => ({ op: "raw", text, values: [] });
`;

const STUBS: Record<string, string> = {
  "@/db": "export const db = globalThis.__FAKE_DB__;",
  "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
  "drizzle-orm": DRIZZLE,
  "./fk-roles":
    "export const FK_ROLES = {};\n" +
    "export const fkRole = () => undefined;\n" +
    "export const isDomainFk = () => false;\n",
  // Cart's guest token is marked sensitive, as TCommerce's is: the guest
  // tests below prove it is still stored as it is, or no visitor matches it.
  // An organisation's signatory address: staff read every one, a recruiter only their own organisation's.
  "./sensitive-columns":
    "export const sensitiveColumnsFor = (e) => /^carts?$/i.test(e) ? { guestToken: { mask: 'full', readers: [] } }\n" +
    "  : /^organisations?$/i.test(e) ? { signatoryEmail: { mask: 'email', readers: ['admin'], ownReaders: ['Recruiter'] },\n" +
    "      name: { mask: 'full', readers: ['admin'], ownReaders: ['Recruiter'], maskWhere: { alwaysConfidential: true } } } : {};\n",
  "./searchable-columns": "export const searchableColumnsFor = () => [];\n",
  "./sensitive-crypto":
    "export const encryptSensitive = async (v) => v;\n" +
    "export const decryptSensitive = async (v) => v;\n" +
    "export const mask = (v) => v;\n" +
    "export const looksMasked = () => false;\n",
  // Field-level ACLs and business rules are separate controls; pass everything
  // through untouched so a row that comes back proves the ROW filter let it
  // through, and a write that lands proves nothing else rejected it.
  "@/lib/rules":
    "export const filterFields = async (_e, r) => r;\n" +
    "export const validateEntity = async () => ({ valid: true, errors: [] });\n" +
    "export const evaluateRuleSet = async () => ({ errors: [], patches: {}, sideEffects: [] });\n" +
    // Stands in for the rules store the builder writes. The rules it returns
    // are real ProjectRule shapes; what happens to them afterwards is the
    // shipped compiler and the shipped engine.
    "export const rowAccessRulesFor = async (model) => {\n" +
    "  const all = globalThis.__ROW_RULES__ || {};\n" +
    "  const k = String(model ?? '').toLowerCase().replace(/[^a-z0-9]/g, '');\n" +
    "  return all[k.endsWith('s') ? k.slice(0, -1) : k] || [];\n" +
    "};\n",
  "./events/bus": "export const emitEventAndProcess = async () => {};\n",
};

(globalThis as any).__FAKE_DB__ = fakeDb;

// The engine reads src/lib/fk-labels.json from the working directory, once. An announcement names the child it is about,
// so its `postedByUserId` shows that child's name: a name read from an entity that is scoped to a parent.
{
  const cwd = mkdtempSync(join(tmpdir(), "own-fk-labels-"));
  mkdirSync(join(cwd, "src", "lib"), { recursive: true });
  writeFileSync(join(cwd, "src", "lib", "fk-labels.json"),
    JSON.stringify({ [announcements.__name]: { postedByUserId: { targetEntity: "Child", labelField: "fullName" } } }));
  process.chdir(cwd);
}

// `@/lib/rules/row-access-sql` is NOT stubbed — the real compiler runs against
// the real FEEL-lite parser, so a row rule below is exercised the whole way
// from the text an author would type to the rows that come back.
installHarness({
  stubs: STUBS,
  redirect: {
    "./ownership-rules": MANIFEST,
    "@/lib/rules/row-access-sql": join(HERE, "..", "rules", "row-access-sql.ts"),
  },
});

const engine = await import("../data-engine.ts");

engine.registerEntity(invoices.__name, invoices, { slug: invoices.__name });
engine.registerEntity(announcements.__name, announcements, { slug: announcements.__name });
engine.registerEntity(tickets.__name, tickets, { slug: tickets.__name });
engine.registerEntity(refundCases.__name, refundCases, { slug: refundCases.__name });
// aliases: "children" is no regular plural of "Child", which is how the label map names it
engine.registerEntity(children.__name, children, { slug: children.__name, aliases: ["Child"] });
engine.registerEntity(appointments.__name, appointments, { slug: appointments.__name });
engine.registerEntity(carts.__name, carts, { slug: carts.__name });
engine.registerEntity(cartItems.__name, cartItems, { slug: cartItems.__name });
engine.registerEntity(listings.__name, listings, { slug: listings.__name });
engine.registerEntity(orgMembers.__name, orgMembers, { slug: orgMembers.__name });
engine.registerEntity(openings.__name, openings, { slug: openings.__name });
engine.registerEntity(postings.__name, postings, { slug: postings.__name });
engine.registerEntity(applications.__name, applications, { slug: applications.__name });
engine.registerEntity(organisations.__name, organisations, { slug: organisations.__name, aliases: ["Organisation"] });

// ── Assertions ─────────────────────────────────────────────────────────────

const asAlice = { user: { id: ALICE, role: "member" } };
const asBob = { user: { id: BOB, role: "member" } };
const asAdmin = { user: { id: "user-admin", role: "admin" } };

const ids = (rows: any[]) => rows.map((r) => r.id).sort();

console.log("query(): a second user cannot list the first user's rows");
{
  const alice = await engine.query(invoices.__name, {}, asAlice);
  const bob = await engine.query(invoices.__name, {}, asBob);
  eqJson(ids(alice.data), ["i1", "i2"], "Alice sees only her invoices");
  eqJson(ids(bob.data), ["i3"], "Bob sees only his invoice");
  eqJson(alice.total, 2, "total counts the scoped rows, not the table");
  eqJson(bob.total, 1, "Bob's total is his own row count");
}

console.log("query(): the entity name spelling does not change the scope");
{
  // The SSR path names entities as the Blueprint spells them; the API route
  // uses the schema export. Both must land on the same rule.
  const alice = await engine.query("Invoice", {}, asAlice);
  eqJson(ids(alice.data), ["i1", "i2"], "singular Pascal name resolves the same rule");
}

console.log("query(): an attribution column never narrows a read");
{
  // a1 is Alice's, a2 is Bob's. Both must see both — this is the exact
  // guarantee the live ATS blueprint states and has a test for, and the reason
  // `kind` exists instead of scoping every actor-shaped column.
  const alice = await engine.query(announcements.__name, {}, asAlice);
  const bob = await engine.query(announcements.__name, {}, asBob);
  eqJson(ids(alice.data), ["a1", "a2"], "Alice reads Bob's announcement too");
  eqJson(ids(bob.data), ["a1", "a2"], "Bob reads Alice's announcement too");
  eqJson(alice.total, 2, "and the total is not narrowed either");
  eqJson(await engine.stats(announcements.__name, asBob), { total: 2 },
    "nor is the count");
  const series = await engine.resolveSeries(
    { name: "byPoster", entity: announcements.__name, op: "series", groupBy: "postedByUserId" },
    asAlice,
  );
  eqJson(series.length, 2, "an attribution column can still be grouped ON, across all rows");
}

console.log("query(): a role the rule exempts reads every row");
{
  const admin = await engine.query(invoices.__name, {}, asAdmin);
  eqJson(ids(admin.data), ["i1", "i2", "i3"], "admin is unscoped, as declared");
}

console.log("query(): a scoped entity with no actor returns nothing");
{
  const anon = await engine.query(invoices.__name, {}, {});
  eqJson(ids(anon.data), [], "no actor on the context → no rows");
  eqJson(anon.total, 0, "and a total that agrees");
}

console.log("query(): reads: \"everyone\" — a visitor with no actor reads every row, the owner alone writes it");
{
  const anon = await engine.query(listings.__name, {}, {});
  eqJson(ids(anon.data), ["l1", "l2"], "a guest browses the whole catalogue");
  const bob = await engine.query(listings.__name, {}, asBob);
  eqJson(ids(bob.data), ["l1", "l2"], "and so does a signed-in vendor");
  await throwsNamed(
    () => engine.update(listings.__name, "l2", { title: "hijacked" }, asAlice),
    "NotFoundError",
    "Alice cannot change Bob's listing",
  );
  const own = await engine.update(listings.__name, "l1", { title: "Alice lamp v2" }, asAlice);
  eqJson(own.data.title, "Alice lamp v2", "Alice changes her own");
  ROWS[listings.__name].find((r) => r.id === "l1")!.title = "Alice lamp";
}

console.log("query(): a workspace scope reads the actor column the rule names");
{
  // The session carries the users row's columns; the rule says which one is
  // the workspace. A manager at St Giles sees St Giles cases and no others.
  const stGiles = { user: { id: "user-fom", role: "member", homePropertyId: ST_GILES } };
  const royal = { user: { id: "user-gm", role: "member", homePropertyId: ROYAL } };
  const fom = await engine.query(refundCases.__name, {}, stGiles);
  const gm = await engine.query(refundCases.__name, {}, royal);
  eqJson(ids(fom.data), ["r1", "r2"], "the St Giles manager sees St Giles cases");
  eqJson(ids(gm.data), ["r3"], "the Royal manager sees the Royal case");
  eqJson(fom.total, 2, "and the total is the property's count");
  // A session with a workspaceId but not the named column must NOT match on
  // the fallback: the rule named a column, and that column is absent.
  const wrongColumn = { user: { id: "user-x", role: "member", workspaceId: ST_GILES } };
  const x = await engine.query(refundCases.__name, {}, wrongColumn);
  eqJson(ids(x.data), [], "workspaceId is not the column the rule named → no rows");
  const finance = await engine.query(refundCases.__name, {}, { user: { id: "user-fin", role: "finance" } });
  eqJson(ids(finance.data), ["r1", "r2", "r3"], "finance is unscoped, as declared");
}

console.log("query()/create()/update(): a person of several workspaces reaches all of theirs, and only theirs");
{
  // Refund And Chargeback (pah7lhfz): staff hold a LIST of properties. Compared
  // with `=`, a list matched no case at all.
  const both = { user: { id: "user-hoh", role: "member", homePropertyId: [ST_GILES, ROYAL] } };
  const asText = { user: { id: "user-hoh2", role: "member", homePropertyId: JSON.stringify([ROYAL]) } };
  const none = { user: { id: "user-new", role: "member", homePropertyId: [] } };
  eqJson(ids((await engine.query(refundCases.__name, {}, both)).data), ["r1", "r2", "r3"],
    "a list reaches every property in it");
  eqJson(ids((await engine.query(refundCases.__name, {}, asText)).data), ["r3"],
    "the list's JSON text reads the same as the list");
  eqJson(ids((await engine.query(refundCases.__name, {}, none)).data), [],
    "an empty list reaches nothing");
  const made = await engine.create(refundCases.__name, { guestName: "Ng" }, asText);
  eqJson(made.data.propertyId, ROYAL, "with one property, a new case is filed there");
  const chosen = await engine.create(refundCases.__name, { guestName: "Diaz", propertyId: ST_GILES }, both);
  eqJson(chosen.data.propertyId, ST_GILES, "with several, the one the request names, if theirs");
  await throwsNamed(
    () => engine.create(refundCases.__name, { guestName: "Ruiz" }, both),
    "ValidationError", "with several and none named, the person is asked which");
  await throwsNamed(
    () => engine.create(refundCases.__name, { guestName: "Kim", propertyId: ST_GILES }, asText),
    "ValidationError", "never a property they do not hold");
  await throwsNamed(
    () => engine.update(refundCases.__name, "r3", { propertyId: ST_GILES }, asText),
    "ValidationError", "nor can a case be moved to one");
  ROWS[refundCases.__name] = ROWS[refundCases.__name].filter((r) => ["r1", "r2", "r3"].includes(r.id));
}

console.log("update(): a save with nothing of the table's own to change is still a valid statement");
{
  // `updatedAt` was set on every save; on a table without it the statement
  // became `set where` — the audit check's 500 (pah7lhfz).
  const stGiles = { user: { id: "user-fom", role: "member", homePropertyId: ST_GILES } };
  const same = await engine.update(refundCases.__name, "r1", { notAColumn: 1 }, stGiles);
  eqJson(same.data.id, "r1", "the row comes back unchanged");
  const set = (globalThis as any).__LAST_SET__ ?? {};
  ok(Object.keys(set).some((k) => k in refundCases), "the SET names a column of the table");
  ok(!("updatedAt" in same.data) || same.data.updatedAt === undefined,
    "and no updatedAt is written to a table that has none");
}

console.log("query(): a rule naming a column the table lacks fails closed");
{
  const alice = await engine.query(tickets.__name, {}, asAlice);
  eqJson(ids(alice.data), [], "Blueprint/schema drift returns no rows, not every row");
}

console.log("findById(): another user's row is Not Found, not Forbidden");
{
  const own = await engine.findById(invoices.__name, "i1", asAlice);
  ok(own?.id === "i1", "Alice reads her own invoice by id");
  await throwsNamed(
    () => engine.findById(invoices.__name, "i3", asAlice),
    "NotFoundError",
    "Alice cannot read Bob's invoice by id",
  );
}

console.log("update()/remove(): another user's row cannot be written either");
{
  await throwsNamed(
    () => engine.update(invoices.__name, "i3", { title: "hijacked" }, asAlice),
    "NotFoundError",
    "Alice cannot update Bob's invoice",
  );
  await throwsNamed(
    () => engine.remove(invoices.__name, "i3", asAlice),
    "NotFoundError",
    "Alice cannot delete Bob's invoice",
  );
  ok(ROWS[invoices.__name].some((r) => r.id === "i3" && r.title === "Bob roofing"),
    "Bob's row is untouched");
  const own = await engine.update(invoices.__name, "i1", { title: "Alice roofing v2" }, asAlice);
  eqJson(own.data.title, "Alice roofing v2", "Alice can still update her own row");
  ROWS[invoices.__name].find((r) => r.id === "i1")!.title = "Alice roofing";
}

console.log("stats(): the count is scoped like the list it summarises");
{
  eqJson(await engine.stats(invoices.__name, asAlice), { total: 2 }, "Alice's stats count her rows");
  eqJson(await engine.stats(invoices.__name, asBob), { total: 1 }, "Bob's stats count his row");
  eqJson(await engine.stats(invoices.__name, asAdmin), { total: 3 }, "admin's stats count everything");
}

console.log("resolveSeries(): a chart aggregates only the actor's rows");
{
  const alice = await engine.resolveSeries(
    { name: "byStatus", entity: invoices.__name, op: "series", groupBy: "status" },
    asAlice,
  );
  eqJson(alice, [{ label: "open", value: 1 }, { label: "paid", value: 1 }],
    "Alice's status breakdown covers her two invoices");
  const bob = await engine.resolveSeries(
    { name: "byStatus", entity: invoices.__name, op: "series", groupBy: "status" },
    asBob,
  );
  eqJson(bob, [{ label: "open", value: 1 }], "Bob's breakdown covers his one invoice");
  const anon = await engine.resolveSeries(
    { name: "byStatus", entity: invoices.__name, op: "series", groupBy: "status" },
    {},
  );
  eqJson(anon, [], "a chart resolved with no actor shows nothing");
}

console.log("resolveAggregate(): a KPI tile counts only the actor's rows");
{
  const alice = await engine.resolveAggregate(
    { name: "kpis", entity: invoices.__name, op: "aggregate", metrics: { total: { fn: "count" } } },
    asAlice,
  );
  eqJson(alice, { total: 2 }, "Alice's tile shows her own total");
  const bob = await engine.resolveAggregate(
    { name: "kpis", entity: invoices.__name, op: "aggregate", metrics: { total: { fn: "count" } } },
    asBob,
  );
  eqJson(bob, { total: 1 }, "Bob's tile shows his own total");
}

// ── The two defects that shipped alongside the missing scope ───────────────

console.log("create(): the scoping column is set from the session, not the body");
{
  // The read leak in reverse: a caller who can name someone else's id could
  // otherwise file a row into their account.
  const planted = await engine.create(
    invoices.__name,
    { title: "Planted", status: "open", ownerId: ALICE },
    asBob,
  );
  eqJson(planted.data.ownerId, BOB, "ownerId comes from the session, not the payload");
  const alice = await engine.query(invoices.__name, {}, asAlice);
  eqJson(ids(alice.data), ["i1", "i2"], "nothing landed in Alice's list");
  // Cleanup — later assertions count rows.
  ROWS[invoices.__name] = ROWS[invoices.__name].filter((r) => r.title !== "Planted");
}

console.log("create(): an attribution column is filled from the session too");
{
  // Fill without filter: the audit trail means nothing if the client picks the
  // signature, but recording it must not make the row private.
  const posted = await engine.create(
    announcements.__name,
    { title: "Fire drill Friday", postedByUserId: ALICE },
    asBob,
  );
  eqJson(posted.data.postedByUserId, BOB, "the body's postedByUserId is discarded");
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(ids(alice.data), ["a1", "a2", posted.data.id].sort(),
    "and Alice still reads the row Bob just posted");
  ROWS[announcements.__name] = ROWS[announcements.__name].filter((r) => r.title !== "Fire drill Friday");
}

console.log("create(): an exempt role may still file on another's behalf");
{
  const onBehalf = await engine.create(
    invoices.__name,
    { title: "Raised by admin", status: "open", ownerId: ALICE },
    asAdmin,
  );
  eqJson(onBehalf.data.ownerId, ALICE, "admin's declared exemption is honoured");
  ROWS[invoices.__name] = ROWS[invoices.__name].filter((r) => r.title !== "Raised by admin");
}

console.log("query(): total reflects the WHERE, so pagination is not a lie");
{
  const r = await engine.query(announcements.__name, { filters: { title: "New expenses policy" } }, asAlice);
  eqJson(ids(r.data), ["a2"], "the filter selects one row");
  eqJson(r.total, 1, "and total says one, not the table size");
}

console.log("query(): search and filter apply together");
{
  // status=open alone selects i2 and i3; "roofing" alone selects i1 and i3.
  // Together they select i3 — and only i3, which is what distinguishes an
  // AND from a filter that quietly dropped the search. The two used to be
  // separate .where() calls, and drizzle's second call replaced the first.
  const r = await engine.query(
    invoices.__name,
    { search: "roofing", filters: { status: "open" } },
    asAdmin,
  );
  eqJson(ids(r.data), ["i3"], "search AND filter, not filter alone");
  eqJson(r.total, 1, "total agrees with the combined predicate");

  const scoped = await engine.query(
    invoices.__name,
    { search: "roofing", filters: { status: "open" } },
    asAlice,
  );
  eqJson(ids(scoped.data), [], "and both AND with the ownership predicate");
}

// ── Owned through another record ───────────────────────────────────────────

console.log("through: an appointment is a parent's because its child is");
{
  const alice = await engine.query(appointments.__name, {}, asAlice);
  const bob = await engine.query(appointments.__name, {}, asBob);
  eqJson(ids(alice.data), ["ap1", "ap2"], "Alice sees her children's appointments");
  eqJson(ids(bob.data), ["ap3"], "Bob sees only his child's");
  eqJson(alice.total, 2, "and the total counts them, not the table");
  eqJson(ids((await engine.query("Appointment", {}, asAdmin)).data), ["ap1", "ap2", "ap3"],
    "a role the rule exempts reads every appointment");
  await throwsNamed(() => engine.findById(appointments.__name, "ap3", asAlice),
    "NotFoundError", "Bob's child's appointment is Not Found for Alice");
}

console.log("through: a parent books for their own child, not anyone's");
{
  const own = await engine.create(appointments.__name, { childId: "c-ava", status: "booked" }, asAlice);
  eqJson((own as any).data?.childId ?? (own as any).childId, "c-ava",
    "the child is kept — a through column is never stamped with the actor's id");
  await throwsNamed(() => engine.create(appointments.__name, { childId: "c-max", status: "booked" }, asAlice),
    "ValidationError", "booking for someone else's child is refused");
  await throwsNamed(() => engine.update(appointments.__name, "ap1", { childId: "c-max" }, asAlice),
    "ValidationError", "nor can an appointment be moved onto their child");
  const onBehalf = await engine.create(appointments.__name, { childId: "c-max", status: "booked" }, asAdmin);
  ok(!!onBehalf, "an administrator books for any child");
}

// ── An organisation's rows are its members' ────────────────────────────────

console.log("member scope: an organisation's rows reach its members, and no one else");
{
  const rania = { user: { id: "u-rania", email: "rania@burjeel.example", role: "Recruiter" } };
  const ops = { user: { id: "u-ops", email: "ops@medstaff.example", role: "Agency User" } };
  const both = { user: { id: "u-both", email: "both@example.test", role: "Recruiter" } };
  const newcomer = { user: { id: "u-new", email: "new@qa.example", role: "Recruiter" } };
  eqJson(ids((await engine.query(openings.__name, {}, rania)).data), ["o1", "o2"],
    "a Burjeel member reads Burjeel's openings, found by email in any case");
  eqJson(ids((await engine.query(openings.__name, {}, ops)).data), ["o3"], "a MedStaff member reads MedStaff's");
  eqJson(ids((await engine.query(openings.__name, {}, both)).data), ["o1", "o2", "o3"],
    "a member of both reads both");
  eqJson(ids((await engine.query(openings.__name, {}, newcomer)).data), [],
    "a new account in no organisation reads none (QA D-59)");
  eqJson((await engine.query(openings.__name, {}, newcomer)).total, 0, "and counts none");
  eqJson(ids((await engine.query(openings.__name, {}, {})).data), ["o1", "o2", "o3"],
    "a visitor who is not signed in browses the public board (reads: \"visitors\")");
  await throwsNamed(() => engine.update(openings.__name, "o1", { title: "x" }, {}),
    "NotFoundError", "but changes nothing on it");
  eqJson(ids((await engine.query(openings.__name, {}, asAdmin)).data), ["o1", "o2", "o3"],
    "an exempt role reads every organisation's");
  eqJson(ids((await engine.query(orgMembers.__name, { filter: { email: "new@qa.example" } }, newcomer)).data), [],
    "a newcomer's own-membership lookup finds nothing, so a page falls back to nothing");
  eqJson(ids((await engine.query(orgMembers.__name, {}, rania)).data), ["m1", "m3"],
    "the membership record is scoped by the same rule: Burjeel's members only");
  await throwsNamed(() => engine.update(openings.__name, "o3", { title: "taken" }, rania),
    "NotFoundError", "Rania cannot change MedStaff's opening");

  const made = await engine.create(openings.__name, { title: "Theatre Nurse" }, rania);
  eqJson(made.data.organisationId, BURJEEL, "a member of one organisation files in it without saying so");
  await throwsNamed(() => engine.create(openings.__name, { title: "x", organisationId: MEDSTAFF }, rania),
    "ValidationError", "and cannot file in another");
  await throwsNamed(() => engine.create(openings.__name, { title: "x" }, both),
    "ValidationError", "a member of two is asked which");
  await throwsNamed(() => engine.update(openings.__name, "o1", { organisationId: MEDSTAFF }, rania),
    "ValidationError", "a row is not moved to an organisation they are not in");

  const founded = await engine.create(orgMembers.__name, { organisationId: "org-qa-agency", email: "new@qa.example" }, newcomer);
  eqJson(founded.data.organisationId, "org-qa-agency", "whoever registers an organisation becomes its first member");
  eqJson(ids((await engine.query(orgMembers.__name, {}, newcomer)).data), [founded.data.id], "and then reads it");
  await throwsNamed(() => engine.create(orgMembers.__name, { organisationId: BURJEEL, email: "new@qa.example" }, newcomer),
    "ValidationError", "but no one joins an organisation that has members on their own say-so");
  ROWS[openings.__name] = ROWS[openings.__name].filter((r) => r.id !== made.data.id);
  ROWS[orgMembers.__name] = ROWS[orgMembers.__name].filter((r) => r.id !== founded.data.id);
}

// ── An exempt role that still reads only some rows (`readsFor`) ───────────
// DITANS, 2026-12-17: candidates were exempt from the organisation scope on jobs
// so they could browse the board, and so read every job — drafts, confidential
// ones, agency fees. They now read the live ones and the ones they applied to.

console.log("readsFor: a candidate reads live openings and the ones they applied to");
{
  const alice = { user: { id: ALICE, role: "candidate" } };
  const bob = { user: { id: BOB, role: "candidate" } };
  const keyAsCandidate = { user: { id: "key-1", role: "candidate", apiKey: true } };
  eqJson(ids((await engine.query(openings.__name, {}, alice)).data), ["o1", "o3"],
    "Alice reads the live opening and the closed one she applied to, not the draft");
  eqJson((await engine.query(openings.__name, {}, alice)).total, 2, "and the total counts those");
  eqJson(ids((await engine.query(openings.__name, {}, bob)).data), ["o1"], "Bob, who applied to none, reads the live one");
  eqJson(ids((await engine.query(openings.__name, {}, keyAsCandidate)).data), ["o1"],
    "a key acting as a candidate has no applications: the live ones only");
  await throwsNamed(() => engine.findById(openings.__name, "o2", alice), "NotFoundError", "the draft is Not Found to a candidate");
  ok(!!(await engine.findById(openings.__name, "o3", alice)), "the closed opening she applied to opens for her");
  await throwsNamed(() => engine.findById(openings.__name, "o3", bob), "NotFoundError", "and not for Bob");
  eqJson(ids((await engine.query(openings.__name, { filters: { status: "draft" } } as any, alice)).data), [],
    "asking for drafts by name reads none");
  // Writes keep the exemption: a candidate's process that acts on an opening still runs.
  const touched = await engine.update(openings.__name, "o1", { title: "ICU Staff Nurse (night)" }, alice);
  ok(!!touched, "a write the exemption allowed is still allowed");
  await engine.update(openings.__name, "o1", { title: "ICU Staff Nurse" }, asAdmin);
  // Everyone else is as they were.
  eqJson(ids((await engine.query(openings.__name, {}, { user: { id: "u-rania", email: "rania@burjeel.example", role: "Recruiter" } })).data),
    ["o1", "o2"], "a member still reads their organisation's openings, drafts included");
  eqJson(ids((await engine.query(openings.__name, {}, {})).data), ["o1", "o2", "o3"], "a visitor's server read is unchanged");
  eqJson(ids((await engine.query(openings.__name, {}, asAdmin)).data), ["o1", "o2", "o3"], "an exempt role with no readsFor reads every one");
}

// ── A guest's own rows ─────────────────────────────────────────────────────
// TCommerce, 2026-10-06: a signed-out shopper added to a cart the cart page
// could never read back — the rule scoped carts to a customer, and a guest has
// none, so the read failed closed. `guestColumn` names the column their guest
// token is in.

const asGuestOne = { guest: GUEST_ONE };
const asGuestTwo = { guest: GUEST_TWO };
const asNobody = {};

console.log("guest: a visitor reads the cart they filled, and nobody else's");
{
  eqJson(ids((await engine.query("Cart", {}, asGuestOne)).data), ["cart-g1"], "guest one reads their cart");
  eqJson(ids((await engine.query("Cart", {}, asGuestTwo)).data), ["cart-g2"], "guest two reads theirs");
  eqJson(ids((await engine.query("Cart", {}, asNobody)).data), [], "no token, no cart — still closed");
  await throwsNamed(() => engine.findById(carts.__name, "cart-g2", asGuestOne),
    "NotFoundError", "another guest's cart is Not Found");
  ok(!!(await engine.findById(carts.__name, "cart-g1", asGuestOne)), "their own by id");
  eqJson(ids((await engine.query("Cart", {}, asBob)).data), ["cart-bob"],
    "a signed-in customer with no guest token reads only their own");
}

console.log("guest: the lines of a guest's cart are reachable through it");
{
  eqJson(ids((await engine.query("CartItem", {}, asGuestOne)).data), ["ci1"], "guest one's lines");
  eqJson(ids((await engine.query("CartItem", {}, asNobody)).data), [], "nobody's lines without a token");
  await throwsNamed(() => engine.create(cartItems.__name, { cartId: "cart-g2", quantity: 1 }, asGuestOne),
    "ValidationError", "a guest cannot add to another guest's cart");
}

console.log("guest: a cart a guest makes carries their token, whatever the body says");
{
  const made: any = await engine.create(carts.__name, { status: "open", guestToken: GUEST_TWO }, asGuestOne);
  const row = made?.data ?? made;
  const stored = ROWS[carts.__name].find((r) => r.id === row.id);
  eqJson(stored.guestToken, GUEST_ONE, "stored with the visitor's own token, not the one sent — and in the clear, though marked sensitive");
  ok(row.guestToken !== GUEST_ONE, "while what is answered masks it, as a sensitive column is");
  ok(ids((await engine.query("Cart", {}, asGuestOne)).data).includes(row.id), "and they read it back");
  ok(!ids((await engine.query("Cart", {}, asGuestTwo)).data).includes(row.id), "the token they named does not");
}

console.log("guest: after signing in, the guest cart is still theirs");
{
  const signedIn = { user: { id: ALICE, role: "member" }, guest: GUEST_ONE };
  const mine = ids((await engine.query("Cart", {}, signedIn)).data);
  ok(mine.includes("cart-g1"), "the cart filled as a guest");
  ok(!mine.includes("cart-g2") && !mine.includes("cart-bob"), "and nobody else's");
}

// ── A filter in the column's own type ──────────────────────────────────────
// TCommerce and ToroCommerce (forge-v3, 2026-10-07): `where: { isActive: true }`
// reached the engine as the TEXT "true", the driver wrote it as false, and both
// shops' home pages listed exactly their inactive products.

const products = makeTable("products", ["id", "name", "isActive", "stock", "createdAt"]);
products.isActive.columnType = "PgBoolean"; products.isActive.dataType = "boolean";
products.stock.columnType = "PgInteger"; products.stock.dataType = "number";
ROWS.products = [
  { id: "p1", name: "Linen Shirt", isActive: false, stock: 0, createdAt: d(1) },
  { id: "p2", name: "Oxford Shirt", isActive: true, stock: 4, createdAt: d(2) },
  { id: "p3", name: "Chinos", isActive: true, stock: 4, createdAt: d(3) },
];
engine.registerEntity("products", products, { slug: "products" });

console.log("filters: a yes/no or number filter given as text means what it says");
{
  eqJson(ids((await engine.query("products", { filters: { isActive: "true" } }, asAlice)).data), ["p2", "p3"],
    "isActive=\"true\" lists the active products");
  eqJson(ids((await engine.query("products", { filters: { isActive: "false" } }, asAlice)).data), ["p1"],
    "and \"false\" the inactive one");
  eqJson(ids((await engine.query("products", { filters: { stock: "4" } }, asAlice)).data), ["p2", "p3"],
    "a number column compares as a number");
  eqJson(engine.asColumnValue(products.name, "true"), "true", "a text column keeps its text");
}

// ── row_access rules — the configurable half ───────────────────────────────
//
// Everything above is what the Blueprint declares structurally. These are
// rules as somebody would author them in the rules builder: a condition in
// text, compiled by the shipped compiler into the same WHERE the manifest
// predicates land in.

const RULES = (map: Record<string, any[]>) => { (globalThis as any).__ROW_RULES__ = map; };
const rule = (name: string, condition: string, roles?: string[]) =>
  ({ id: name, name, rule_type: "row_access", model_name: "Announcement",
     is_active: true, config: { whenFeel: condition, ...(roles ? { roles } : {}) } });

console.log("row_access: an authored condition becomes the WHERE clause");
{
  RULES({ announcement: [rule("own posts", "postedByUserId = user.id")] });
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(ids(alice.data), ["a1"], "Alice sees the announcement she posted");
  eqJson(alice.total, 1, "and the total is the scoped count, not the table's");
  const bob = await engine.query(announcements.__name, {}, asBob);
  eqJson(ids(bob.data), ["a2"], "Bob sees his");
}

console.log("row_access: the ats-live hiring-manager shape, end to end");
{
  // Two grants for one role, unioned — "while it is still open, OR where I
  // posted it" — which is the shape ownershipRules[5] actually has.
  RULES({ announcement: [
    rule("open ones", 'title = "Office closed Monday"', ["member"]),
    rule("my own", "postedByUserId = user.id", ["member"]),
  ] });
  const bob = await engine.query(announcements.__name, {}, asBob);
  eqJson(ids(bob.data), ["a1", "a2"], "Bob reaches a1 by condition and a2 by authorship");
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(ids(alice.data), ["a1"], "Alice reaches a1 twice over, and still only a1");
}

console.log("row_access: a role no rule addresses reaches nothing");
{
  RULES({ announcement: [rule("managers only", "true", ["manager"])] });
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(ids(alice.data), [], "rules exist, none addressed to member → no rows");
  const mgr = await engine.query(announcements.__name, {}, { user: { id: "m", role: "manager" } });
  eqJson(ids(mgr.data), ["a1", "a2"], "and the role the rule names reaches every row");
}

console.log("row_access: a rule that cannot become SQL is refused, not ignored");
{
  // Post-filtering this in memory would hide rows the count still counted.
  RULES({ announcement: [rule("unenforceable", 'upper(title) = "X"')] });
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(ids(alice.data), [], "no rows rather than every row");
  eqJson(alice.total, 0, "and the total agrees, because it is the same WHERE");
}

console.log("row_access: a rule ANDs with the ownership predicate, never replaces it");
{
  RULES({ invoice: [{ id: "r", name: "paid only", rule_type: "row_access",
                      model_name: "Invoice", is_active: true,
                      config: { whenFeel: 'status = "paid"' } }] });
  const alice = await engine.query(invoices.__name, {}, asAlice);
  eqJson(ids(alice.data), ["i1"], "Alice's own invoices, narrowed to the paid one");
  const bob = await engine.query(invoices.__name, {}, asBob);
  eqJson(ids(bob.data), [], "Bob's invoice is his, but it is not paid");
}

RULES({});

console.log("own readers: a field read on the reader's own rows, masked on everyone else's");
{
  // DITANS, 2026-12-22: readers were roles alone, so anyone who signed up as an employer read every
  // organisation's signatory details. A recruiter now reads their own organisation's and the mask of the rest.
  const rania = { user: { id: "u-rania", email: "rania@burjeel.example", role: "Recruiter" } };
  const both = { user: { id: "u-both", email: "both@example.test", role: "Recruiter" } };
  const outsider = { user: { id: "u-new", email: "new@nowhere.example", role: "Recruiter" } };
  const byId = (rows: any[]) => Object.fromEntries(rows.map((r) => [r.id, r.signatoryEmail]));
  // Count the engine's id-only selects on this table: the own-row question, asked once for the whole list.
  const select = fakeDb.select;
  let ownQueries = 0;
  (fakeDb as any).select = (shape?: Shape) => {
    const b = select(shape);
    const from = b.from;
    b.from = (t: any) => { if (t === organisations && shape && Object.keys(shape).join() === "id") ownQueries++; return from(t); };
    return b;
  };
  const list = await engine.query(organisations.__name, {}, rania);
  (fakeDb as any).select = select;
  eqJson(ownQueries, 1, "the rows of one list are asked about together, in one query");
  eqJson(ids(list.data), [BURJEEL, MEDSTAFF].sort(), "every organisation's profile is still read by everyone");
  eqJson(byId(list.data), { [BURJEEL]: "signatory@burjeel.example", [MEDSTAFF]: "s•••@medstaff.example" },
    "a Burjeel recruiter reads Burjeel's signatory and the mask of MedStaff's");
  eqJson((await engine.findById(organisations.__name, MEDSTAFF, rania)).signatoryEmail, "s•••@medstaff.example",
    "one record behaves as the list does");
  eqJson((await engine.findById(organisations.__name, BURJEEL, rania)).signatoryEmail, "signatory@burjeel.example",
    "and gives the member their own");
  eqJson(byId((await engine.query(organisations.__name, {}, both)).data),
    { [BURJEEL]: "signatory@burjeel.example", [MEDSTAFF]: "signatory@medstaff.example" },
    "a member of both reads both");
  eqJson(byId((await engine.query(organisations.__name, {}, outsider)).data),
    { [BURJEEL]: "s•••@burjeel.example", [MEDSTAFF]: "s•••@medstaff.example" },
    "a recruiter of no organisation reads only masks");
  eqJson(byId((await engine.query(organisations.__name, {}, asAdmin)).data),
    { [BURJEEL]: "signatory@burjeel.example", [MEDSTAFF]: "signatory@medstaff.example" },
    "a reader of every row reads every row");
  eqJson(byId((await engine.query(organisations.__name, {}, { user: { id: "u-cand", email: "rania@burjeel.example", role: "candidate" } })).data),
    { [BURJEEL]: "s•••@burjeel.example", [MEDSTAFF]: "s•••@medstaff.example" },
    "a role in neither list reads masks, even with a member's address");
  eqJson(byId((await engine.query(organisations.__name, {}, {})).data),
    { [BURJEEL]: "s•••@burjeel.example", [MEDSTAFF]: "s•••@medstaff.example" }, "and so does a visitor");
}

console.log("maskWhere: a column masked on some rows only");
{
  // DITANS, 2026-12-24: an employer's name is public on the board, and is the one thing a confidential
  // employer keeps from it. MedStaff is always confidential; Burjeel is not.
  const names = (rows: any[]) => Object.fromEntries(rows.map((r) => [r.id, r.name]));
  const outsider = { user: { id: "u-new", email: "new@nowhere.example", role: "Recruiter" } };
  const ops = { user: { id: "u-ops", email: "ops@medstaff.example", role: "Agency User" } };
  const medstaffRecruiter = { user: { id: "u-ms", email: "both@example.test", role: "Recruiter" } };
  eqJson(names((await engine.query(organisations.__name, {}, {})).data), { [BURJEEL]: "Burjeel", [MEDSTAFF]: null },
    "a visitor reads Burjeel's name and not the confidential employer's");
  eqJson(names((await engine.query(organisations.__name, {}, outsider)).data), { [BURJEEL]: "Burjeel", [MEDSTAFF]: null },
    "so does a recruiter of another organisation");
  eqJson(names((await engine.query(organisations.__name, {}, ops)).data), { [BURJEEL]: "Burjeel", [MEDSTAFF]: null },
    "and a member of it whose role is in neither list");
  eqJson((await engine.findById(organisations.__name, MEDSTAFF, medstaffRecruiter)).name, "MedStaff",
    "its own people in `ownReaders` read it on their own row");
  eqJson(names((await engine.query(organisations.__name, {}, asAdmin)).data), { [BURJEEL]: "Burjeel", [MEDSTAFF]: "MedStaff" },
    "a reader reads it on every row");
  const before = ROWS[organisations.__name].map((r: any) => ({ ...r }));
  for (const r of ROWS[organisations.__name]) if (r.id === MEDSTAFF) r.alwaysConfidential = false;
  eqJson((await engine.findById(organisations.__name, MEDSTAFF, {})).name, "MedStaff", "a row the condition does not hold on is read by anyone");
  ROWS[organisations.__name] = before;
}

console.log("maskWhere: every chart shape reads the masked column as the reader may");
{
  // A chart's expression is in SELECT and in GROUP BY. A value bound there is $1 in one and $2 in the other, which
  // Postgres reads as two expressions and refuses, so no value in it may be bound. And only plain grouping asked
  // whether the row was masked: by month, in bands, as a total or a tile, the hidden rows were still read.
  const written = (n: any): string =>
    n?.__col ? n.__col
      : n?.__agg ? `${n.__agg}(${n.c ? written(n.c) : ""})`
      : n?.parts ? n.parts.map(written).join(" ")
      : n?.op === "raw" ? n.text.split("?").map((t: string, i: number) => t + (i < (n.values ?? []).length ? written(n.values[i]) : "")).join("")
      : n?.op === "and" ? n.conds.map(written).join(" and ")
      : "<bound>";
  const select = fakeDb.select;
  const sent = async (user: any, run: (ctx: any) => Promise<any>) => {
    let shown: any, by: any[] = [];
    const chain: any = new Proxy({}, { get: (_t, k) =>
      k === "then" ? (done: any) => done([]) : (...a: any[]) => { if (k === "groupBy") by = a; return chain; } });
    (fakeDb as any).select = (shape: any) => { shown ??= shape; return chain; };
    try { await run({ user }); } finally { (fakeDb as any).select = select; }
    return { shown: Object.values(shown).map(written), by: by.map(written) };
  };
  const n = { key: "n", aggregation: "count" };
  const query = (x: any) => (ctx: any) => engine.resolveQuery({ op: "query", entity: organisations.__name, measures: [n], ...x } as any, ctx);
  const series = (x: any) => (ctx: any) => engine.resolveSeries({ op: "series", entity: organisations.__name, ...x } as any, ctx);
  const m = "CASE WHEN alwaysConfidential IN (true) THEN NULL ELSE name END";
  const recruiter = { id: "u-new", email: "new@nowhere.example", role: "Recruiter" };
  const shapes: Array<[string, (ctx: any) => Promise<any>, (c: string) => { shown: string[]; by: string[] }]> = [
    ["a query's group", query({ dimensions: [{ field: "name" }] }), (c) => ({ shown: [c, "count()"], by: [c] })],
    ["a query's month", query({ dimensions: [{ field: "name", bucket: "month" }] }),
      (c) => ({ shown: [`date_trunc('month', ${c})`, "count()"], by: [`date_trunc('month', ${c})`] })],
    ["a query's band", query({ dimensions: [{ field: "name", ranges: [{ to: 5 }] }] }),
      (c) => ({ shown: [`CASE WHEN ${c} < 5 THEN 0 END`, "count()"], by: [`CASE WHEN ${c} < 5 THEN 0 END`] })],
    ["a query's totals", query({ measures: ["count", "sum", "avg", "min", "max", "median"].map((a) => ({ key: a, field: "name", aggregation: a })) }),
      (c) => ({ shown: ["count()", `sum(${c})`, `avg(${c})`, `min(${c})`, `max(${c})`, `percentile_cont(0.5) within group (order by ${c})`], by: [] })],
    ["a series' label", series({ groupBy: "name" }), (c) => ({ shown: [c, "count()"], by: [c] })],
    ["a series' month", series({ groupBy: "name", bucket: "month" }),
      (c) => ({ shown: [`date_trunc('month', ${c})`, "count()"], by: [`date_trunc('month', ${c})`] })],
    ["a series' total", series({ groupBy: "id", agg: { fn: "max", field: "name" } }), (c) => ({ shown: ["id", `max(${c})`], by: ["id"] })],
    ["a running total", series({ agg: { fn: "running_sum", field: "name" }, orderByCol: "name" }),
      (c) => ({ shown: [c, `SUM(${c}) OVER (ORDER BY ${c})`], by: [] })],
    ["a tile", (ctx) => engine.resolveAggregate({ op: "aggregate", entity: organisations.__name, metrics: { top: { fn: "max", field: "name" } } } as any, ctx),
      (c) => ({ shown: [`max(${c})`], by: [] })],
  ];
  for (const [what, run, want] of shapes) {
    eqJson(await sent(recruiter, run), want(m), `${what} is empty on the rows it is masked on, and binds no value`);
    eqJson(await sent(asAdmin.user, run), want("name"), `${what} is the column itself to a reader of every row`);
  }
}

console.log("visitorsWhere: a visitor reads what is published");
{
  // Postings are openings whose rule also names `visitorsWhere` (projected from the fixture).
  ROWS[postings.__name] = ROWS[openings.__name].map((r: any) => ({ ...r, id: r.id.replace("o", "p") }));
  eqJson(ids((await engine.query(postings.__name, {}, {})).data), ["p1"], "a visitor reads the live posting only");
  await throwsNamed(() => engine.findById(postings.__name, "p2", {}), "NotFoundError", "a draft is Not Found to a visitor, by id too");
  eqJson(ids((await engine.query(postings.__name, {}, { user: { id: "u-rania", email: "rania@burjeel.example", role: "Recruiter" } })).data),
    ["p1", "p2"], "a member still reads their organisation's, drafts included");
  eqJson(ids((await engine.query(postings.__name, {}, asAdmin)).data), ["p1", "p2", "p3"], "an exempt role reads every one");
  eqJson(ids((await engine.query(openings.__name, {}, {})).data), ["o1", "o2", "o3"], "a rule without it lets a visitor read every row, as before");
}

console.log("readsFor: a process acting for the role reads as its exemption allows");
{
  // DITANS, 2026-12-24: a candidate's Submit Application looks up the employer's people to tell them.
  const alice = { user: { id: ALICE, role: "candidate" } };
  eqJson(ids((await engine.query(openings.__name, {}, { ...alice, via: "workflow:FLOW-014" })).data), ["o1", "o2", "o3"],
    "a process acting for Alice reads every opening her role is exempt for");
  eqJson(ids((await engine.query(openings.__name, {}, alice)).data), ["o1", "o3"], "Alice herself still reads only hers and the live one");
  eqJson(ids((await engine.query(openings.__name, {}, { ...alice, via: "api" })).data), ["o1", "o3"], "and so does a call made as her");
}

console.log("foreign-key names: a name never reads around the scope of the entity it names");
{
  // Both announcements are everyone's to read; one is about Alice's child, the other about Bob's.
  const rows = ROWS[announcements.__name];
  rows.push({ id: "a-ava", postedByUserId: "c-ava", title: "About Ava", createdAt: d(10) },
            { id: "a-max", postedByUserId: "c-max", title: "About Max", createdAt: d(11) });
  const labels = (list: any[]) => Object.fromEntries(list.filter((r) => r.id.startsWith("a-")).map((r) => [r.id, r.postedByUserIdLabel]));
  const alice = await engine.query(announcements.__name, {}, asAlice);
  eqJson(labels(alice.data), { "a-ava": "Ava", "a-max": "" }, "a list gives Alice her child's name and none for Bob's child");
  const bob = await engine.query(announcements.__name, {}, asBob);
  eqJson(labels(bob.data), { "a-ava": "", "a-max": "Max" }, "and Bob the reverse");
  eqJson((await engine.findById(announcements.__name, "a-max", asAlice)).postedByUserIdLabel, "", "one record behaves as the list does");
  eqJson((await engine.findById(announcements.__name, "a-max", asBob)).postedByUserIdLabel, "Max", "and gives the owner the name");
  eqJson((await engine.findById(announcements.__name, "a-max", asAdmin)).postedByUserIdLabel, "Max", "a role the rule leaves unscoped sees every name");
  eqJson((await engine.findById(announcements.__name, "a-max", asAlice)).postedByUserId, "c-max", "the id itself is untouched");
  rows.length -= 2;
}

done("ownership-scope");
