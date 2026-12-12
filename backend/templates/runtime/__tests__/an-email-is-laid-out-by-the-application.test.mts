/**
 * The application lays out its email: its name, colours and footer around the
 * words, for a process's step, for the email a notification carries and for
 * what the platform sends itself (a sign-in code).
 *
 * Every message went out as `<p>${body}</p>` and the templates a business's
 * staff wrote were never used (DITANS, 2026-12-12). `send_email` now asks the
 * application's `layoutEmail` (`src/lib/app-hooks/email.ts`) once the words
 * and the recipients are settled; a hook that throws, or says nothing, sends
 * the message as before, and a message held back is never laid out.
 *
 * Runs the SHIPPED workflows/index.ts handlers.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";
const g = globalThis as any;
g.__secrets = { SMTP_HOST: "smtp.test", SMTP_USER: "u", SMTP_PASSWORD: "p" };
g.__connected = {};
g.__persisted = [] as any[];
g.__mailed = [] as any[];
g.__invites = [] as any[];
g.__asked = [] as any[];
g.__tune = null;
g.__laid = [] as any[];
g.__layout = null;
g.__users = [
  { id: "u-1", email: "one@app.test", accountType: "Member", isActive: true },
  { id: "u-2", email: "two@app.test", accountType: "Member", isActive: true },
];

installHarness({
  stubs: {
    "@/db": "export const db = { select: () => ({ from: (t) => ({ where: (w) => { const rows = t.__name === 'users' ? globalThis.__users.filter((u) => w.op === 'eq' && (w.col === 'id' ? u.id === w.v : u.accountType === w.v)) : t.__name === 'forge_invites' ? globalThis.__invites.filter((i) => w.op === 'inArray' && w.v.includes(i.email)) : []; const p = Promise.resolve(rows); p.limit = async () => rows; return p; } }) }), insert: (t) => ({ values: (v) => { if (t.__name === 'forge_notifications') globalThis.__persisted.push(v); return { returning: async () => [{ ...v, id: 'n-' + globalThis.__persisted.length }], onConflictDoNothing: () => ({ returning: async () => [v] }), onConflictDoUpdate: async () => [v] }; } }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' }; export const users = { __name: 'users', id: { __col: 'id' }, email: { __col: 'email' }, name: {}, accountType: { __col: 'accountType' }, isActive: {}, activeOrgId: {} }; export const forgeInvites = { __name: 'forge_invites', email: { __col: 'email' } };",
    "@/lib/account": "export const ROLES = ['Candidate', 'Organisation Admin', 'DITANS Operations', 'DITANS Identity Operations'];",
    bcryptjs: "export default { hash: async (s) => '$2b$12$unusable-' + s.length };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = (c, v) => ({ op: 'eq', col: c && c.__col, v }); export const and = (...p) => ({ op: 'and', parts: p }); export const sql = (s, ...v) => { globalThis.__lookup = v[1]; return { __sql: [s, v] }; }; export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    // nodemailer is CommonJS: Node's interop gives the shipped code a named
    // `createTransport` as well as a default, and it calls the named one.
    nodemailer: "export const createTransport = () => ({ sendMail: async (m) => { globalThis.__mailed.push(m); return { messageId: 'mid-1' }; } }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "@/lib/app-hooks/messages": "export async function tuneMessage(ask) { globalThis.__asked.push(ask); const t = globalThis.__tune; if (typeof t === 'function') return t(ask); return null; }",
    "@/lib/app-hooks/email": "export async function layoutEmail(ask) { globalThis.__laid.push(ask); const l = globalThis.__layout; if (typeof l === 'function') return l(ask); return null; }",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});

const mod: any = await import("../workflows/index.ts");
mod.registerDefaultActions();
const notify = g.__handlers["send_notification"];
const mail = g.__handlers["send_email"];
const ctx: any = { input: {}, workflowId: "approve-offer", workflowFlowId: "FLOW-012",
                   variables: { name: "Sam", __origin: "https://app.test" }, log: [] };
const reset = () => { g.__asked = []; g.__laid = []; g.__persisted = []; g.__mailed = []; g.__layout = null; g.__tune = null; };

console.log("an application with nothing to say");
reset();
await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi {{name}}", body: "Your offer" }, ctx);
eqJson([g.__mailed[0]?.html, g.__mailed[0]?.text], ["<p>Your offer</p>", undefined], "the message goes out as it always did");
eqJson(g.__laid.map((a: any) => [a.kind, a.to, a.subject, a.body, a.step?.stepKey, a.step?.flowId]),
       [["step", "one@app.test", "Hi Sam", "Your offer", "tell", "FLOW-012"]],
       "the application is asked with the settled words, the address and which step");

console.log("a layout");
reset();
g.__layout = (a: any) => ({ html: `<div class="brand">${a.body}</div><footer>Brand</footer>`, text: `${a.body}\n-- Brand`, subject: `[Brand] ${a.subject}` });
const out = await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi", body: "Your offer" }, ctx);
eqJson([out.sent, g.__mailed[0]?.html, g.__mailed[0]?.text, g.__mailed[0]?.subject],
       [true, '<div class="brand">Your offer</div><footer>Brand</footer>', "Your offer\n-- Brand", "[Brand] Hi"],
       "the laid-out message, its plain-text version and its subject are what is sent");

console.log("a message staff reworded is laid out in its new words");
reset();
g.__tune = () => ({ body: "New words for {{name}}" });
g.__layout = (a: any) => ({ html: `<div>${a.body}</div>` });
await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi", body: "Old" }, ctx);
eqJson(g.__mailed[0]?.html, "<div>New words for Sam</div>", "tuned first, laid out after");

console.log("the email a notification carries, and one the platform sends");
reset();
g.__layout = (a: any) => ({ html: `<div>${a.kind}</div>` });
await notify({ actionType: "send_notification", __nodeId: "ping", channels: ["in_app", "email"], title: "T", message: "M", to: "u-1" }, ctx);
await mail({ actionType: "send_email", to: "two@app.test", subject: "Your code", body: "123456", __private: true, toTheirOwnAddress: true }, { input: {}, variables: {}, log: [] });
eqJson(g.__laid.map((a: any) => a.kind), ["notification", "platform"], "each says what kind of message it is");
eqJson(g.__laid.map((a: any) => [a.step?.stepKey ?? null, a.recipientUserId]), [["ping", "u-1"], [null, null]], "a notification's email is laid out as its step, for its person");
eqJson(g.__mailed.map((m: any) => m.html), ["<div>notification</div>", "<div>platform</div>"], "and each is laid out");

console.log("a layout that throws, or answers nothing usable");
reset();
g.__layout = () => { throw new Error("boom"); };
await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi", body: "Still sent" }, ctx);
g.__layout = () => ({ html: "   " });
await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi", body: "Blank layout" }, ctx);
eqJson(g.__mailed.map((m: any) => m.html), ["<p>Still sent</p>", "<p>Blank layout</p>"], "the message goes out as written");

console.log("a message switched off is never laid out");
reset();
g.__tune = () => ({ off: true });
await mail({ actionType: "send_email", __nodeId: "tell", to: "one@app.test", subject: "Hi", body: "x" }, ctx);
eqJson([g.__laid.length, g.__mailed.length], [0, 0], "nothing asked, nothing sent");

done();
