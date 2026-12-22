/**
 * A Data Studio report run by the app itself (2026-12-22): conditions beyond
 * equality (`where`), the median, and Studio's periods, including the ones
 * that are over (yesterday, last month) and so have an end.
 *
 * Runs the SHIPPED data-engine.ts against a fake db that evaluates the WHERE
 * tree and the select shape the engine builds. Run via run-studio-conditions-tests.sh.
 */
import { installHarness, eqJson, ok, done } from "./_harness.mts";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));

const text = (c: string) => ({ __col: c, dataType: "string", columnType: "PgText" });
const claims = Object.defineProperties({
  id: text("id"), ownerId: text("ownerId"), status: text("status"), ref: text("ref"), note: text("note"),
  amount: { __col: "amount", dataType: "number", columnType: "PgNumeric" },
  filedAt: { __col: "filedAt", dataType: "date", columnType: "PgTimestamp" },
}, { __name: { value: "claims", enumerable: false } });

const day = (n: number, h = 12) => { const d = new Date(); d.setHours(h, 0, 0, 0); d.setDate(d.getDate() - n); return d; };
const lastMonth = (() => { const d = new Date(); d.setHours(12, 0, 0, 0); d.setDate(1); d.setDate(0); d.setDate(10); return d; })();
const ROWS = [
  { id: "k1", ownerId: "a", status: "Open", ref: "CL-001", note: "", amount: 100, filedAt: day(0) },
  { id: "k2", ownerId: "a", status: "open", ref: "CL-002", note: null, amount: 300, filedAt: day(1) },
  { id: "k3", ownerId: "a", status: "Settled", ref: "XX-003", note: "paid", amount: 900, filedAt: lastMonth },
  { id: "k4", ownerId: "a", status: "Settled", ref: "CL-004", note: "late", amount: 500, filedAt: day(200) },
  { id: "k5", ownerId: "a", status: "Closed", ref: "CL-005", note: "x", amount: 50, filedAt: day(400) },
];

const val = (e: any, row: any): any => (e?.__col !== undefined ? row[e.__col] : e);
const lowerOf = (e: any, row: any) => { const v = val(e.values[0], row); return v === null || v === undefined ? null : String(v).toLowerCase(); };
function matches(row: any, c: any): boolean {
  if (!c) return true;
  const v = c.col !== undefined ? row[c.col] : undefined;
  switch (c.op) {
    case "eq": return v === c.val;
    case "ne": return v !== c.val;
    case "gt": return v > c.val;
    case "gte": return v >= c.val;
    case "lt": return v < c.val;
    case "lte": return v <= c.val;
    case "in": return c.expr ? c.vals.includes(lowerOf(c.expr, row)) : c.vals.includes(v);
    case "ilike": { const s = val(c.expr.values[0], row); return s != null && String(s).toLowerCase().includes(String(c.pat).slice(1, -1).toLowerCase()); }
    case "isNull": return v === null || v === undefined;
    case "isNotNull": return v !== null && v !== undefined;
    case "and": return c.conds.every((x: any) => matches(row, x));
    case "or": return c.conds.some((x: any) => matches(row, x));
    case "raw": {
      const t = c.text.trim();
      if (t === "false") return false;
      if (t === "?::text = ''") return String(val(c.values[0], row)) === "";
      if (t === "?::text <> ''") return String(val(c.values[0], row)) !== "";
      const m = /^lower\(\?::text\) (=|<>) lower\(\?\)$/.exec(t);
      if (m) { const eq = String(val(c.values[0], row)).toLowerCase() === String(c.values[1]).toLowerCase(); return m[1] === "=" ? eq : !eq; }
      throw new Error(`fake db cannot match ${t}`);
    }
  }
  throw new Error(`fake db cannot match ${JSON.stringify(c)}`);
}
function measure(e: any, rows: any[]): unknown {
  const vals = (c: any) => rows.map((r) => r[c.__col]).filter((v) => v !== null && v !== undefined).sort((a, b) => a - b);
  if (e.__agg === "count") return rows.length;
  if (e.__agg === "sum") return String(vals(e.c).reduce((a: number, b: number) => a + b, 0));
  if (e.op === "raw" && /percentile_cont\(0\.5\)/.test(e.text)) {
    const xs = vals(e.values[0]); if (!xs.length) return null;
    const mid = Math.floor(xs.length / 2); return String(xs.length % 2 ? xs[mid] : (xs[mid - 1] + xs[mid]) / 2);
  }
  throw new Error(`fake db cannot total ${JSON.stringify(e)}`);
}
let lastWhere: any = null;
function run(state: any): any[] {
  lastWhere = state.where;
  const rows = ROWS.filter((r) => matches(r, state.where));
  const keys = Object.keys(state.shape);
  const dims = keys.filter((k) => k.startsWith("d")), ms = keys.filter((k) => k.startsWith("m"));
  const groups = new Map<string, any[]>();
  for (const r of rows) { const id = JSON.stringify(dims.map((k) => val(state.shape[k], r))); (groups.get(id) ?? groups.set(id, []).get(id)!).push(r); }
  if (!dims.length && !groups.size) groups.set("[]", []);
  return [...groups.entries()].map(([id, g]) => {
    const o: any = {}; JSON.parse(id).forEach((v: any, i: number) => { o[dims[i]] = v; });
    for (const k of ms) o[k] = measure(state.shape[k], g);
    return o;
  });
}
function builder(shape: any) {
  const state: any = { shape };
  const b: any = {
    from() { return b; }, where(c: any) { state.where = c; return b; }, groupBy() { return b; }, orderBy() { return b; }, limit() { return b; },
    then(res: any, rej: any) { return Promise.resolve().then(() => run(state)).then(res, rej); },
  };
  return b;
}
(globalThis as any).__FAKE_DB__ = { select: (shape?: any) => builder(shape) };

