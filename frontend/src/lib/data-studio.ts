// Data Studio — what the backend answers (backend/routers/data_studio.py).
import { api } from "@/lib/api";

export type FieldKind = "money" | "number" | "date" | "time" | "flag" | "choice" | "id" | "link" | "text" | "file";

export interface StudioField {
  name: string;
  label: string;
  kind: FieldKind;
  sensitive: boolean;
  choices: string[];
  links_to: string;
}

export interface StudioRecord {
  key: string;
  name: string;
  description: string;
  table: string;
  rows: number | null;
  error: string | null;
  cut: boolean;
  fields: StudioField[];
  links: string[];
}

export interface StudioApp {
  short_id: string;
  name: string;
  records: StudioRecord[];
  source: "production" | "preview" | "none";
  synced_at: number | null;
  error: string | null;
}

export interface Overview {
  apps: StudioApp[];
  links: { source: string; field: string; target: string }[];
  state: "empty" | "copying" | "ready" | "error";
  updated_at: number | null;
}

export interface Condition {
  field: string;
  op: string;
  value?: unknown;
}

export interface Column {
  key: string;
  label: string;
  kind: FieldKind;
  role?: "dimension" | "measure";
  bucket?: string | null;
  sensitive?: boolean;
  why?: string;
}

export interface Freshness {
  source: "production" | "preview" | "none";
  synced_at: number | null;
  error?: string | null;
}

export interface Answer extends Freshness {
  kind: "answer";
  question: string;
  query: Record<string, unknown>;
  columns: Column[];
  rows: unknown[][];
  chart: "number" | "bar" | "line" | "table";
  how: string;
}

export interface Clarify {
  kind: "clarify";
  question: string;
  clarify: { question: string; choices: string[] };
}

export interface Cannot {
  kind: "cannot";
  question: string;
  cannot: string;
}

export interface ExploreRows extends Freshness {
  record: string;
  name: string;
  app: string;
  columns: Column[];
  rows: unknown[][];
  total: number;
  offset: number;
}

const base = (orgId: string) => `/api/orgs/${orgId}/studio`;

export const studio = {
  overview: (orgId: string) => api.get<Overview>(base(orgId)),
  refresh: (orgId: string) => api.post<{ state: string }>(`${base(orgId)}/refresh`),
  explore: (orgId: string, body: { record: string; where?: Condition[]; sort?: { by: string; order: "asc" | "desc" } | null; offset?: number }) =>
    api.post<ExploreRows>(`${base(orgId)}/explore`, body),
  ask: (orgId: string, question: string, history: { question: string; answer: string }[] = []) =>
    api.post<Answer | Clarify | Cannot>(`${base(orgId)}/ask`, { question, history }),
};

/** A value as a person reads it, for the kind of field it came from. */
export function show(value: unknown, kind: FieldKind | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    if (kind === "money") return value.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return Number.isInteger(value) ? value.toLocaleString() : value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  if (typeof value === "boolean") return value ? "Yes" : "No";
  // A choice stored as a code reads as words: IN_PROGRESS → In progress.
  if (kind === "choice" && typeof value === "string" && /^[A-Z0-9]+(_[A-Z0-9]+)*$/.test(value) && /[A-Z]{2}/.test(value)) {
    const w = value.replace(/_/g, " ").toLowerCase();
    return w.charAt(0).toUpperCase() + w.slice(1);
  }
  if (kind === "time" && typeof value === "string") {
    const d = new Date(value);
    return Number.isNaN(d.getTime()) ? value : d.toLocaleString();
  }
  return String(value);
}

/** "Updated 4 min ago · Production" — every number says how fresh it is. */
export function freshness(f: Pick<Freshness, "source" | "synced_at">): string {
  const where = f.source === "production" ? "Production data" : f.source === "preview" ? "Preview data (not published)" : "Not copied yet";
  if (!f.synced_at) return where;
  const mins = Math.max(0, Math.round((Date.now() / 1000 - f.synced_at) / 60));
  const ago = mins < 1 ? "just now" : mins < 60 ? `${mins} min ago` : mins < 1440 ? `${Math.round(mins / 60)} h ago` : `${Math.round(mins / 1440)} days ago`;
  return `${where} · updated ${ago}`;
}

/** A few questions worth asking, from what the organisation's apps actually keep. */
export function suggestions(o: Overview | undefined): string[] {
  const out: string[] = [];
  for (const app of o?.apps ?? []) {
    for (const r of app.records) {
      if (!r.rows) continue;
      const choice = r.fields.find((f) => f.kind === "choice" && !f.sensitive);
      const money = r.fields.find((f) => f.kind === "money" && !f.sensitive);
      const link = r.fields.find((f) => f.kind === "link" && !f.sensitive);
      const date = r.fields.find((f) => (f.kind === "date" || f.kind === "time") && !f.sensitive);
      const name = r.name.toLowerCase();
      if (choice) out.push(`How many ${name} records are there by ${choice.label.toLowerCase()}?`);
      if (money && link) out.push(`Total ${money.label.toLowerCase()} by ${link.label.toLowerCase()}`);
      else if (date) out.push(`${r.name} records each month`);
      if (out.length >= 4) return out.slice(0, 4);
    }
  }
  return out.slice(0, 4);
}
