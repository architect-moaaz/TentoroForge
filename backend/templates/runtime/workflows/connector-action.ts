/**
 * A workflow step that does something in a system the organisation connected
 * (`actionType: "connector_action"`): book a Teams meeting, add a contact to a
 * CRM, send a text. The step names the connector and the action; the
 * connector's own description — how to sign a request, the request each
 * action sends, what its answer gives later steps, what its errors mean — is
 * written into the step by the projection (`config.connectorSpec`, from
 * `services.connections.connectors.Connector.runtime_spec`). It carries no key.
 *
 * The keys arrive in the app's environment as `CONN_<CONNECTOR>_<FIELD>`, the
 * side's own (Test keys on Test, Live keys on Live), set by Forge from the
 * connection the app chose under App settings → Connections.
 *
 * Templates are filled exactly as Forge fills them when it tests the
 * connection (`backend/services/connections/runner.py`), so what Forge proved
 * is what the app sends:
 *   {{key.x}} a connection field · {{in.x}} an action input · {{uuid}} a fresh id
 *   filters |or:default · |soql · |url
 *   a body value that is exactly one {{in.x}} keeps the input's own type;
 *   a value that ends up empty is dropped from a JSON body.
 */
import crypto from "node:crypto";

export type ConnectorRequest = {
  method?: string;
  path?: string;
  query?: [string, string][];
  headers?: [string, string][];
  body?: unknown;
  body_type?: "json" | "form";
  ok?: number[];
};

export type ConnectorSpec = {
  id: string;
  name: string;
  envPrefix: string;
  baseUrl: string;
  auth: { kind: string; token?: string; user?: string; password?: string; name?: string };
  oauth: { tokenUrl: string; secretInBody: boolean } | null;
  fields: string[];
  actions: Record<string, { name: string; request: ConnectorRequest; outputs: Record<string, string>; inputs: string[] }>;
  errors: { match: string; said: string; fix?: string }[];
};

export type ConnectorResult =
  | ({ ok: true; status: number; answer: unknown } & Record<string, unknown>)
  | { ok: false; status: number; error: string; said: string; fix: string; answer?: unknown }
  | { ok: false; status: 0; skipped: true; connected: false; notice: string };

const TOKEN = /\{\{\s*([a-z_]+)(?:\.([A-Za-z0-9_]+))?((?:\|[a-z]+(?::[^}|]*)?)*)\s*\}\}/g;
const ONLY = /^\{\{\s*in\.([A-Za-z0-9_]+)\s*\}\}$/;
const REFRESH_MARGIN_S = 120;

function valueOf(scope: string, name: string | undefined, keys: Record<string, unknown>, inputs: Record<string, unknown>): unknown {
  if (scope === "uuid") return crypto.randomUUID();
  if (scope === "key") return keys[name ?? ""] ?? "";
  if (scope === "in") return inputs[name ?? ""] ?? "";
  return "";
}

function filtered(value: unknown, filters: string): string {
  let text = value === null || value === undefined ? "" : String(value);
  for (const f of filters.split("|").filter(Boolean)) {
    const at = f.indexOf(":");
    const name = at < 0 ? f : f.slice(0, at);
    const arg = at < 0 ? "" : f.slice(at + 1);
    if (name === "or" && !text) text = arg;
    else if (name === "soql") text = text.replace(/\\/g, "\\\\").replace(/'/g, "\\'");
    else if (name === "url") text = encodeURIComponent(text);
  }
  return text;
}

function isEmpty(v: unknown): boolean {
  return v === null || v === undefined || v === ""
    || (Array.isArray(v) && v.length === 0)
    || (typeof v === "object" && !Array.isArray(v) && v !== null && Object.keys(v as object).length === 0
        && !(v instanceof Date));
}

/** A template with its values put in. Strings are filled; objects and lists throughout. */
export function fill(template: unknown, keys: Record<string, unknown>, inputs: Record<string, unknown> = {}): unknown {
  if (typeof template === "string") {
    const only = template.match(ONLY);
    if (only) {
      const v = inputs[only[1]];
      return v === null || v === undefined ? "" : v;
    }
    return template.replace(TOKEN, (_m, scope, name, filters) => filtered(valueOf(scope, name, keys, inputs), filters || ""));
  }
  if (Array.isArray(template)) return template.map((v) => fill(v, keys, inputs)).filter((v) => !isEmpty(v));
  if (template && typeof template === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(template as Record<string, unknown>)) {
      const filled = fill(v, keys, inputs);
      if (!isEmpty(filled)) out[k] = filled;
    }
    return out;
  }
  return template;
}