const DRIZZLE = `
const c = (col) => col.__col;
export const eq = (col, val) => ({ op: "eq", col: c(col), val });
export const ne = (col, val) => ({ op: "ne", col: c(col), val });
export const gt = (col, val) => ({ op: "gt", col: c(col), val });
export const gte = (col, val) => ({ op: "gte", col: c(col), val });
export const lt = (col, val) => ({ op: "lt", col: c(col), val });
export const lte = (col, val) => ({ op: "lte", col: c(col), val });
export const ilike = (expr, pat) => ({ op: "ilike", expr, pat });
export const isNull = (col) => ({ op: "isNull", col: c(col) });
export const isNotNull = (col) => ({ op: "isNotNull", col: c(col) });
export const and = (...conds) => ({ op: "and", conds: conds.filter(Boolean) });
export const or = (...conds) => ({ op: "or", conds: conds.filter(Boolean) });
export const inArray = (col, vals) => col.__col !== undefined ? ({ op: "in", col: c(col), vals }) : ({ op: "in", expr: col, vals });
export const desc = (x) => ({ __order: "desc", c: x });
export const asc = (x) => ({ __order: "asc", c: x });
export const count = (x) => ({ __agg: "count", c: x });
export const countDistinct = (x) => ({ __agg: "countDistinct", c: x });
export const sum = (x) => ({ __agg: "sum", c: x });
export const avg = (x) => ({ __agg: "avg", c: x });
export const min = (x) => ({ __agg: "min", c: x });
export const max = (x) => ({ __agg: "max", c: x });
export const getTableName = (t) => t.__name;
export const getTableColumns = (t) => ({ ...t });
export function sql(strings, ...values) { return { op: "raw", text: strings.raw.join("?"), values }; }
sql.raw = (s) => ({ __raw: s });
sql.join = (parts) => ({ op: "raw", text: "join", parts });
`;

installHarness({
  stubs: {
    "@/db": "export const db = globalThis.__FAKE_DB__;",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "drizzle-orm": DRIZZLE,
    "./fk-roles": "export const FK_ROLES = {};\nexport const fkRole = () => undefined;\nexport const isDomainFk = () => false;\n",
    "./sensitive-columns": "export const sensitiveColumnsFor = () => ({});\n",
    "./searchable-columns": "export const searchableColumnsFor = () => [];\n",
    "./sensitive-crypto":
      "export const encryptSensitive = async (v) => v;\nexport const decryptSensitive = async (v) => v;\n" +
      "export const mask = (v) => v;\nexport const looksMasked = () => false;\n",
    "@/lib/rules":
      "export const filterFields = async (_e, r) => r;\n" +
      "export const validateEntity = async () => ({ valid: true, errors: [] });\n" +
      "export const evaluateRuleSet = async () => ({ errors: [], patches: {}, sideEffects: [] });\n" +
      "export const rowAccessRulesFor = async () => [];\n",
    "./events/bus": "export const emitEventAndProcess = async () => {};\n",
    "./ownership-rules": "export const ownershipRulesFor = () => [];\n",
  },
  redirect: { "@/lib/rules/row-access-sql": join(HERE, "..", "rules", "row-access-sql.ts") },
});

