/**
 * Feature skills — the wire shapes of /api/orgs/{id}/feature-skills and /api/projects/{id}/feature-skills.
 *
 * A feature skill builds a whole feature into an app (an approval chain, a booking calendar with slots, a paywall):
 * guidance the builders read, a Blueprint fragment written with placeholders like {{entity}}, the parameters a
 * person answers, optional code, and the statements that prove it once it is added. Each save is a new version; an
 * app keeps the version it took in.
 */

export type ParamKind = "text" | "entity" | "role" | "field" | "number" | "choice";

export interface FeatureParam {
  name: string;
  label: string;
  kind: ParamKind;
  default?: string | number | null;
  required?: boolean;
  help?: string;
  options?: string[];
  /** For a field parameter: the entity parameter it is a field of. */
  of?: string;
}

export interface FeatureProof {
  says: string;
  kind: "page" | "workflow" | "request";
  route?: string;
  workflow?: string;
  path?: string;
  method?: string;
  as?: string;
}

export interface FeatureVersion { version: string; notes: string; author: string; created_at: string }

export interface FeatureSkill {
  slug: string;
  name: string;
  description: string;
  category: string;
  category_name: string;
  version: string;
  versions: FeatureVersion[];
  author: string;
  parameters: FeatureParam[];
  applies_to: string[];
  agents: string[];
  agents_chosen?: boolean;
  holds: Record<string, number>;
  can_edit: boolean;
  apps_using: number;
}

export interface FeatureSkillDetail extends FeatureSkill {
  guidance: string;
  fragment: Record<string, unknown[]>;
  components: Record<string, unknown>[];
  proofs: FeatureProof[];
  notes: string;
}

export interface FeatureLibrary {
  skills: FeatureSkill[];
  categories: { key: string; name: string }[];
  can_manage: boolean;
}

export interface AppParts {
  entities: { id: string; name: string; table: string; fields: string[] }[];
  roles: { id: string; name: string }[];
  pages: { id: string; name: string; route: string }[];
  workflows: { id: string; name: string }[];
}

export interface AppliedFeature {
  skill: string;
  name: string;
  version: string;
  params: Record<string, string | number | boolean>;
  appliedAt: string;
  by: string;
  added: string[];
  reused: string[];
  newer: string;
}

export interface ProjectFeatureSkills { applied: AppliedFeature[]; parts: AppParts }

export interface ChangeItem { id: string; kind: string; name: string; fields_added?: string[]; permissions_added?: string[] }

export interface ApplyResult {
  skill: string;
  name: string;
  version: string;
  dry_run: boolean;
  params: Record<string, string | number | boolean>;
  added: ChangeItem[];
  reused: ChangeItem[];
  proofs: (FeatureProof & { id: string })[];
  summary: string;
  diff: { op: string; path: string }[];
  blueprint_version?: number | null;
  files?: string[];
}

/** What a person types for each parameter, keyed by its name. */
export type ParamValues = Record<string, string>;

/** Each parameter's starting answer: its default, written as text. */
export function defaultsOf(params: FeatureParam[]): ParamValues {
  const out: ParamValues = {};
  for (const p of params) out[p.name] = p.default === null || p.default === undefined ? "" : String(p.default);
  return out;
}

/** The labels of the required parameters still without an answer (the server says the same, in more words). */
export function missingParams(params: FeatureParam[], values: ParamValues): string[] {
  return params.filter((p) => p.required !== false && !(values[p.name] ?? "").trim()).map((p) => p.label || p.name);
}

/** The answers as the server takes them: numbers as numbers, empty answers left out so a default applies. */
export function answersFor(params: FeatureParam[], values: ParamValues): Record<string, string | number> {
  const out: Record<string, string | number> = {};
  for (const p of params) {
    const v = (values[p.name] ?? "").trim();
    if (!v) continue;
    out[p.name] = p.kind === "number" && !Number.isNaN(Number(v)) ? Number(v) : v;
  }
  return out;
}

/** The fields a field parameter can choose from: those of the entity its `of` parameter names in this app. */
export function fieldChoices(param: FeatureParam, values: ParamValues, parts: AppParts | undefined): string[] {
  if (param.kind !== "field" || !param.of || !parts) return [];
  const chosen = (values[param.of] ?? "").trim().toLowerCase();
  const of = param.of;
  const ent = parts.entities.find((e) => e.name.toLowerCase() === chosen || e.table?.toLowerCase() === chosen || e.id === values[of]);
  return ent ? ent.fields : [];
}

/** JSON a person edits by hand, read back: the value, or what is wrong with it in words. */
export function readJson<T = unknown>(text: string, want: "object" | "array"): { value?: T; error?: string } {
  if (!text.trim()) return { value: (want === "object" ? {} : []) as T };
  try {
    const v = JSON.parse(text);
    const ok = want === "array" ? Array.isArray(v) : v !== null && typeof v === "object" && !Array.isArray(v);
    return ok ? { value: v as T } : { error: want === "array" ? "This must be a list: [ … ]." : "This must be an object: { … }." };
  } catch (e) {
    return { error: `This is not valid JSON: ${e instanceof Error ? e.message : String(e)}` };
  }
}

/** "2 entities · 1 page · 1 workflow" from what a fragment holds. */
export function holdsSummary(holds: Record<string, number>): string {
  const words: [string, string, string][] = [
    ["entities", "entity", "entities"], ["pages", "page", "pages"], ["workflows", "workflow", "workflows"],
    ["roles", "role", "roles"], ["permissions", "permission", "permissions"], ["businessRules", "rule", "rules"],
    ["components", "component", "components"],
  ];
  return words.filter(([k]) => holds[k]).map(([k, one, many]) => `${holds[k]} ${holds[k] === 1 ? one : many}`).join(" · ");
}

/** What a preview or an apply did, grouped by kind for a person to read. */
export function groupChanges(items: ChangeItem[]): { kind: string; names: string[] }[] {
  const order = ["entity", "role", "permission", "page", "workflow", "rule", "relationship", "page code", "kit part"];
  const by = new Map<string, string[]>();
  for (const i of items) by.set(i.kind, [...(by.get(i.kind) ?? []), i.name]);
  return [...by.entries()].sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0])).map(([kind, names]) => ({ kind, names }));
}

export const KIND_LABEL: Record<ParamKind, string> = {
  text: "Text", entity: "Record type", role: "Role", field: "Field", number: "Number", choice: "Choice",
};

export const emptyParam = (): FeatureParam => ({ name: "", label: "", kind: "text", default: "", required: true, help: "" });
export const emptyProof = (): FeatureProof => ({ says: "", kind: "page", route: "" });

/** A new feature skill's starting point: one record type and its list page, to show the placeholders at work. */
export const STARTER_FRAGMENT = {
  entities: [{ id: "ENTITY-001", name: "{{entity}}", table: "{{entity.table}}", fields: [{ name: "id", type: "uuid", primaryKey: true }] }],
  pages: [{ id: "PAGE-001", name: "{{entity.plural}}", route: "/{{entity.slug}}", purpose: "Every {{entity.lower}}.", pattern: "entity_list", data: { primaryEntity: "ENTITY-001" } }],
};
