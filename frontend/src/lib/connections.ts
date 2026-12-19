/**
 * Connections — what Settings → Connections and an app's Connections tab share: the shapes the API answers with,
 * and the calls. A connection is one organisation's link to one system, with a Test and a Live set of keys (or one
 * set for both); each app picks a connection for each thing it needs, separately for Test and for Live.
 *
 * Plan: docs/plans/2026-12-19-connections.md. API: backend/routers/connections.py.
 */
import { api } from "@/lib/api";

export type Side = "test" | "live";
export const SIDES: Side[] = ["test", "live"];
export const SIDE_NAME: Record<Side, string> = { test: "Test", live: "Live" };

export interface ConnectorField {
  name: string;
  label: string;
  secret: boolean;
  required: boolean;
  help: string;
  helpUrl: string | null;
  options: string[];
}

export interface Connector {
  id: string;
  name: string;
  group: string;
  does: string;
  serves: string;
  tags: string[];
  fields: ConnectorField[];
}

export interface SideState {
  set: boolean;
  /** Admins only: each field set, a secret as a mask. */
  fields?: Record<string, string>;
  check: { ok?: boolean; said?: string; checkedAt?: string } | null;
}

export interface Connection {
  id: string;
  connector: string;
  connectorName: string;
  group: string;
  serves: string;
  label: string;
  shared: boolean;
  broughtOver: boolean;
  sides: Record<Side, SideState>;
  inUse: number;
  updatedAt: string | null;
}

export interface ConnectionsList {
  connectors: Connector[];
  connections: Connection[];
  canChange: boolean;
}

export interface NeedOption { id: string; label: string; connector: string; connectorName: string }

export interface AppNeed {
  need: string;
  kind: string;
  label: string;
  /** The app's Blueprint still asks for it. */
  declared: boolean;
  /** The app points at connections for it; otherwise it reads the organisation's Integrations keys. */
  chosen: boolean;
  sides: Record<Side, { connectionId: string | null; label: string | null; gone: boolean; keysSet: boolean }>;
  options: NeedOption[];
}

export interface AppConnections { orgId: string; needs: AppNeed[]; canChange: boolean }

export const connectionsKey = (orgId: string) => ["connections", orgId];
export const appConnectionsKey = (projectId: string) => ["appConnections", projectId];

const base = (orgId: string) => `/api/orgs/${orgId}/connections`;

export const connectionsApi = {
  list: (orgId: string) => api.get<ConnectionsList>(base(orgId)),
  create: (orgId: string, body: { connector: string; label?: string; shared?: boolean }) =>
    api.post<Connection>(base(orgId), body),
  change: (orgId: string, id: string, body: { label?: string; shared?: boolean }) =>
    api.patch<Connection>(`${base(orgId)}/${id}`, body),
  /** A field left out or "" keeps what it has; null clears it. */
  saveKeys: (orgId: string, id: string, side: Side, values: Record<string, string | null>) =>
    api.put<Connection>(`${base(orgId)}/${id}/keys/${side}`, { values }),
  forgetKeys: (orgId: string, id: string, side: Side) => api.delete<Connection>(`${base(orgId)}/${id}/keys/${side}`),
  remove: (orgId: string, id: string) => api.delete<void>(`${base(orgId)}/${id}`),
  bringOver: (orgId: string) => api.post<{ made: Connection[]; pointed: number }>(`${base(orgId)}/bring-over`),
  forApp: (projectId: string) => api.get<AppConnections>(`/api/projects/${projectId}/connections`),
  /** Leave a side out to keep it; null means no connection on that side. */
  choose: (projectId: string, need: string, body: Partial<Record<Side, string | null>>) =>
    api.put<{ need: string; test: string | null; live: string | null }>(
      `/api/projects/${projectId}/connections/${encodeURIComponent(need)}`, body),
};

/** Where a connection stands, in a word: both sides ready, only one, or none. */
export function readiness(c: Connection): "ready" | "test_only" | "live_only" | "empty" {
  const t = c.sides.test.set, l = c.sides.live.set;
  if (t && l) return "ready";
  if (t) return "test_only";
  if (l) return "live_only";
  return "empty";
}

/** A connection or a connector matching what was typed: its name, its system, what it is for, its tags. */
export function matches(text: string, ...parts: (string | string[] | undefined)[]): boolean {
  const q = text.trim().toLowerCase();
  if (!q) return true;
  return parts.flat().some((p) => (p ?? "").toLowerCase().includes(q));
}
