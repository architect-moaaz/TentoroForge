/**
 * The `send_email` step through Microsoft 365's own API (Microsoft Graph),
 * run from the SHIPPED workflows/index.ts.
 *
 * An organisation's Microsoft 365 mailbox refused SMTP sign-in outright
 * (federated sign-in with an emailed code: `535 5.7.139`), so no password in
 * SMTP_PASSWORD could ever send its mail. Graph's application permission
 * Mail.Send sends as the mailbox without signing in to it. These check that
 * the step talks to Graph the way Graph reads it, keeps its token, carries
 * files and pictures, says plainly when Microsoft refuses, and never trades
 * the owner's chosen service for another one's stray key.
 */
import { installHarness, ok, eqJson, done } from "./_harness.mts";

const noop = "export default {}; export const __noop = true;";

(globalThis as any).__secrets = {} as Record<string, string>;
(globalThis as any).__connected = {} as Record<string, unknown>;
(globalThis as any).__persisted = [] as unknown[];
(globalThis as any).__mailed = [] as any[];

const BIG = Buffer.alloc(4 * 1024 * 1024 + 123, 7);

installHarness({
  stubs: {
    "@/db": "export const db = { insert: (t) => ({ values: async (v) => { globalThis.__persisted.push(v); return [v]; } }), execute: async () => ({ rows: [] }) };",
    "./embedding-columns": "export const EMBEDDING_DIMENSIONS = 512;\nexport const embeddingColumnsFor = () => [];\n",
    "@/db/schema": "export const forgeNotifications = { __name: 'forge_notifications' };",
    "drizzle-orm": "export const getTableName = (t) => t.__name || 'x'; export const is = (v) => !!(v && v.__name); export class Table {}; export const eq = () => ({}); export const and = () => ({}); export const sql = (...a) => ({ __sql: a }); export const ne = (c, v) => ({ op: 'ne', col: c && c.__col, v }); export const gt = (c, v) => ({ op: 'gt', col: c && c.__col, v }); export const gte = (c, v) => ({ op: 'gte', col: c && c.__col, v }); export const lt = (c, v) => ({ op: 'lt', col: c && c.__col, v }); export const lte = (c, v) => ({ op: 'lte', col: c && c.__col, v }); export const inArray = (c, v) => ({ op: 'inArray', col: c && c.__col, v }); export const notInArray = (c, v) => ({ op: 'notInArray', col: c && c.__col, v });",
    "@/lib/error_reporter": "export const reportFromError = () => {};",
    "../fk-roles": "export const FK_ROLES = {}; export const fkRole = () => null; export const isDomainFk = () => false;",
    "@/lib/rules": "export const evaluateRuleSetForTable = async () => ({ errors: [], patches: {} });",
    "@/lib/storage": [
      "const files = {",
      "  'f-receipt': { buffer: Buffer.from('%PDF-receipt'), contentType: 'application/pdf', filename: 'Receipt.pdf' },",
      "  'f-page': { buffer: Buffer.from('<html><body>Your stay</body></html>'), contentType: 'text/html', filename: 'Stay.html' },",
      "  'f-logo': { buffer: Buffer.from('PNG-logo'), contentType: 'image/png', filename: 'logo.png' },",
      "  'f-raw': { buffer: Buffer.from('raw'), contentType: '', filename: 'notes.bin' },",
      "  'f-big': { buffer: globalThis.__big, contentType: 'application/pdf', filename: 'Scan.pdf' },",
      "};",
      "export const loadFile = async (id) => files[id] ?? null; export const saveFile = async () => ({ id: 'x' });",
    ].join("\n"),
    "@/lib/integrations/resolver": "export const getSecret = async (_p, k) => globalThis.__secrets[k]; export const clearSecretCache = () => {};",
    "@/lib/integrations/connected": "export const connectedService = (a) => globalThis.__connected[a]; export const CONNECTED_SERVICES = globalThis.__connected;",
    nodemailer: "export const createTransport = () => ({ sendMail: async (m) => { globalThis.__mailed.push(m); return { messageId: 'mid-1' }; } }); export default { createTransport };",
    "./engine": "globalThis.__handlers = {}; export const getActionHandler = (n) => globalThis.__handlers[n]; export const registerActionHandler = (n, h) => { globalThis.__handlers[n] = h; }; export const registerStepHandler = () => {}; export const executeWorkflow = async () => ({}); export const WorkflowEngine = class {}; export const getEngine = () => ({}); export const registerTriggerHandler = () => {}; export const runWorkflow = async () => ({});",
    "@/lib/app-hooks/email": "export async function layoutEmail() { return null; }",
    "./ai": "export const registerAIActions = () => {};",
    "./ocr": "export const registerOcrActions = () => {};",
    "../events/emit-node": "export const makeEmitEventHandler = () => async () => ({});",
    "../feel-lite": "export const evaluateExpression = () => null;",
    "./types": noop,
    fs: "export const promises = {}; export default { promises };",
    path: "export default { join: (...a) => a.join('/'), resolve: (...a) => a.join('/') }; export const join = (...a) => a.join('/');",
  },
});
(globalThis as any).__big = BIG;