/** `records.0.Id` out of an answer. */
export function pick(answer: unknown, path: string): unknown {
  let node: any = answer;
  for (const part of String(path || "").split(".").filter(Boolean)) {
    if (Array.isArray(node)) {
      const i = Number(part);
      if (!Number.isInteger(i)) return undefined;
      node = node[i];
    } else if (node && typeof node === "object") {
      node = node[part];
    } else {
      return undefined;
    }
  }
  return node;
}

/** What an answer means, from the connector's own dictionary; the provider's words when no rule matches. */
export function explain(spec: ConnectorSpec, status: number | null, text: string): { said: string; fix: string } {
  const probe = `${status ?? ""} ${text ?? ""}`.trim();
  for (const rule of spec.errors || []) {
    try {
      if (new RegExp(rule.match, "i").test(probe)) return { said: rule.said, fix: rule.fix || "" };
    } catch { /* a rule that is not a valid expression here is skipped */ }
  }
  const first = String(text || "").split(/\s+/).join(" ").slice(0, 240);
  if (status) return { said: `${spec.name} answered ${status}${first ? `: ${first}` : ""}`, fix: "" };
  return { said: first || `${spec.name} could not be reached.`, fix: "" };
}

/** The connection's keys, from this side's environment: `CONN_<CONNECTOR>_<FIELD>`. */
export function keysFor(spec: ConnectorSpec, env: Record<string, string | undefined> = process.env): Record<string, string> {
  const out: Record<string, string> = {};
  for (const field of spec.fields || []) {
    const v = env[spec.envPrefix + field.toUpperCase()];
    if (v) out[field] = v;
  }
  return out;
}

// A token refreshed while the app runs is kept here: the environment cannot be rewritten.
const refreshed = new Map<string, { access_token: string; expires_at: number }>();

export function _forgetRefreshedTokens(): void { refreshed.clear(); }

function tokenDue(keys: Record<string, string>): boolean {
  if (!keys.refresh_token) return false;
  const at = Number(keys.expires_at || 0);
  return !Number.isFinite(at) || at - REFRESH_MARGIN_S < Date.now() / 1000;
}

async function refreshToken(spec: ConnectorSpec, keys: Record<string, string>, fetchImpl: typeof fetch):
    Promise<{ keys?: Record<string, string>; error?: { said: string; fix: string } }> {
  if (!spec.oauth) return { keys };
  const url = String(fill(spec.oauth.tokenUrl, keys));
  const data = new URLSearchParams({ grant_type: "refresh_token", refresh_token: keys.refresh_token });
  const headers: Record<string, string> = { Accept: "application/json", "Content-Type": "application/x-www-form-urlencoded" };
  if (spec.oauth.secretInBody) {
    data.set("client_id", keys.client_id || "");
    data.set("client_secret", keys.client_secret || "");
  } else {
    headers.Authorization = `Basic ${Buffer.from(`${keys.client_id || ""}:${keys.client_secret || ""}`).toString("base64")}`;
  }
  let res: Response;
  let body: any = null;
  try {
    res = await fetchImpl(url, { method: "POST", headers, body: data.toString() });
    body = await res.json().catch(() => null);
  } catch (err) {
    return { error: explain(spec, null, String((err as Error)?.name || err)) };
  }
  if (!res.ok || !body?.access_token) {
    return { error: explain(spec, res.status, `${body?.error ?? ""} ${body?.error_description ?? ""}`) };
  }
  const expires_at = body.expires_in ? Math.floor(Date.now() / 1000 + Number(body.expires_in)) : Number.MAX_SAFE_INTEGER;
  refreshed.set(spec.id, { access_token: String(body.access_token), expires_at });
  return { keys: { ...keys, access_token: String(body.access_token), expires_at: String(expires_at) } };
}

