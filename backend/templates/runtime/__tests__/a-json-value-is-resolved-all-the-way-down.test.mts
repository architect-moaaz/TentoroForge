/**
 * A JSON value in a workflow write is resolved all the way down.
 *
 * DITANS's photo step (FLOW-144, 2026-12-01) stored
 * `photoChecks: {faces: "{{check_photo.faceCount}}", checkedAt: "$now"}` with
 * the braces and the word $now in it: a db_insert/db_update value that was an
 * object or a list went to the column as written. Inside one, a string with a
 * template or a $ token is worked out; any other string is the author's text.
 *
 * (Stubs as in a-formula-as-a-value-is-worked-out.test.mts.)
 *
 * Was: A formula written as a workflow value is worked out.
 *
 * `{{x = "y" or z}}` or `{{if a = "b" then "c" else "d"}}` in a db_insert /
 * db_update `values` map was kept as its own text: only `{{path}}` and
 * `{{a ?? b}}` were resolved, so the column got the braces or nothing. CARES
 * (kkb5mzo3, 2026-11-10) moved every such value into a set_variable step,
 * which does evaluate. A template that is not a formula is left as before.
 *
 * Runs the SHIPPED workflows/index.ts with the SHIPPED feel-lite.
 * (Stubs shared with today-is-a-calendar-date.test.mts.)
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";
(globalThis as any).__secrets = {};
(globalThis as any).__connected = {};
(globalThis as any).__persisted = [] as any[];
(globalThis as any).__mailed = [];

installHarness({
  stubs: {
    "@/db": "export const db = { insert: (t) => ({ values: (v) => { globalThis.__persisted.push(v); const r = Promise.resolve([v]); r.returning = async () => [{ ...v, id: 'n-1' }]; return r; } }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = (globalThis.__ntf = { __name: 'forge_notifications' });",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = (c, v) => ({ op: 'eq', col: c && c.__col, v }); export const and = (...p) => ({ op: 'and', parts: p }); export const sql = (...a) => ({ __sql: a }); export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    // nodemailer is CommonJS: Node's interop gives the shipped code a named
    // `createTransport` as well as a default, and it calls the named one.
    nodemailer: "export const createTransport = () => ({ sendMail: async (m) => { globalThis.__mailed.push(m); return { messageId: 'mid-1' }; } }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});

const mod: any = await import("../workflows/index.ts");
const ctx: any = { input: {}, user: { id: "u-1", email: "c@example.com" }, variables: {
  check_photo: { faceCount: 1, brightness: 0.72, labels: ["face", "indoor"] },
  confirmedFace: true, draft: "SHOULD-NOT-BE-READ",
}, log: [] };

const before = Date.now();
const row = mod._resolveValueMap({
  photoChecks: {
    automatic: true,
    faces: "{{check_photo.faceCount}}",
    light: "{{check_photo.brightness}}",
    labels: "{{check_photo.labels}}",
    note: "faces seen: {{check_photo.faceCount}}",
    checkedAt: "$now",
    by: "$user.id",
    status: "draft",
    nested: { confirmed: "{{confirmedFace}}", steps: ["{{check_photo.faceCount}}", "kept"] },
  },
  history: ["$today", { at: "$now" }],
  plain: "{{confirmedFace}}",
}, ctx);

const pc: any = row.photoChecks;
eqJson(pc.faces, 1, "a sole template inside a JSON value is its value");
eqJson(pc.light, 0.72, "a number stays a number");
eqJson(pc.labels, ["face", "indoor"], "a list stays a list");
eqJson(pc.note, "faces seen: 1", "a template inside text inside a JSON value is text");
ok(typeof pc.checkedAt === "string" && !Number.isNaN(Date.parse(pc.checkedAt)) && Date.parse(pc.checkedAt) >= before - 1000,
   "$now inside a JSON value is the time, as ISO text");
eqJson(pc.by, "u-1", "$user.id inside a JSON value is the person");
eqJson(pc.status, "draft", "a plain word inside a JSON value is the author's text, never a variable lookup");
eqJson(pc.automatic, true, "a literal boolean is kept");
eqJson(pc.nested, { confirmed: true, steps: [1, "kept"] }, "objects and lists inside are resolved too");
ok(/^\d{4}-\d{2}-\d{2}$/.test((row.history as any)[0]), "$today in a list is the calendar date");
ok(typeof (row.history as any)[1].at === "string", "$now in an object in a list is ISO text");
eqJson(row.plain, true, "a top-level value is resolved as before");
ok(!JSON.stringify(row).includes("{{") && !JSON.stringify(row).includes("$now"), "no braces or $now reach the row");

// The value map given to the payment and call steps (`{x: lineItems}`) is resolved the same way.
const items: any = mod._resolveValueMap({ x: [{ name: "Licence fee", qty: "{{check_photo.faceCount}}" }] }, ctx).x;
eqJson(items, [{ name: "Licence fee", qty: 1 }], "a list of items is filled in");

done("JSON values are resolved");