const mod: any = await import("../workflows/index.ts");
const graphMod: any = await import("../workflows/msgraph-mail.ts");
mod.registerDefaultActions();
const send = (globalThis as any).__handlers.send_email;
const ctx: any = { input: {}, variables: {}, log: [] };

// ── a stand-in for Microsoft: every call is kept, and each answer can be set ──
type Call = { url: string; method: string; headers: Record<string, string>; body: any };
let calls: Call[] = [];
let answers: Record<string, (c: Call) => any> = {};
const reply = (status: number, body: unknown = null, headers: Record<string, string> = {}) => ({
  ok: status >= 200 && status < 300, status,
  json: async () => body, headers: { get: (k: string) => headers[k.toLowerCase()] ?? null },
});
const defaults: Record<string, (c: Call) => any> = {
  token: () => reply(200, { access_token: "tok-1", expires_in: 3599, token_type: "Bearer" }),
  sendMail: () => reply(202, null, { "request-id": "req-42" }),
  draft: () => reply(201, { id: "AAMk-draft", internetMessageId: "<draft@ward.test>" }),
  attach: () => reply(201, { id: "att-1" }),
  session: () => reply(201, { uploadUrl: "https://outlook.office.com/api/upload/sess-1?token=x" }),
  put: (c) => reply(String(c.headers["Content-Range"]).endsWith(`${BIG.length - 1}/${BIG.length}`) ? 201 : 200, {}),
  send: () => reply(202),
  del: () => reply(204),
};
function kindOf(url: string, method: string): string {
  if (url.startsWith("https://login.microsoftonline.com/")) return "token";
  if (url.endsWith("/sendMail")) return "sendMail";
  if (url.endsWith("/attachments/createUploadSession")) return "session";
  if (url.endsWith("/attachments")) return "attach";
  if (url.startsWith("https://outlook.office.com/api/upload/")) return "put";
  if (url.endsWith("/send")) return "send";
  if (method === "DELETE") return "del";
  if (url.endsWith("/messages")) return "draft";
  return "other";
}
(globalThis as any).fetch = async (url: string, init: any = {}) => {
  const method = String(init.method ?? "GET");
  const headers = { ...(init.headers ?? {}) };
  let body: any = init.body;
  if (typeof body === "string" && String(headers["Content-Type"]).includes("json")) body = JSON.parse(body);
  const c: Call = { url, method, headers, body };
  calls.push(c);
  const k = kindOf(url, method);
  return (answers[k] ?? defaults[k] ?? (() => reply(404)))(c);
};
const of = (k: string) => calls.filter((c) => kindOf(c.url, c.method) === k);

