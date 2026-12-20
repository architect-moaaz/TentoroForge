/**
 * A step in a connected system (`actionType: "connector_action"`) sends what
 * its connector says: the action's request with the step's inputs filled in,
 * signed with this side's `CONN_<CONNECTOR>_<FIELD>` keys, its outputs read
 * from the answer by path, and a refusal explained in the connector's own
 * words with the fix. An app not connected yet is told so, and the run goes
 * on. Runs the SHIPPED connector-action.ts and the handler in index.ts.
 *
 * Parity with what Forge sends when it tests a connection
 * (services/connections/runner.py) is checked by
 * tests/services/test_a_connected_system_step_sends_what_forge_tested.py,
 * which drives `_connector-build.mts` with every built-in action.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";
installHarness({
  stubs: {
    "@/db": "export const db = { insert: () => ({ values: async () => [] }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = () => false; export class Table {}; export const eq = () => ({}); export const and = () => ({}); export const sql = () => ({}); export const ne = () => ({}); export const gt = () => ({}); export const gte = () => ({}); export const lt = () => ({}); export const lte = () => ({}); export const inArray = () => ({}); export const notInArray = () => ({});",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/integrations/resolver": "export const getSecret = async () => undefined; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = () => undefined; export const CONNECTED_SERVICES = {};",
    nodemailer: "export const createTransport = () => ({ sendMail: async () => ({}) }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});

const C: any = await import("../workflows/connector-action.ts");

// ── Filling ───────────────────────────────────────────────────────────────
eqJson(C.fill("{{in.n}}", {}, { n: 5 }), 5, "a sole input keeps its type");
eqJson(C.fill("Hi {{in.name}}", {}, { name: "Ada" }), "Hi Ada", "an input inside words is text");
eqJson(C.fill("{{in.zone|or:UTC}}", {}, {}), "UTC", "|or gives the default when empty");
eqJson(C.fill("Email = '{{in.e|soql}}'", {}, { e: "o'neil@x.com" }), "Email = 'o\\'neil@x.com'", "|soql escapes a quote");
eqJson(C.fill("{{in.q|url}}", {}, { q: "a b&c" }), "a%20b%26c", "|url percent-encodes");
eqJson(C.fill({ a: "{{in.a}}", b: "{{in.b}}", c: { d: "{{in.d}}" }, l: [{ x: "{{in.x}}" }] }, {}, { a: "1" }), { a: "1" },
       "inputs left empty are not sent");
ok(/^[0-9a-f-]{36}$/.test(String(C.fill("{{uuid}}", {}, {}))), "{{uuid}} is a fresh id");
eqJson(C.pick({ records: [{ Id: "003" }] }, "records.0.Id"), "003", "an output is read by its path");

// ── A system signed with a bearer token ───────────────────────────────────
const crm = {
  id: "crm", name: "The CRM", envPrefix: "CONN_CRM_", baseUrl: "https://api.crm.test", auth: { kind: "bearer", token: "access_token" },
  oauth: null, fields: ["access_token"],
  actions: {
    create_contact: { name: "Add a contact", inputs: ["email", "first_name"], outputs: { contact_id: "id" },
      request: { method: "POST", path: "/contacts", query: [], headers: [], body: { properties: { email: "{{in.email}}", firstname: "{{in.first_name}}" } }, body_type: "json", ok: [] } },
  },
  errors: [{ match: "MISSING_SCOPES", said: "The app was not given this permission.", fix: "Add the scopes." },
           { match: "^401\\b", said: "The CRM refused the keys.", fix: "Copy the token again." }],
};
const sent: any[] = [];
let answer: { status: number; body: string } = { status: 201, body: JSON.stringify({ id: "c-9" }) };
const fakeFetch: any = async (url: string, init: any) => { sent.push({ url, ...init }); return new Response(answer.body, { status: answer.status }); };

const notConnected = await C.runConnectorAction(crm, "create_contact", { email: "a@b.c" }, { env: {}, fetchImpl: fakeFetch });
ok(notConnected.skipped === true && /not connected to The CRM yet/.test(notConnected.notice), "an app with no keys is told it is not connected");
ok(/App settings → Connections/.test(notConnected.notice), "and where to connect it");
eqJson(sent.length, 0, "and nothing is sent");

const env = { CONN_CRM_ACCESS_TOKEN: "tok-1" };
const made = await C.runConnectorAction(crm, "create_contact", { email: "a@b.c", first_name: "" }, { env, fetchImpl: fakeFetch });
eqJson(sent[0].url, "https://api.crm.test/contacts", "the action's path on the system's address");
eqJson(sent[0].headers.Authorization, "Bearer tok-1", "signed with this side's key");
eqJson(JSON.parse(sent[0].body), { properties: { email: "a@b.c" } }, "the inputs filled, the empty one left out");
ok(made.ok === true && made.contact_id === "c-9", "the output is given to later steps");

answer = { status: 403, body: JSON.stringify({ category: "MISSING_SCOPES" }) };
const refused = await C.runConnectorAction(crm, "create_contact", { email: "a@b.c" }, { env, fetchImpl: fakeFetch });
ok(refused.ok === false && refused.said === "The app was not given this permission." && refused.fix === "Add the scopes.",
   "a refusal is explained with the connector's own words and fix");
answer = { status: 500, body: "boom" };
const plain = await C.runConnectorAction(crm, "create_contact", { email: "a@b.c" }, { env, fetchImpl: fakeFetch });
ok(/The CRM answered 500: boom/.test(plain.error), "an answer no rule knows is said as it came");
const unknown = await C.runConnectorAction(crm, "delete_everything", {}, { env, fetchImpl: fakeFetch });
ok(unknown.ok === false && /has no action/.test(unknown.error), "an action the system does not have is said");

// ── Basic auth and a form body ────────────────────────────────────────────
const sms = {
  id: "sms", name: "Texts", envPrefix: "CONN_SMS_", baseUrl: "https://api.sms.test/Accounts/{{key.account_sid}}",
  auth: { kind: "basic", user: "account_sid", password: "auth_token" }, oauth: null,
  fields: ["account_sid", "auth_token", "from_number"],
  actions: { send_sms: { name: "Send a text", inputs: ["to", "message"], outputs: { message_id: "sid" },
    request: { method: "POST", path: "/Messages.json", query: [], headers: [], body: { To: "{{in.to}}", From: "{{key.from_number}}", Body: "{{in.message}}" }, body_type: "form", ok: [] } } },
  errors: [],
};
answer = { status: 201, body: JSON.stringify({ sid: "SM1" }) };
const text = await C.runConnectorAction(sms, "send_sms", { to: "+971500000000", message: "Hello" },
  { env: { CONN_SMS_ACCOUNT_SID: "AC1", CONN_SMS_AUTH_TOKEN: "secret", CONN_SMS_FROM_NUMBER: "+15550000000" }, fetchImpl: fakeFetch });
const last = sent[sent.length - 1];
eqJson(last.url, "https://api.sms.test/Accounts/AC1/Messages.json", "a key in the address is filled");
eqJson(last.headers.Authorization, `Basic ${Buffer.from("AC1:secret").toString("base64")}`, "basic auth from two fields");
eqJson(Object.fromEntries(new URLSearchParams(last.body)), { To: "+971500000000", From: "+15550000000", Body: "Hello" }, "a form body");
ok(text.message_id === "SM1", "its output");

// ── A provider sign-in whose token is due is refreshed first ──────────────
const cal = {
  id: "cal", name: "Calendar", envPrefix: "CONN_CAL_", baseUrl: "https://cal.test/v1", auth: { kind: "oauth2" },
  oauth: { tokenUrl: "https://login.test/token", secretInBody: true },
  fields: ["client_id", "client_secret", "access_token", "refresh_token", "expires_at"],
  actions: { create_event: { name: "Add an event", inputs: ["subject"], outputs: { event_id: "id" },
    request: { method: "POST", path: "/events", query: [], headers: [], body: { subject: "{{in.subject}}" }, body_type: "json", ok: [] } } },
  errors: [{ match: "invalid_grant", said: "The sign-in has expired.", fix: "Sign in again." }],
};
const calEnv = { CONN_CAL_CLIENT_ID: "cid", CONN_CAL_CLIENT_SECRET: "cs", CONN_CAL_ACCESS_TOKEN: "old",
                 CONN_CAL_REFRESH_TOKEN: "rt", CONN_CAL_EXPIRES_AT: "1" };
const calls: any[] = [];
const oauthFetch: any = async (url: string, init: any) => {
  calls.push({ url, ...init });
  if (url === "https://login.test/token") return new Response(JSON.stringify({ access_token: "new", expires_in: 3600 }), { status: 200 });
  return new Response(JSON.stringify({ id: "ev-1" }), { status: 201 });
};
const ev = await C.runConnectorAction(cal, "create_event", { subject: "Interview" }, { env: calEnv, fetchImpl: oauthFetch });
eqJson(calls[0].url, "https://login.test/token", "the token is refreshed before the call");
eqJson(Object.fromEntries(new URLSearchParams(calls[0].body)),
       { grant_type: "refresh_token", refresh_token: "rt", client_id: "cid", client_secret: "cs" }, "with the refresh token");
eqJson(calls[1].headers.Authorization, "Bearer new", "the call carries the new token");
ok(ev.event_id === "ev-1", "and its output comes back");
await C.runConnectorAction(cal, "create_event", { subject: "Second" }, { env: calEnv, fetchImpl: oauthFetch });
eqJson(calls.length, 3, "the refreshed token is kept for the next call, not refreshed again");
C._forgetRefreshedTokens();
const expired: any = async (url: string) => url === "https://login.test/token"
  ? new Response(JSON.stringify({ error: "invalid_grant" }), { status: 400 }) : new Response("{}", { status: 200 });
const gone = await C.runConnectorAction(cal, "create_event", { subject: "x" }, { env: calEnv, fetchImpl: expired });
ok(gone.ok === false && gone.said === "The sign-in has expired." && gone.fix === "Sign in again.", "a refused refresh is explained");

// ── The handler the engine calls ──────────────────────────────────────────
const mod: any = await import("../workflows/index.ts");
mod.registerDefaultActions();
const handler = (globalThis as any).__handlers["connector_action"];
ok(typeof handler === "function", "connector_action is registered");
process.env.CONN_CRM_ACCESS_TOKEN = "tok-env";
const realFetch = globalThis.fetch;
(globalThis as any).fetch = fakeFetch;
answer = { status: 201, body: JSON.stringify({ id: "c-10" }) };
const ctx: any = { input: {}, variables: { trigger: { email: "z@y.x" }, name: "Zed" }, log: [] };
const out = await handler({ actionType: "connector_action", connector: "crm", action: "create_contact", connectorSpec: crm,
                            inputs: { email: "{{trigger.email}}", first_name: "{{name}}" } }, ctx);
eqJson(JSON.parse(sent[sent.length - 1].body), { properties: { email: "z@y.x", firstname: "Zed" } }, "inputs are read from the run's data");
eqJson(sent[sent.length - 1].headers.Authorization, "Bearer tok-env", "keys come from the app's environment");
ok(out.ok === true && out.contact_id === "c-10", "the step's output");
ok(!JSON.stringify(ctx.variables).includes("tok-env"), "the key never enters the run's variables");
delete process.env.CONN_CRM_ACCESS_TOKEN;
const skipped = await handler({ actionType: "connector_action", connector: "crm", action: "create_contact", connectorSpec: crm, inputs: {} }, ctx);
ok(skipped.skipped === true && typeof skipped.notice === "string", "not connected: skipped with a notice, not a failure");
answer = { status: 401, body: "nope" };
process.env.CONN_CRM_ACCESS_TOKEN = "bad";
const failed = await handler({ actionType: "connector_action", connector: "crm", action: "create_contact", connectorSpec: crm, inputs: { email: "a@b.c" } }, ctx);
ok(failed.ok === false && failed.error === "The CRM refused the keys. Copy the token again.", "a failure is the step's error, with its fix");
const nospec = await handler({ actionType: "connector_action", connector: "x", action: "y", inputs: {} }, ctx);
ok(typeof nospec.error === "string" && /does not know/.test(nospec.error), "a step with no connector description says so");
(globalThis as any).fetch = realFetch;

done("a connected system step does what its connector says");
