/**
 * The application tunes its automated messages: one its staff switched off is
 * not sent, one they reworded goes out in the new words.
 *
 * Settings for the messages a process sends were stored and nothing read them
 * (2026-12-08): the engine sent what the definition said. Every
 * `send_notification` and `send_email` STEP now asks the application's own
 * `tuneMessage` (`src/lib/app-hooks/messages.ts`) — which workflow (the
 * definition's slug, and its Blueprint id), which step (inside a `for_each`,
 * the inner step), and who it goes to. What the platform sends itself (the
 * email a notification carries, an invitation, a sign-in code) is never asked;
 * a hook that throws sends the message as written.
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
const loop = g.__handlers["for_each"];
const ctx: any = { input: {}, workflowId: "approve-offer", workflowFlowId: "FLOW-012",
                   variables: { name: "Sam", __origin: "https://app.test" }, log: [] };
const reset = () => { g.__asked = []; g.__persisted = []; g.__mailed = []; };

console.log("a step the application leaves alone");
reset();
const plain = await notify({ actionType: "send_notification", __nodeId: "tell_member", title: "Offer for {{name}}", message: "Hi", to: "u-1" }, ctx);
eqJson(g.__asked, [{ workflowId: "approve-offer", flowId: "FLOW-012", stepKey: "tell_member", loopStepKey: null,
                     channel: "notification", recipientUserId: "u-1", recipientEmail: null }],
       "the application is asked which workflow (slug and Blueprint id), which step, and who");
eqJson([plain.sent, g.__persisted[0]?.title], [true, "Offer for Sam"], "and the message goes out as written");

console.log("a notification switched off");
reset();
g.__tune = (a: any) => (a.stepKey === "tell_member" ? { off: true } : null);
const off = await notify({ actionType: "send_notification", __nodeId: "tell_member", channels: ["in_app", "email"], title: "T", message: "M", to: "u-1" }, ctx);
eqJson([off.sent, off.skipped, off.notice], [false, true, "turned off by the application"], "is skipped, and the step says so");
eqJson([g.__persisted.length, g.__mailed.length], [0, 0], "neither the bell nor the email hears of it");

console.log("a notification reworded");
reset();
g.__tune = () => ({ title: "Good news, {{name}}", body: "Your offer is ready" });
const re = await notify({ actionType: "send_notification", __nodeId: "tell_member", channels: ["in_app", "email"], title: "T", message: "M", to: "u-1" }, ctx);
eqJson([re.sent, g.__persisted[0]?.title, g.__persisted[0]?.message], [true, "Good news, Sam", "Your offer is ready"], "the bell holds the new words, read against the step's values");
eqJson([g.__mailed.length, g.__mailed[0]?.subject, String(g.__mailed[0]?.html).includes("Your offer is ready")], [1, "Good news, Sam", true], "the email it carries says them too");
eqJson(g.__asked.length, 1, "and that email is not asked about a second time");

console.log("an email step");
reset();
g.__tune = (a: any) => (a.channel === "email" ? { subject: "Hello {{name}}", body: "New words" } : null);
const sent = await mail({ actionType: "send_email", __nodeId: "mail_member", to: "one@app.test", subject: "Old", body: "Old body" }, ctx);
eqJson([sent.sent, g.__mailed[0]?.subject, g.__mailed[0]?.html], [true, "Hello Sam", "<p>New words</p>"], "goes out in the new words");
eqJson([g.__asked[0].channel, g.__asked[0].stepKey, g.__asked[0].recipientEmail], ["email", "mail_member", "one@app.test"], "the application is told the step and the address");
reset();
g.__tune = () => ({ off: true });
const quiet = await mail({ actionType: "send_email", __nodeId: "mail_member", to: "one@app.test", subject: "Old", body: "x" }, ctx);
eqJson([quiet.sent, quiet.skipped, quiet.notice, g.__mailed.length], [false, true, "turned off by the application", 0], "switched off, it is not sent");

console.log("what the platform sends itself");
reset();
const code = await mail({ actionType: "send_email", to: "one@app.test", subject: "Your code", body: "123", toTheirOwnAddress: true }, ctx);
eqJson([code.sent, g.__asked.length], [true, 0], "a message that is no step (a sign-in code) is never asked, and goes out");
const invite = await mail({ actionType: "send_email", __nodeId: "x", __private: true, __invitation: true, to: "one@app.test", subject: "Join", body: "b" }, ctx);
eqJson([invite.sent, g.__asked.length], [true, 0], "nor is an invitation");

console.log("a step inside a for_each");
reset();
g.__tune = (a: any) => (a.stepKey === "tell_each" ? { title: "Each: {{person}}" } : null);
const looped = await loop({ actionType: "for_each", __nodeId: "every_member", __workflowId: "approve-offer", items: ["u-1", "u-2"], as: "person",
  steps: [{ key: "tell_each", config: { actionType: "send_notification", title: "Old", message: "m", to: "{{person}}" } }] }, ctx);
eqJson(looped.done, 2, "every item runs");
eqJson(g.__asked.map((a: any) => [a.workflowId, a.stepKey, a.loopStepKey, a.recipientUserId]),
       [["approve-offer", "tell_each", "every_member", "u-1"], ["approve-offer", "tell_each", "every_member", "u-2"]],
       "the inner step is asked by its own key, with the loop it runs in and each person");
eqJson(g.__persisted.map((n: any) => n.title), ["Each: u-1", "Each: u-2"], "and each message carries the new words");

console.log("a hook that throws");
reset();
g.__tune = () => { throw new Error("hook broke"); };
const warn = console.warn; console.warn = () => {};
const thrown = await notify({ actionType: "send_notification", __nodeId: "tell_member", title: "As written", message: "m", to: "u-1" }, ctx);
console.warn = warn;
eqJson([thrown.sent, g.__persisted[0]?.title], [true, "As written"], "the message goes out as written");

done("the application tunes its automated messages");