/** The request as it will be sent. No sending. */
export function build(spec: ConnectorSpec, request: ConnectorRequest, keys: Record<string, string>, inputs: Record<string, unknown> = {}) {
  const base = String(fill(spec.baseUrl, keys)).replace(/\/+$/, "");
  const path = String(fill(request.path || "", keys, inputs));
  let url = /^https?:\/\//.test(path) ? path
    : base + (path === "" || /^[/.?]/.test(path) ? path : `/${path}`);
  const headers: Record<string, string> = { Accept: "application/json" };
  for (const [k, v] of request.headers || []) headers[k] = String(fill(v, keys, inputs));
  const query: [string, string][] = [];
  for (const [k, v] of request.query || []) {
    const filled = fill(v, keys, inputs);
    if (filled !== "" && filled !== null && filled !== undefined) query.push([k, String(filled)]);
  }
  const a = spec.auth || { kind: "none" };
  if (a.kind === "bearer") headers.Authorization = `Bearer ${keys[a.token || ""] ?? ""}`;
  else if (a.kind === "oauth2") headers.Authorization = `Bearer ${keys.access_token ?? ""}`;
  else if (a.kind === "basic") headers.Authorization = `Basic ${Buffer.from(`${keys[a.user || ""] ?? ""}:${keys[a.password || ""] ?? ""}`).toString("base64")}`;
  else if (a.kind === "header") headers[a.name || "X-API-Key"] = keys[a.token || ""] ?? "";
  else if (a.kind === "query") query.push([a.name || "key", keys[a.token || ""] ?? ""]);
  if (query.length) url += (url.includes("?") ? "&" : "?") + new URLSearchParams(query).toString();
  const method = String(request.method || "GET").toUpperCase();
  let body: string | undefined;
  if (request.body !== undefined && request.body !== null && method !== "GET") {
    const filled = fill(request.body, keys, inputs);
    if (request.body_type === "form") {
      headers["Content-Type"] = "application/x-www-form-urlencoded";
      body = new URLSearchParams(Object.entries((filled ?? {}) as Record<string, unknown>)
        .map(([k, v]) => [k, typeof v === "string" ? v : JSON.stringify(v)])).toString();
    } else {
      headers["Content-Type"] = "application/json";
      body = JSON.stringify(filled);
    }
  }
  return { method, url, headers, body };
}

/**
 * Perform one action of a connected system. Never throws: a connection not
 * made yet is a notice (the run goes on), a refusal is an error in plain words
 * with its fix.
 */
export async function runConnectorAction(
  spec: ConnectorSpec | undefined,
  actionId: string,
  inputs: Record<string, unknown>,
  opts: { env?: Record<string, string | undefined>; fetchImpl?: typeof fetch; timeoutMs?: number } = {},
): Promise<ConnectorResult> {
  const fetchImpl = opts.fetchImpl ?? fetch;
  if (!spec || !spec.actions) {
    return { ok: false, status: 0, error: "This step names a connected system the app does not know. Open the step and choose the system again.",
             said: "This step names a connected system the app does not know.", fix: "Open the step and choose the system again." };
  }
  const action = spec.actions[actionId];
  if (!action) {
    const said = `${spec.name} has no action “${actionId}”.`;
    return { ok: false, status: 0, error: `${said} Open the step and choose what it does again.`, said, fix: "Open the step and choose what it does again." };
  }
  let keys = keysFor(spec, opts.env ?? process.env);
  const held = refreshed.get(spec.id);
  if (held && keys.access_token) keys = { ...keys, access_token: held.access_token, expires_at: String(held.expires_at) };
  const signed = spec.auth?.kind === "oauth2" ? keys.access_token : spec.auth?.kind === "basic"
    ? keys[spec.auth.user || ""] && keys[spec.auth.password || ""]
    : spec.auth?.kind && spec.auth.kind !== "none" ? keys[spec.auth.token || ""] : Object.keys(keys).length > 0 || spec.fields.length === 0;
  if (!signed) {
    return { ok: false, status: 0, skipped: true, connected: false,
             notice: `This app is not connected to ${spec.name} yet, so “${action.name}” was not done. `
                   + `Connect it under App settings → Connections.` };
  }
  if (spec.auth?.kind === "oauth2" && tokenDue(keys)) {
    const r = await refreshToken(spec, keys, fetchImpl);
    if (r.error) return { ok: false, status: 0, error: [r.error.said, r.error.fix].filter(Boolean).join(" "), ...r.error };
    keys = r.keys!;
  }
  const req = build(spec, action.request, keys, inputs);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), opts.timeoutMs ?? 30_000);
  let res: Response;
  try {
    res = await fetchImpl(req.url, { method: req.method, headers: req.headers, body: req.body, signal: controller.signal });
  } catch (err) {
    const e = explain(spec, null, `${(err as Error)?.name ?? ""} ${(err as Error)?.message ?? err}`);
    return { ok: false, status: 0, error: [e.said, e.fix].filter(Boolean).join(" "), ...e };
  } finally {
    clearTimeout(timer);
  }
  const text = await res.text().catch(() => "");
  let answer: unknown = text;
  try { answer = text ? JSON.parse(text) : null; } catch { /* not JSON: the text */ }
  const okStatuses = action.request.ok && action.request.ok.length ? action.request.ok : null;
  const ok = okStatuses ? okStatuses.includes(res.status) : res.status >= 200 && res.status < 300;
  if (!ok) {
    const e = explain(spec, res.status, text.slice(0, 2000));
    return { ok: false, status: res.status, error: [e.said, e.fix].filter(Boolean).join(" "), ...e, answer };
  }
  const outputs: Record<string, unknown> = {};
  for (const [name, path] of Object.entries(action.outputs || {})) outputs[name] = pick(answer, path) ?? null;
  return { ok: true, status: res.status, answer, ...outputs };
}