const GRAPH_KEYS = { MSGRAPH_TENANT_ID: "tenant-1", MSGRAPH_CLIENT_ID: "client-1", MSGRAPH_CLIENT_SECRET: "s3cret" };
const m365 = { send_email: {
  name: "Microsoft 365 (Outlook API)", provider: "msgraph",
  keys: ["MSGRAPH_TENANT_ID", "MSGRAPH_CLIENT_ID", "MSGRAPH_CLIENT_SECRET", "FORGE_EMAIL_FROM"],
  liveKey: "MSGRAPH_CLIENT_SECRET", fromKey: "FORGE_EMAIL_FROM",
} };
const smtp = { send_email: { name: "Microsoft 365 / Outlook", provider: "smtp",
  keys: ["SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "FORGE_EMAIL_FROM"], liveKey: "SMTP_HOST", fromKey: "FORGE_EMAIL_FROM" } };

function reset(secrets: Record<string, string>, connected: Record<string, unknown>, keepToken = false) {
  (globalThis as any).__secrets = secrets;
  (globalThis as any).__connected = connected;
  (globalThis as any).__persisted = [];
  (globalThis as any).__mailed = [];
  calls = []; answers = {};
  if (!keepToken) graphMod.forgetGraphToken();
}
const mail = { to: "guest@mail.test, desk@ward.test", subject: "Your booking", body: "Confirmed." };

// ── 1. sent through Graph, the way Graph reads it ───────────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "Ward Desk <desk@ward.test>" }, m365);
let out: any = await send(mail, ctx);
eqJson(out.sent, true, "a connected Microsoft 365 sends");
eqJson(out.channel, "msgraph", "through Microsoft Graph");
eqJson(out.messageId, "req-42", "the request's id stands for the message id Graph does not issue");
eqJson(out.notice, undefined, "nothing to say");
const tok = of("token")[0];
eqJson(tok?.url, "https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token", "the token comes from the tenant's own endpoint");
const form = new URLSearchParams(String(tok?.body));
eqJson([form.get("grant_type"), form.get("client_id"), form.get("client_secret"), form.get("scope")],
       ["client_credentials", "client-1", "s3cret", "https://graph.microsoft.com/.default"],
       "as the application itself, for Graph");
const sm = of("sendMail")[0];
eqJson(sm?.url, "https://graph.microsoft.com/v1.0/users/desk@ward.test/sendMail", "sent as the bare mailbox address");
eqJson(sm?.headers.Authorization, "Bearer tok-1", "with the token");
eqJson(sm?.body?.saveToSentItems, true, "kept in the mailbox's Sent Items");
eqJson(sm?.body?.message?.subject, "Your booking", "the subject");
eqJson(sm?.body?.message?.body, { contentType: "HTML", content: "<p>Confirmed.</p>" }, "the body as HTML");
eqJson(sm?.body?.message?.toRecipients, [{ emailAddress: { address: "guest@mail.test" } }, { emailAddress: { address: "desk@ward.test" } }],
       "one recipient per address");
eqJson(sm?.body?.message?.from, { emailAddress: { address: "desk@ward.test", name: "Ward Desk" } }, "the name people see goes with it");
eqJson("attachments" in (sm?.body?.message ?? {}), false, "no attachments key on a plain message");
eqJson((globalThis as any).__persisted.length, 0, "no fallback notification");
ok(!JSON.stringify(out).includes("s3cret"), "the secret is nowhere in what the step answers");

// ── 2. the token is kept for the next message ───────────────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365, true);
out = await send(mail, ctx);
eqJson(out.sent, true, "the second message goes");
eqJson(of("token").length, 0, "without asking Microsoft for a new token");
eqJson("from" in (of("sendMail")[0]?.body?.message ?? {}), false, "a bare address carries no display name");

// ── 3. files go as fileAttachment, each with its own type ───────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send({ ...mail, attachments: "f-receipt, f-page, f-raw" }, ctx);
const atts = of("sendMail")[0]?.body?.message?.attachments;
eqJson(atts?.map((a: any) => [a["@odata.type"], a.name, a.contentType]), [
  ["#microsoft.graph.fileAttachment", "Receipt.pdf", "application/pdf"],
  ["#microsoft.graph.fileAttachment", "Stay.html", "text/html"],
  ["#microsoft.graph.fileAttachment", "notes.bin", "application/octet-stream"],
], "each file under its own name and type; a type nobody recorded is plain bytes");
eqJson(atts?.[1]?.contentBytes, Buffer.from("<html><body>Your stay</body></html>").toString("base64"), "with its bytes in base64");
eqJson(atts?.some((a: any) => "isInline" in a), false, "files the body does not show are ordinary attachments");
eqJson(out.attached, 3, "and the step says how many went");

// ── 4. a picture the body shows in place ────────────────────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send({ ...mail, body: '<img src="cid:logo" alt="Ward"> Confirmed.',
                   attachments: [{ fileId: "f-logo", cid: "logo" }, "f-receipt"] }, ctx);
const msg = of("sendMail")[0]?.body?.message;
eqJson(msg?.body, { contentType: "HTML", content: '<p><img src="cid:logo" alt="Ward"> Confirmed.</p>' }, "the HTML is sent unchanged");
eqJson([msg?.attachments?.[0]?.isInline, msg?.attachments?.[0]?.contentId, msg?.attachments?.[0]?.contentType], [true, "logo", "image/png"],
       "the picture is inline, under the cid the body names");
eqJson("isInline" in (msg?.attachments?.[1] ?? {}), false, "the receipt beside it stays an attachment");

// ── 4b. the same picture through SMTP keeps its cid (nodemailer reads it) ──
reset({ SMTP_HOST: "smtp.test", FORGE_EMAIL_FROM: "desk@ward.test" }, smtp);
await send({ ...mail, attachments: [{ fileId: "f-logo", cid: "logo" }] }, ctx);
eqJson((globalThis as any).__mailed[0]?.attachments?.[0]?.cid, "logo", "SMTP is given the cid too");

// ── 5. Microsoft refuses: the step says so, with Microsoft's own words ─────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
answers.sendMail = () => reply(403, { error: { code: "ErrorAccessDenied", message: "Access is denied. Check credentials and try again." } });
out = await send(mail, ctx);
eqJson(out.sent, false, "a refused message is not claimed as sent");
ok(String(out.notice).includes("Microsoft 365 (Outlook API) refused the message (HTTP 403 ErrorAccessDenied: Access is denied"),
   "the notice names the service, the status and Microsoft's reason");
ok(String(out.notice).includes("nothing was sent"), "and says nothing was sent");
eqJson((globalThis as any).__persisted.length, 1, "the message is kept as a notification");
eqJson((globalThis as any).__mailed.length, 0, "and it did not go out some other way");

// ── 6. a 401 drops the kept token ───────────────────────────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
answers.sendMail = () => reply(401, { error: { code: "InvalidAuthenticationToken", message: "Access token has expired or is not yet valid." } });
out = await send(mail, ctx);
ok(String(out.notice).includes("HTTP 401 InvalidAuthenticationToken"), "a token Microsoft no longer accepts is said");
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365, true);
out = await send(mail, ctx);
eqJson([out.sent, of("token").length], [true, 1], "and the next message signs in afresh");