const engine = await import("../data-engine.ts");
engine.registerEntity("claims", claims, { slug: "claims" });
const admin = { user: { id: "root", role: "admin" } };
const n = { key: "n", aggregation: "count" as const };
const q = (extra: any) => engine.resolveQuery({ entity: "claims", op: "query", measures: [n], ...extra }, admin);
const total = async (extra: any) => ((await q(extra))[0] as any).n;

console.log("conditions beyond equality, Studio's words");
{
  ok(await total({ where: [{ field: "status", op: "is", value: "OPEN" }] }) === 2, "“is” on text ignores capitals, as Studio's does");
  ok(await total({ where: [{ field: "status", op: "is_not", value: "open" }] }) === 3, "“is not”");
  ok(await total({ where: [{ field: "status", op: "in", value: ["settled", "closed"] }] }) === 3, "“is one of”, capitals ignored");
  ok(await total({ where: [{ field: "amount", op: "gt", value: 300 }] }) === 2, "“more than”");
  ok(await total({ where: [{ field: "amount", op: "gte", value: 300 }] }) === 3, "“at least”");
  ok(await total({ where: [{ field: "amount", op: "lte", value: 100 }] }) === 2, "“at most”");
  ok(await total({ where: [{ field: "amount", op: "between", value: [100, 500] }] }) === 3, "“between” takes both ends");
  ok(await total({ where: [{ field: "ref", op: "contains", value: "cl-" }] }) === 4, "“contains”");
  ok(await total({ where: [{ field: "note", op: "empty" }] }) === 2, "“is empty” counts blanks and nothing");
  ok(await total({ where: [{ field: "note", op: "not_empty" }] }) === 3, "“is not empty”");
  ok(await total({ where: [{ field: "status", op: "is", value: "Settled" }, { field: "amount", op: "gt", value: 600 }] }) === 1, "every condition is met");
  ok(await total({ filter: { ownerId: "a" }, where: [{ field: "amount", op: "lt", value: 100 }] }) === 1, "with the app's own filter");
  const since = day(1, 0).toISOString();
  ok(await total({ where: [{ field: "filedAt", op: "gte", value: since }] }) === 2, "a date compared as a date, from its text");
}

console.log("a condition that cannot be right reads nothing, never everything");
{
  ok(await total({ where: [{ field: "nope", op: "is", value: 1 }] }) === 0, "a column the record does not have");
  ok(await total({ where: [{ field: "amount", op: "between", value: [1] }] }) === 0, "a between with one end");
  ok(await total({ where: [{ field: "status", op: "in", value: [] }] }) === 0, "an empty list");
  ok(await total({ where: [{ field: "status", op: "sounds_like", value: "x" } as any] }) === 0, "an op it does not know");
}

console.log("the median");
{
  const rows = await engine.resolveQuery({ entity: "claims", op: "query", measures: [{ key: "mid", aggregation: "median", field: "amount" }] }, admin);
  eqJson(rows, [{ mid: 300 }], "the middle amount of five");
  const by = await engine.resolveQuery({ entity: "claims", op: "query", measures: [{ key: "mid", aggregation: "median", field: "amount" }],
    where: [{ field: "status", op: "is", value: "Settled" }] }, admin);
  eqJson(by, [{ mid: 700 }], "of an even count, halfway between the middle two");
}

console.log("Studio's periods, and an end for the ones that are over");
{
  ok(await total({ timeField: "filedAt", window: "yesterday" }) === 1, "yesterday is yesterday only — not today");
  ok(await total({ timeField: "filedAt", window: "last_month" }) === 1, "last month ends where this month starts");
  ok(await total({ timeField: "filedAt", window: "last_90_days" }) >= 2, "the last ninety days");
  ok(await total({ timeField: "filedAt", window: "this_year" }) === await total({ timeField: "filedAt", window: "year" }), "this year is the app's year");
  const now = new Date();
  const mon = new Date(now); mon.setHours(0, 0, 0, 0); mon.setDate(mon.getDate() - ((mon.getDay() + 6) % 7));
  await q({ timeField: "filedAt", window: "this_week" });
  const from = JSON.stringify(lastWhere).match(/"op":"gte","col":"filedAt","val":"([^"]+)"/);
  ok(from && new Date(from[1]).getTime() === mon.getTime(), "a week starts on Monday, as in Studio");
}

done("studio conditions in the app");
