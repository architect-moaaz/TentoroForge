/**
 * Add any other system: a link to a system's API documentation becomes a connector the analyst reviews, ticks the
 * actions of, and saves for the organisation. Then it is connected like any built-in system.
 *
 * Plan: docs/plans/2026-12-19-connections.md (phase 3). API: backend/routers/custom_connectors.py.
 */
import { api } from "@/lib/api";

export interface DraftInput {
  name: string;
  label: string;
  type: string;
  required: boolean;
  help?: string;
  options?: string[];
}

export interface DraftAction {
  id: string;
  name: string;
  does: string;
  writes: boolean;
  method: string;
  path: string;
  inputs: DraftInput[];
  outputs: [string, string][];
  suggested?: boolean;
  scopes?: string[];
}

export interface DraftField {
  name: string;
  label: string;
  secret: boolean;
  required: boolean;
  obtained?: boolean;
  help?: string;
}

/** The connector as proposed, in the one connector format (sent back, edited, on save). */
export interface DraftData {
  id: string;
  name: string;
  does: string;
  base_url: string;
  fields: DraftField[];
  actions: DraftAction[];
  test: { method: string; path: string } | null;
  docs_url?: string;
  [more: string]: unknown;
}

export interface Draft {
  id: string;
  connectorId: string;
  from: "openapi" | "page";
  data: DraftData;
  problems: string[];
  signIn: { kind: string; words: string; scopes: string[] };
  test: { method: string; path: string } | null;
}

export interface CustomConnectorRow {
  id: string;
  connectorId: string;
  name: string;
  does: string;
  status: "draft" | "ready";
  shared: boolean;
  own: boolean;
  docsUrl: string | null;
  actions: number;
}

const base = (orgId: string) => `/api/orgs/${orgId}/connectors`;

export const customConnectorsApi = {
  propose: (orgId: string, docsUrl: string, wanted: string) => api.post<Draft>(`${base(orgId)}/propose`, { docsUrl, wanted }),
  save: (orgId: string, body: { draftId: string; data: DraftData; actions: string[] }) =>
    api.post<{ id: string; connectorId: string }>(base(orgId), body),
  list: (orgId: string) => api.get<{ connectors: CustomConnectorRow[] }>(`${base(orgId)}/custom`),
  remove: (orgId: string, id: string) => api.delete<void>(`${base(orgId)}/${id}`),
  share: (orgId: string, id: string, shared: boolean) => api.post<{ id: string; shared: boolean }>(`${base(orgId)}/${id}/share`, { shared }),
};