// ── 7. the application's sign-in is refused ─────────────────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
answers.token = () => reply(401, { error: "invalid_client",
  error_description: "AADSTS7000215: Invalid client secret provided.\r\nTrace ID: abc\r\nCorrelation ID: def\r\nTimestamp: 2026-12-18" });
out = await send(mail, ctx);
eqJson(out.sent, false, "no token, no send");
ok(String(out.notice).includes("invalid_client: AADSTS7000215: Invalid client secret provided."), "Microsoft's reason is given");
ok(!String(out.notice).includes("Trace ID"), "without the trace lines");
eqJson(of("sendMail").length, 0, "nothing was attempted without a token");

// ── 8. the sender is a mailbox: no address, no send ────────────────────────
reset({ ...GRAPH_KEYS }, m365);
out = await send(mail, ctx);
eqJson(out.sent, false, "Graph does not guess a mailbox");
ok(String(out.notice).includes("FORGE_EMAIL_FROM"), "the notice names the setting to fill");

// ── 9. declared, credential not set: the missing names are said ────────────
reset({ MSGRAPH_TENANT_ID: "tenant-1", FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send(mail, ctx);
eqJson(out.sent, false, "a half-made registration does not send");
ok(String(out.notice).includes("MSGRAPH_CLIENT_ID, MSGRAPH_CLIENT_SECRET") && !String(out.notice).includes("MSGRAPH_TENANT_ID"),
   "it names exactly the keys still missing");
eqJson(calls.length, 0, "and Microsoft was never called");

// ── 10. a declared provider is never rescued, or overridden, by another's key ─
reset({ ...GRAPH_KEYS, SMTP_HOST: "smtp.test", FORGE_EMAIL_FROM: "desk@ward.test" }, smtp);
out = await send(mail, ctx);
eqJson([out.sent, out.channel, calls.length], [true, "smtp", 0], "declared SMTP sends through SMTP, stray Graph keys or not");
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, smtp);
out = await send(mail, ctx);
eqJson([out.sent, calls.length], [false, 0], "declared SMTP with no host does not slip out through Graph");
reset({ ...GRAPH_KEYS, SMTP_HOST: "smtp.test", RESEND_API_KEY: "re_x", FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send(mail, ctx);
eqJson([out.channel, (globalThis as any).__mailed.length], ["msgraph", 0], "declared Graph sends through Graph, stray SMTP host or not");
reset({ SMTP_HOST: "smtp.test", RESEND_API_KEY: "re_x", FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send(mail, ctx);
eqJson([out.sent, (globalThis as any).__mailed.length, calls.length], [false, 0, 0], "declared Graph with no keys sends through nothing else");
ok(String(out.notice).includes("MSGRAPH_TENANT_ID, MSGRAPH_CLIENT_ID, MSGRAPH_CLIENT_SECRET"), "and says which keys it needs");

// ── 11. nothing declared: SMTP first, then Graph, then Resend ──────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, {});
out = await send(mail, ctx);
eqJson(out.channel, "msgraph", "Graph's three keys alone send through Graph");
reset({ ...GRAPH_KEYS, SMTP_HOST: "smtp.test", FORGE_EMAIL_FROM: "desk@ward.test" }, {});
out = await send(mail, ctx);
eqJson([out.channel, calls.length], ["smtp", 0], "an SMTP host still comes first");
reset({ ...GRAPH_KEYS, RESEND_API_KEY: "re_x", FORGE_EMAIL_FROM: "desk@ward.test" }, {});
out = await send(mail, ctx);
eqJson([out.channel, calls.some((c) => c.url.includes("resend"))], ["msgraph", false], "Graph comes before Resend");
reset({ MSGRAPH_TENANT_ID: "tenant-1", RESEND_API_KEY: "re_x", FORGE_EMAIL_FROM: "desk@ward.test" }, {});
answers.other = () => reply(200, { id: "re-1" });
out = await send(mail, ctx);
eqJson(out.channel, "email", "one Graph key on its own is not a connection: Resend sends as before");

// ── 12. files too large for one request go the long way ────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send({ ...mail, attachments: "f-receipt, f-big" }, ctx);
eqJson(out.sent, true, "a 4 MB scan still goes");
eqJson(of("sendMail").length, 0, "not in one request, which Microsoft would refuse");
eqJson(of("draft")[0]?.url, "https://graph.microsoft.com/v1.0/users/desk@ward.test/messages", "a draft is made in the mailbox");
eqJson(of("draft")[0]?.body?.body, { contentType: "HTML", content: "<p>Confirmed.</p>" }, "with the body");
eqJson(of("attach").map((c) => [c.body?.name, c.body?.contentType]), [["Receipt.pdf", "application/pdf"]], "a small file is added directly");
const sess = of("session")[0]?.body?.AttachmentItem;
eqJson([sess?.attachmentType, sess?.name, sess?.size, sess?.contentType], ["file", "Scan.pdf", BIG.length, "application/pdf"],
       "a large one opens an upload session saying its size and type");
const puts = of("put");
eqJson(puts.map((c) => c.headers["Content-Range"]), [
  `bytes 0-3276799/${BIG.length}`, `bytes 3276800-${BIG.length - 1}/${BIG.length}`,
], "and goes up in pieces Graph accepts, end to end");
eqJson(puts.some((c) => "Authorization" in c.headers), false, "the pieces carry no bearer token");
eqJson(of("send")[0]?.url, "https://graph.microsoft.com/v1.0/users/desk@ward.test/messages/AAMk-draft/send", "then the draft is sent");
eqJson(out.messageId, "<draft@ward.test>", "and the message's own id is returned");
eqJson(of("del").length, 0, "nothing to clear up");

// ── 13. a long send that fails leaves no draft behind ──────────────────────
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
answers.put = () => reply(413, { error: { code: "RequestEntityTooLarge", message: "Too large." } });
out = await send({ ...mail, attachments: "f-big" }, ctx);
eqJson(out.sent, false, "a refused upload is not a send");
ok(String(out.notice).includes("HTTP 413 RequestEntityTooLarge"), "Microsoft's reason is said");
eqJson(of("del")[0]?.url, "https://graph.microsoft.com/v1.0/users/desk@ward.test/messages/AAMk-draft", "the half-made draft is removed");
eqJson(of("send").length, 0, "and never sent");

// ── 14. the test version's holding is untouched ─────────────────────────────
process.env.FORGE_ENVIRONMENT = "test";
process.env.FORGE_TEST_RECIPIENTS = "desk@ward.test";
reset({ ...GRAPH_KEYS, FORGE_EMAIL_FROM: "desk@ward.test" }, m365);
out = await send({ ...mail, to: "stranger@mail.test" }, ctx);
eqJson([out.sent, calls.length], [false, 0], "the test version holds a message to an outsider back, through Graph too");
delete process.env.FORGE_ENVIRONMENT;
delete process.env.FORGE_TEST_RECIPIENTS;

done("send_email through Microsoft 365");
