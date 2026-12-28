// Data Studio — what the backend answers (backend/routers/data_studio.py).
import { api } from "@/lib/api";

export type FieldKind = "money" | "number" | "date" | "time" | "flag" | "choice" | "id" | "link" | "text" | "file" | "percent" | "place"
  /** a histogram's band ("1,000 to 1,500"): its edges are on the column, in the kind of the field it spreads (`of`) */
  | "range";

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
  /** Fields one link away (`customerId.tier`), offered under "Through …" (plan 2026-12-23 part A). */
  through?: (Omit<StudioField, "sensitive"> & { via: string })[];
  /** A combined record: several kinds of record from different apps read as one. */
  combined?: { parts: string[] };
}

export interface StudioApp {
  short_id: string;
  name: string;
  kind?: "app" | "source";
  records: StudioRecord[];
  source: "production" | "preview" | "none";
  synced_at: number | null;
  error: string | null;
  /** Owners and admins only: whether this app can act for each person (its key and its door file). */
  door?: Door;
}

export interface Door { key: boolean; file: boolean; ready: boolean; say: string }

export interface Overview {
  apps: StudioApp[];
  links: { source: string; field: string; target: string }[];
  state: "empty" | "copying" | "ready" | "error";
  updated_at: number | null;
  me?: Me;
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
  role?: "dimension" | "measure" | "column" | "compare";
  bucket?: string | null;
  sensitive?: boolean;
  why?: string;
  /** How a measure was added up (backend compile_sql). */
  aggregation?: string;
  /** A histogram's bands: each one's edges, in the kind of the field spread (`of`). */
  edges?: [number, number][];
  of?: FieldKind;
  /** A box plot's part: the smallest, the lower quarter, the middle, the upper quarter, the largest, how many. */
  spread?: "min" | "q1" | "median" | "q3" | "max" | "n";
}

export interface Freshness {
  source: "production" | "preview" | "none";
  synced_at: number | null;
  error?: string | null;
}

/** Every way an answer can be drawn (backend query.SHOWS). The engine says which fit each answer (`fits`). */
export type ChartKind = "number" | "kpi" | "bar" | "line" | "area" | "donut" | "table" | "stacked" | "combo" | "scatter"
  | "funnel" | "treemap" | "waterfall" | "heatmap" | "map" | "matrix" | "custom"
  | "gauge" | "ring" | "bullet" | "cards" | "histogram" | "boxplot" | "sankey" | "sunburst" | "tree" | "breakdown"
  | "graph" | "calendar" | "gantt" | "regions" | "wordcloud";
export const CHART_WORDS: Record<ChartKind, string> = {
  number: "Number", kpi: "Against target", bar: "Bars", line: "Line", area: "Area", donut: "Ring", table: "Table",
  stacked: "Stacked bars", combo: "Bars and line", scatter: "Dots", funnel: "Funnel", treemap: "Blocks",
  waterfall: "Waterfall", heatmap: "Heat map", map: "Map", matrix: "Matrix", custom: "Custom chart",
  gauge: "Dial", ring: "Progress ring", bullet: "Bullet", cards: "Number cards", histogram: "Histogram",
  boxplot: "Box plot", sankey: "Flows", sunburst: "Sunburst", tree: "Tree", breakdown: "Breakdown",
  graph: "Network", calendar: "Calendar", gantt: "Timeline", regions: "Filled map", wordcloud: "Word cloud",
};

/** A matrix (backend query.matrix_of): nested row groupings, a column per value across, subtotals and a grand total. */
export interface MatrixLine { at: unknown[]; level: number; total: boolean; cells: (unknown[] | null)[]; all: unknown[] | null }
export interface MatrixData {
  rows: Column[]; across: Column | null; values: Column[]; heads: unknown[];
  lines: MatrixLine[]; grand: { cells: (unknown[] | null)[]; all: unknown[] | null }; cut: boolean; heads_cut: boolean;
}

/** A value above or below a figure shown good, as a warning, or bad (backend query._check_rules). */
export interface ColourRule { measure: string; op: "gt" | "gte" | "lt" | "lte"; value: number; tone: "good" | "warn" | "bad" }

/** The first rule a value meets: its tone (backend query.tone_of). */
export function toneOf(rules: ColourRule[] | undefined, measure: string, v: unknown): ColourRule["tone"] | null {
  if (typeof v !== "number") return null;
  for (const r of rules ?? []) {
    if (r.measure !== measure) continue;
    if ((r.op === "gt" && v > r.value) || (r.op === "gte" && v >= r.value) || (r.op === "lt" && v < r.value) || (r.op === "lte" && v <= r.value)) return r.tone;
  }
  return null;
}

const LAT = /^(lat|latitude)$|(^|[ _])lat(itude)?$/i;
const LNG = /^(lng|lon|long|longitude)$|(^|[ _])(lng|lon|long|longitude)$/i;
/** Which two columns are a latitude and a longitude, by their names (backend query.lat_lng). */
export function latLng(columns: Column[]): [number, number] | null {
  const find = (rx: RegExp) => columns.findIndex((c) => (c.kind === "number" || c.kind === "money" || c.role === "measure")
    && (rx.test(c.key) || rx.test(c.label.split(" (")[0]) || rx.test(c.label.replace(/^(Average|Middle|Smallest|Largest) /, ""))));
  const a = find(LAT), b = find(LNG);
  return a >= 0 && b >= 0 && a !== b ? [a, b] : null;
}

/** What an answer over time says beyond its points (backend analysis.analyse). */
export interface Analysis {
  periods: string[]; notes: string[]; said: string[];
  trend?: { start: number; end: number; slope: number; r2: number };
  unusual: { at: string; value: number; usual: number; high: boolean }[];
  forecast?: { at: string; value: number; lo: number; hi: number }[];
}
/** Why a number moved against an earlier period (backend analysis.explain). */
export interface Explanation {
  label: string; kind: FieldKind; now: number; before: number; change: number; pct: number | null; against: string; said: string;
  splits: { label: string; share: number; top: unknown[]; groups: { group: unknown; now: number; before: number; change: number }[] }[];
}
/** Countries placed for the bubble map (backend places.locate). */
export interface MapData {
  /** `values`: the data's own spellings of each country ("US", "United States"), so a click drills into them all. */
  points: { code: string; name: string; lat: number; lng: number; value: number; values?: unknown[] }[]; unplaced: string[];
}

/** What a click on an answer can be broken down by (never a sensitive field or an amount), and the drill path saved
 *  on its report, each level named (backend query.drill_choices). A board showing its owner's numbers offers no `by`. */
export interface DrillChoices {
  by: { field: string; label: string; kind: FieldKind }[];
  path: { field: string; bucket: string | null; label: string }[];
}

export interface Answer extends Freshness {
  kind: "answer";
  question: string;
  query: Record<string, unknown>;
  columns: Column[];
  rows: unknown[][];
  chart: ChartKind;
  /** The ways this answer can be drawn so the picture says something, the best first. */
  fits?: ChartKind[];
  /** Said when a way of drawing that was asked for no longer fits. */
  note?: string;
  analysis?: Analysis;
  how: string;
  /** For a map: one point per country at its middle (no coastlines), and the values that were not a country. */
  map?: MapData;
  matrix?: MatrixData;
  /** A custom chart: the ECharts option as the engine cleaned and bound it (backend visuals.py). */
  visual?: Record<string, unknown>;
  drill?: DrillChoices;
  /** After a clarifying question, for people who may write terms: what the person chose, ready to keep. */
  keep_as_term?: { name: string; definition: string; record: string; where: Record<string, unknown>[]; measure: Record<string, unknown> | null };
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
  ids?: string[];
  record: string;
  name: string;
  app: string;
  columns: Column[];
  rows: unknown[][];
  total: number;
  offset: number;
  /** The past day these rows are as at, or none for now. */
  as_at?: string | null;
}

const base = (orgId: string) => `/api/orgs/${orgId}/studio`;

export const studio = {
  overview: (orgId: string) => api.get<Overview>(base(orgId)),
  refresh: (orgId: string) => api.post<{ state: string }>(`${base(orgId)}/refresh`),
  prepare: (orgId: string, shortId: string) => api.post<{ changed: string[]; state: Door; note: string }>(`${base(orgId)}/apps/${shortId}/prepare`),
  explore: (orgId: string, body: { record: string; where?: Condition[]; sort?: { by: string; order: "asc" | "desc" } | null; offset?: number; ids?: string[] | null; as_at?: string | null }) =>
    api.post<ExploreRows>(`${base(orgId)}/explore`, body),
  ask: (orgId: string, question: string, history: { question: string; answer: string }[] = []) =>
    api.post<Answer | Clarify | Cannot>(`${base(orgId)}/ask`, { question, history }),
};

/** A value as a person reads it, for the kind of field it came from. */
export function show(value: unknown, kind: FieldKind | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") {
    if (kind === "percent") return `${value.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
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

/** Names that tell items apart. Two boards drafted a minute apart were both "Customer Reviewer /
 *  Approver Board", and the key form, Health and "Add it to" showed two identical lines (2026-12-23).
 *  A name used once is shown as it is; a repeated one says when each was made, and a number if
 *  that is the same too. */
export function namesApart<T extends { id: string; name: string; created_at?: string | null }>(items: T[]): (item: T) => string {
  const key = (n: string) => n.trim().toLowerCase();
  const count = new Map<string, number>();
  for (const i of items) count.set(key(i.name), (count.get(key(i.name)) ?? 0) + 1);
  const made = (at?: string | null) => {
    const d = at ? new Date(at) : null;
    return d && !Number.isNaN(d.getTime())
      ? d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  };
  const label = new Map<string, string>();
  const used = new Map<string, number>();
  const ordered = [...items].sort((a, b) => Date.parse(a.created_at ?? "") - Date.parse(b.created_at ?? ""));
  for (const i of ordered) {
    if ((count.get(key(i.name)) ?? 0) < 2) { label.set(i.id, i.name); continue; }
    const when = made(i.created_at);
    let text = when ? `${i.name} · made ${when}` : i.name;
    const seen = (used.get(key(text)) ?? 0) + 1;
    used.set(key(text), seen);
    if (seen > 1 || !when) text = `${text} (${seen > 1 ? seen : ordered.filter((o) => key(o.name) === key(i.name)).indexOf(i) + 1})`;
    label.set(i.id, text);
  }
  return (item) => label.get(item.id) ?? item.name;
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

// ── phases 2–5 ────────────────────────────────────────────────────────────

export type Level = "owner" | "editor" | "viewer";

export interface Me {
  user_id: string; email?: string; is_admin: boolean; can_create: boolean; can_connect: boolean; can_write: boolean; links_allowed: boolean;
  /** Agrees terms and marks items Trusted: owners, admins and whoever the organisation added. */
  is_data_owner?: boolean;
}

export interface ItemSummary {
  id: string; kind: "report" | "board" | "folder" | "term" | "source" | "feed" | "combined"; name: string; folder_id: string | null;
  owner_id: string; trusted: boolean; version: number; level: Level; updated_at: string | null; created_at?: string | null;
  /** Shapes for a list card, never a value from the data (backend items.glance). */
  glance?: {
    chart?: ChartKind; record?: string | null;
    tiles?: [number, number, string][];
    from?: string | null; to?: string | null; to_kind?: string; side?: string | null; paused?: boolean;
    source_kind?: string; tables?: number;
    /** A term: what it is about, in its author's words, and whether it works out a number. */
    means?: string; number?: boolean;
    term_kind?: TermKind; status?: "agreed" | "proposed"; proposal?: boolean;
  };
}
export interface Item extends ItemSummary { body: Record<string, any> }

/** What a term is: picks records, works out a number, divides one agreed number by another, or only words. */
export type TermKind = "records" | "number" | "rate" | "words";
export interface TermProposal { body: Record<string, any>; name: string | null; by: string; at: string; note: string }
export interface ItemRef { id?: string; kind: string; name: string; trusted?: boolean; via?: string; missing?: boolean }
export interface Lineage { uses: ItemRef[]; used_by: ItemRef[]; hidden: number }
export interface Usage { opens_30d: number; people_30d: number; opens_90d: number; people_90d: number; last_opened: string | null }
export type ImpactSide = { number?: unknown } | { rows: number; total: number | null } | { cannot: string };
export interface Impact {
  reports: (ItemRef & { label: string; before?: ImpactSide; after?: ImpactSide; changes?: boolean })[];
  /** own_rows: the numbers are only the rows this person may see (an admin's are every row). */
  row_rules: (ItemRef & { says: string })[]; more: number; own_rows: boolean; notes?: string[]; hidden?: number; nothing_waiting?: boolean;
}

/** One of an app's own charts (a Blueprint widget), as Data Studio lists it. */
export interface AppChart {
  app: string; app_name: string; id: string; key: string | null; label: string; kind: string; mark: string | null; description: string;
  page: { id: string; name: string; route: string; access: string };
  terms: string[]; older_terms: { name: string; was?: number; now?: number; gone?: boolean }[]; by_studio: boolean;
  report: Record<string, any> | null; cannot?: string;
  studio_changed_at: string | null; not_on_test: boolean; not_on_production: boolean;
}
export interface AppPage { id: string; name: string; route: string; access: string; coded: boolean }
export interface AppWithCharts {
  short_id: string; name: string; project_id: string; charts: AppChart[]; pages: AppPage[];
  live: { design_version?: number | string; test: { version: string | null; at: string | null } | null; production: { version: string | null; at: string | null } | null };
}

export function termKind(body: Record<string, any> | undefined): TermKind {
  if (body?.rate) return "rate";
  if (body?.measure) return "number";
  if (body?.where?.length) return "records";
  return "words";
}

export interface Tile {
  id: string; kind: "report" | "text"; title?: string; text?: string; w: number; h: number; report_id?: string | null;
  query?: Record<string, unknown> | null; columns?: Column[]; rows?: unknown[][]; chart?: Answer["chart"]; how?: string; map?: MapData; matrix?: MatrixData;
  visual?: Record<string, unknown>;
  error?: string; note?: string; rules?: ColourRule[]; fits?: ChartKind[];
  /** What a drilled tile is, in words ("Status Settled, by carrier"). */
  drilled?: string;
  drill?: DrillChoices;
  analysis?: Analysis; analyse?: { trend?: boolean; forecast?: number } | null;
  /** Board layout (plan …-beyond.md part E): the page it is on, its place on a free layout, hidden on phones. */
  page?: string; pos?: TilePos; phone?: boolean;
}
export interface TilePos { x: number; y: number; w: number; h: number }
export interface BoardPage { id: string; name: string }
export interface BoardView { id: string; name: string; filters: BoardFilter[]; period: string | null; page: string | null }
/** How a board is laid out and looks, kept in its body beside the tiles (backend items._clean_board). */
export interface BoardLook {
  pages?: BoardPage[]; layout?: "flow" | "free"; theme?: ThemeId; density?: "comfortable" | "compact"; views?: BoardView[];
  params?: BoardParam[]; switches?: BoardSwitch[];
}
/** A what-if value a viewer slides; a formula names it as [Name] (backend items._clean_params). */
export interface BoardParam { id: string; name: string; min: number; max: number; step: number; value: number }
/** Which field (a grouping) or which number (a value) the tiles of one kind of record use, picked by the viewer. */
export interface BoardSwitch {
  id: string; name: string; record?: string; slot?: "value" | "grouping";
  options: { label: string; field?: string | null; aggregation?: string }[]; value: number;
}

export type ThemeId = "studio" | "ocean" | "forest" | "sunset" | "berry" | "mono" | "contrast";
/** A board's look: its accent and series colours, mid-tones that read on light and dark paper alike. */
export const THEMES: Record<ThemeId, { name: string; vars: Record<string, string> }> = {
  studio: { name: "Studio", vars: {} },
  ocean: { name: "Ocean", vars: { "--ds-act": "#0b84b5", "--ds-rest": "#9fd3ea", "--ds-s1": "#0b84b5", "--ds-s2": "#14a89a", "--ds-s3": "#5b6ee1",
    "--ds-s4": "#38a3e8", "--ds-s5": "#0f766e", "--ds-s6": "#8a63d2", "--ds-s7": "#7cc4e4", "--ds-s8": "#64748b" } },
  forest: { name: "Forest", vars: { "--ds-act": "#2f8f4e", "--ds-rest": "#b2dcbf", "--ds-s1": "#2f8f4e", "--ds-s2": "#a3a637", "--ds-s3": "#c0762c",
    "--ds-s4": "#3f9fa8", "--ds-s5": "#6b8e23", "--ds-s6": "#8c6d46", "--ds-s7": "#74c08b", "--ds-s8": "#6b7280" } },
  sunset: { name: "Sunset", vars: { "--ds-act": "#e0602a", "--ds-rest": "#f5c4a8", "--ds-s1": "#e0602a", "--ds-s2": "#d4a017", "--ds-s3": "#c2366b",
    "--ds-s4": "#8f4fc1", "--ds-s5": "#f08c5a", "--ds-s6": "#2f8fb5", "--ds-s7": "#b5651d", "--ds-s8": "#78716c" } },
  berry: { name: "Berry", vars: { "--ds-act": "#b0367e", "--ds-rest": "#e9b6d3", "--ds-s1": "#b0367e", "--ds-s2": "#6d4fc2", "--ds-s3": "#d9643a",
    "--ds-s4": "#2d8fb0", "--ds-s5": "#d44f9c", "--ds-s6": "#4e9a6a", "--ds-s7": "#9a7fe0", "--ds-s8": "#71717a" } },
  mono: { name: "Quiet", vars: { "--ds-act": "#5b6b82", "--ds-rest": "#c3cad6", "--ds-s1": "#4b5a70", "--ds-s2": "#7d8ba0", "--ds-s3": "#a4afbf",
    "--ds-s4": "#334155", "--ds-s5": "#94a3b8", "--ds-s6": "#64748b", "--ds-s7": "#cbd5e1", "--ds-s8": "#1e293b" } },
  contrast: { name: "High contrast", vars: { "--ds-act": "#1f5fd1", "--ds-rest": "#8fb0ec", "--ds-s1": "#1f5fd1", "--ds-s2": "#d9480f", "--ds-s3": "#0b8a3e",
    "--ds-s4": "#b8139a", "--ds-s5": "#a87b00", "--ds-s6": "#0e7c86", "--ds-s7": "#6741d9", "--ds-s8": "#495057" } },
};

const GRID = 12;
const overlaps = (a: TilePos, b: TilePos) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

/** A free layout with no two tiles on top of each other: each pushed down past any it lands on, then pulled up as
 *  far as it can go. `fixed` (the tile just moved) keeps its place. */
export function settle(tiles: Tile[], fixed?: string): Tile[] {
  const order = [...tiles].sort((a, b) => (a.id === fixed ? -1 : b.id === fixed ? 1 : 0) || (a.pos!.y - b.pos!.y) || (a.pos!.x - b.pos!.x));
  const placed: Tile[] = [];
  for (const t of order) {
    const p = { ...t.pos! };
    p.w = Math.max(1, Math.min(GRID, p.w)); p.x = Math.max(0, Math.min(GRID - p.w, p.x)); p.y = Math.max(0, p.y);
    if (t.id !== fixed) {
      while (placed.some((o) => overlaps(p, o.pos!))) p.y++;
      while (p.y > 0 && !placed.some((o) => overlaps({ ...p, y: p.y - 1 }, o.pos!))) p.y--;
    }
    placed.push({ ...t, pos: p });
  }
  return tiles.map((t) => placed.find((x) => x.id === t.id)!);
}

/** The flow layout's tiles placed on the free grid in the order they read: quarters become three columns. */
export function toFree(tiles: Tile[]): Tile[] {
  let x = 0, y = 0, rowH = 0;
  return tiles.map((t) => {
    const w = Math.max(1, Math.min(4, t.w)) * 3, h = (t.h ?? 1) * 3;
    if (x + w > GRID) { x = 0; y += rowH; rowH = 0; }
    const pos = { x, y, w, h };
    x += w; rowH = Math.max(rowH, h);
    return { ...t, pos };
  });
}

/** A board filter: a pick (is / in), a range (between, at least, at most) or a search (contains), by field label
 *  (backend boards.with_filters). */
export interface BoardFilter { label: string; op?: "is" | "in" | "between" | "gte" | "lte" | "contains"; value: unknown }
export interface FilterOption {
  label: string; kind: "choice" | "flag" | "number" | "date" | "text"; choices: string[];
  /** On the bar at once (choices, yes/no); the rest are added from "More filters". */
  shown: boolean; tiles: number;
}
/** One group a click names: a value; `values`, several that stand for one (a map's country); `range`, a
 *  histogram's band [from, to). */
export interface DrillAt { field: string; value?: unknown; values?: unknown[]; range?: [number, number] }
/** What a click goes down by, when the person picked it; none, the report's own next level. */
export interface DrillBy { field: string; bucket?: string | null }
export interface DrillStep { at: DrillAt[]; to: "down" | "records"; by?: DrillBy }
export interface Drill { tile: string; steps: DrillStep[] }

export interface RunResult {
  tiles: Tile[]; filters: BoardFilter[]; period: string | null; fresh: string; notes: string[];
  rows_mode: "own" | "same" | "link"; filter_options: FilterOption[];
  /** The what-if values and switch picks the answer used, by id. */
  params?: Record<string, number>; switches?: Record<string, number>;
}

const FINER: Record<string, string> = { year: "quarter", quarter: "month", month: "day", week: "day" };

/** [from, to] (both days included) of one date group as the engine writes it (backend query.bucket_range). */
export function bucketRange(bucket: string, value: unknown): [string, string] | null {
  const v = String(value ?? "");
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  const day = (y: number, m: number, d: number) => new Date(Date.UTC(y, m, d));
  let lo: Date | null = null, hi: Date | null = null;
  if (bucket === "year" && /^\d{4}$/.test(v)) { lo = day(+v, 0, 1); hi = day(+v + 1, 0, 1); }
  const q = /^(\d{4})-Q([1-4])$/.exec(v);
  if (bucket === "quarter" && q) { lo = day(+q[1], 3 * (+q[2] - 1), 1); hi = day(+q[1], 3 * +q[2], 1); }
  const m = /^(\d{4})-(\d{2})$/.exec(v);
  if (bucket === "month" && m && +m[2] >= 1 && +m[2] <= 12) { lo = day(+m[1], +m[2] - 1, 1); hi = day(+m[1], +m[2], 1); }
  if ((bucket === "week" || bucket === "day") && /^\d{4}-\d{2}-\d{2}/.test(v)) {
    lo = new Date(`${v.slice(0, 10)}T00:00:00Z`);
    hi = new Date(lo.getTime() + (bucket === "week" ? 7 : 1) * 86400000);
  }
  if (!lo || !hi || Number.isNaN(lo.getTime())) return null;
  return [iso(lo), iso(new Date(hi.getTime() - 86400000))];
}

/** Whether a clicked group can be drilled down (a date to finer groups, a first grouping into its second). */
export function canDrillDown(columns: Column[], at: Column): boolean {
  const dims = columns.filter((c) => c.role === "dimension");
  if (at.role !== "dimension") return false;
  if (dims.length === 2) return dims[0].key === at.key;
  return !!at.bucket && at.bucket in FINER;
}

/** The level a click goes down to on the report's saved drill path: the one after the deepest level clicked (a
 *  date at that step or a finer one counts as it); null when the path has nothing past it (backend
 *  query._next_level). `clicked`: every group the click names — a matrix cell names its row groups and its column. */
export function nextOnPath(path: DrillChoices["path"] | undefined, clicked: { field: string; bucket?: string | null }[]): DrillChoices["path"][number] | null {
  if (!path?.length || !clicked.length) return null;
  const steps = ["year", "quarter", "month", "week", "day"];
  const reached = (p: DrillChoices["path"][number]) => clicked.some((d) =>
    p.field === d.field && !(p.bucket && d.bucket && steps.indexOf(p.bucket) > steps.indexOf(d.bucket)));
  let i = -1;
  path.forEach((p, k) => { if (reached(p)) i = k; });
  return path.slice(i + 1).find((p) => !reached(p)) ?? null;
}

/** The board filter a click stands for: the value picked, or the dates of the clicked date group. A histogram's band
 *  is not a value a board can be filtered by. */
export function filterFor(at: Column, value: unknown): BoardFilter | null {
  if (at.kind === "range") return null;
  if (at.bucket) {
    const r = bucketRange(at.bucket, value);
    return r ? { label: at.label, op: "between", value: r } : null;
  }
  if (value === null || value === undefined || value === "" || value === "(none)") return null;
  return { label: at.label, value };
}
export interface Share { principal_kind: "user" | "member_role" | "role" | "team"; principal_id: string; level: "editor" | "viewer" }
export interface Principal { kind: Share["principal_kind"]; id: string; name: string; email?: string }
export interface People { people: Principal[]; levels: Principal[]; roles: Principal[]; teams: Principal[] }
export interface LinkInfo {
  id: string; last4: string; cut: Record<string, unknown>[]; cut_label: string; mode: "view" | "edit"; expires_at: string | null;
  password: boolean; email_domain: string | null; allow_export: boolean; opens: number; revoked: boolean; token?: string;
}
export interface ScheduleInfo { id: string; every: Record<string, unknown>; words: string; format: string; enabled: boolean; next_at: string | null; last_result: string | null }
export interface RunRow {
  id: string; kind: string; status: string; side: string | null; dry_run: boolean; message: string | null;
  rows_in: number; rows_new: number; rows_changed: number; rows_removed: number; rows_set_aside: number;
  started_at: string | null; undone: boolean;
}
export interface SourceKind { kind: string; title: string; group: string; live: boolean; ready: boolean; fields: { key: string; label: string; secret?: boolean; default?: string; choices?: string[]; multiline?: boolean }[] }
export interface SourceTable {
  name: string; slug: string; rows?: number | null; size?: number | null; columns?: { name: string; type: string }[]; description?: string;
  mode: "copy" | "live"; why?: string; live_ok?: boolean; use?: boolean; pending?: string[]; fields?: { name: string; label: string; kind: string }[];
}
export interface SourceView extends ItemSummary {
  source_kind: string; settings: Record<string, string>; secrets_set: string[]; tables: SourceTable[];
  last_run: { id: string; at: string; message: string; status: string } | null; uploaded: { name: string; at: string }[];
}
export const FORMATS = [
  { id: "pdf", name: "PDF", about: "Every tile, with the filters and how fresh the data is on the cover." },
  { id: "paged", name: "Paged report (PDF)", about: "Every row of one report to 20,000, for paper: headings on each page, page numbers, totals at the end." },
  { id: "xlsx", name: "Excel", about: "A sheet per tile with its data and an Excel chart." },
  { id: "csv", name: "CSV", about: "The rows behind one report." },
  { id: "png", name: "Picture (PNG)", about: "The whole board, sharp enough for slides." },
  { id: "pptx", name: "PowerPoint", about: "A slide per tile, charts you can still edit, a takeaway on each." },
] as const;

const b2 = (orgId: string) => `/api/orgs/${orgId}/studio`;

export interface AccessRequest {
  id: string; item_id: string; item_name: string; item_kind: string; who: string;
  level: "viewer" | "editor"; note: string; status: "pending" | "approved" | "declined";
  asked_at: string | null; decided_by: string | null; decided_at: string | null;
}

export interface MatchSide { record: string; field: string; label: string; field_label?: string }
export interface MatchProposal { a: MatchSide; b: MatchSide; matched_on: string; rate: number; shared: number; of: number; say: string }
export interface MatchAnswered { id: string; status: "yes" | "no" | "unsure"; matched_on: string | null; rate: number | null; shared: number | null; of: number | null; a: MatchSide; b: MatchSide; in_use: boolean }

export const studio2 = {
  matches: (orgId: string) => api.get<{ proposals: MatchProposal[]; answered: MatchAnswered[] }>(`${b2(orgId)}/matches`),
  answerMatch: (orgId: string, a: MatchSide, b: MatchSide, answer: "yes" | "no" | "unsure") =>
    api.post<MatchAnswered>(`${b2(orgId)}/matches`, { a: { record: a.record, field: a.field }, b: { record: b.record, field: b.field }, answer }),
  removeMatch: (orgId: string, id: string) => api.delete<void>(`${b2(orgId)}/matches/${id}`),
  combinedDraft: (orgId: string, records: string[]) =>
    api.post<{ fields: { name: string; label: string; kind: string }[]; parts: { record: string; fields: Record<string, string> }[] }>(`${b2(orgId)}/combined/draft`, { records }),
  askAccess: (orgId: string, id: string, body: { level?: "viewer" | "editor"; note?: string }) =>
    api.post<AccessRequest>(`${b2(orgId)}/items/${id}/access-requests`, body),
  accessRequests: (orgId: string) => api.get<{ waiting: AccessRequest[]; mine: AccessRequest[] }>(`${b2(orgId)}/access-requests`),
  decideAccess: (orgId: string, requestId: string, approve: boolean) =>
    api.post<AccessRequest>(`${b2(orgId)}/access-requests/${requestId}/decision`, { approve }),
  items: (orgId: string, kind?: string) => api.get<ItemSummary[]>(`${b2(orgId)}/items${kind ? `?kind=${kind}` : ""}`),
  item: (orgId: string, id: string) => api.get<Item>(`${b2(orgId)}/items/${id}`),
  create: (orgId: string, body: { kind: string; name: string; body: Record<string, unknown>; folder_id?: string | null }) =>
    api.post<Item>(`${b2(orgId)}/items`, body),
  save: (orgId: string, id: string, body: { name?: string; body?: Record<string, unknown>; note?: string }) => api.put<Item>(`${b2(orgId)}/items/${id}`, body),
  acceptTerm: (orgId: string, id: string) => api.post<Item>(`${b2(orgId)}/terms/${id}/accept`),
  turnDownTerm: (orgId: string, id: string) => api.post<{ removed: boolean; item?: Item }>(`${b2(orgId)}/terms/${id}/turn-down`),
  impact: (orgId: string, id: string) => api.get<Impact>(`${b2(orgId)}/terms/${id}/impact`),
  addAlert: (orgId: string, id: string, body: Record<string, unknown>) => api.post<Alert>(`${b2(orgId)}/items/${id}/alerts`, body),
  alerts: (orgId: string) => api.get<{ alerts: Alert[]; is_data_owner: boolean }>(`${b2(orgId)}/alerts`),
  itemAlerts: (orgId: string, id: string) => api.get<Alert[]>(`${b2(orgId)}/items/${id}/alerts`),
  changeSchedule: (orgId: string, sid: string, body: Record<string, unknown>) => api.patch<Alert>(`${b2(orgId)}/schedules/${sid}`, body),
  deleteSchedule: (orgId: string, sid: string) => api.delete<void>(`${b2(orgId)}/schedules/${sid}`),
  checkAlert: (orgId: string, sid: string) => api.post<{ state: AlertState; said: string; value?: number | null }>(`${b2(orgId)}/alerts/${sid}/check`),
  alertHistory: (orgId: string, sid: string) => api.get<AlertCheck[]>(`${b2(orgId)}/alerts/${sid}/history`),
  channels: (orgId: string) => api.get<Channel[]>(`${b2(orgId)}/channels`),
  embeds: (orgId: string, itemId: string) => api.get<Embed[]>(`${b2(orgId)}/items/${itemId}/embeds`),
  embed: (orgId: string, itemId: string, body: { app: string; page_id?: string }) =>
    api.post<Embed & { placed?: { in_code: boolean; says?: string }; note: string; door: { ready: boolean } }>(`${b2(orgId)}/items/${itemId}/embeds`, body),
  embedOff: (orgId: string, id: string) => api.delete<void>(`${b2(orgId)}/embeds/${id}`),
  keys: (orgId: string) => api.get<StudioKey[]>(`${b2(orgId)}/keys`),
  makeKey: (orgId: string, body: { name: string; items: string[]; acts_as?: string; expires_in_days?: number }) =>
    api.post<StudioKey & { key: string }>(`${b2(orgId)}/keys`, body),
  revokeKey: (orgId: string, id: string) => api.delete<void>(`${b2(orgId)}/keys/${id}`),
  health: (orgId: string) => api.get<Health>(`${b2(orgId)}/health`),
  appCharts: (orgId: string) => api.get<{ apps: AppWithCharts[]; can_change: boolean }>(`${b2(orgId)}/app-charts`),
  saveAppChart: (orgId: string, app: string, widgetId: string, body: { query?: Record<string, unknown> | null; label?: string }) =>
    api.put<{ widget: { id: string; key: string; label: string }; renamed?: unknown }>(`${b2(orgId)}/app-charts/${app}/${widgetId}`, body),
  placeAppChart: (orgId: string, app: string, body: { page_id: string; query: Record<string, unknown>; label: string }) =>
    api.post<{ widget: { id: string; key: string; label: string }; placed: { in_code: boolean; says?: string } }>(`${b2(orgId)}/app-charts/${app}`, body),
  checkAppChart: (orgId: string, app: string, widgetId: string, body: { query: Record<string, unknown>; label?: string }) =>
    api.post<{ ok: boolean; cannot?: string; cannot_run?: string; answer?: Answer }>(`${b2(orgId)}/app-charts/${app}/${widgetId}/check`, body),
  lineage: (orgId: string, id: string) => api.get<Lineage>(`${b2(orgId)}/items/${id}/lineage`),
  usage: (orgId: string, id: string) => api.get<Usage>(`${b2(orgId)}/items/${id}/usage`),
  remove: (orgId: string, id: string) => api.delete<void>(`${b2(orgId)}/items/${id}`),
  versions: (orgId: string, id: string) => api.get<{ version: number; name: string; saved_at: string }[]>(`${b2(orgId)}/items/${id}/versions`),
  restore: (orgId: string, id: string, version: number) => api.post<Item>(`${b2(orgId)}/items/${id}/restore`, { version }),
  run: (orgId: string, id: string, body: { filters?: BoardFilter[] | null; period?: string | null; drill?: Drill | null;
    params?: Record<string, number> | null; switches?: Record<string, number> | null; published?: boolean } = {}) =>
    api.post<RunResult>(`${b2(orgId)}/items/${id}/run`, body),
  /** A board's draft and published stages: turn them on or off, publish a version (the latest by default). */
  stage: (orgId: string, id: string, body: { on?: boolean; publish?: number }) => api.post<Item>(`${b2(orgId)}/items/${id}/stage`, body),
  explain: (orgId: string, query: Record<string, unknown>) => api.post<Explanation>(`${b2(orgId)}/explain`, { query }),
  drill: (orgId: string, query: Record<string, unknown>, at: DrillStep["at"], to: DrillStep["to"], by?: DrillBy) =>
    api.post<Answer & { drilled: string; notes?: string[] }>(`${b2(orgId)}/drill`, { query, at, to, ...(by ? { by } : {}) }),
  query: (orgId: string, query: Record<string, unknown>) => api.post<Answer>(`${b2(orgId)}/query`, { query }),
  functions: (orgId: string) => api.get<{ functions: { name: string; group: string; usage: string; about: string; example: string }[]; operators: { symbol: string; about: string }[] }>(`${b2(orgId)}/functions`),
  checkFormula: (orgId: string, body: { record: string; label?: string; expression: string; calcs?: unknown[] }) =>
    api.post<{ label: string; expression: string; kind: string; sample: unknown[] }>(`${b2(orgId)}/formula/check`, body),
  formulaWords: (orgId: string, body: { record: string; words: string; calcs?: unknown[] }) =>
    api.post<{ label: string; expression: string; kind: string; sample: unknown[] }>(`${b2(orgId)}/formula/words`, body),
  change: (orgId: string, words: string, current: Record<string, unknown>) =>
    api.post<Answer | Clarify | Cannot>(`${b2(orgId)}/ask`, { question: words, current }),
  draft: (orgId: string, for_whom: string) => api.post<Item & { dropped: number }>(`${b2(orgId)}/boards/draft`, { for_whom }),
  trust: (orgId: string, id: string, trusted: boolean) => api.post<Item>(`${b2(orgId)}/items/${id}/trust`, { trusted }),
  people: (orgId: string) => api.get<People>(`${b2(orgId)}/people`),
  shares: (orgId: string, id: string) => api.get<{ owner_id: string; level: Level; shares: Share[]; rows: "own" | "same" }>(`${b2(orgId)}/items/${id}/shares`),
  setShares: (orgId: string, id: string, shares: Share[], rows?: "own" | "same") => api.put(`${b2(orgId)}/items/${id}/shares`, { shares, rows }),
  links: (orgId: string, id: string) => api.get<LinkInfo[]>(`${b2(orgId)}/items/${id}/links`),
  makeLink: (orgId: string, id: string, body: Record<string, unknown>) => api.post<LinkInfo>(`${b2(orgId)}/items/${id}/links`, body),
  revokeLink: (orgId: string, id: string, linkId: string) => api.delete<void>(`${b2(orgId)}/items/${id}/links/${linkId}`),
  schedules: (orgId: string, id: string) => api.get<ScheduleInfo[]>(`${b2(orgId)}/items/${id}/schedules`),
  addSchedule: (orgId: string, id: string, body: Record<string, unknown>) => api.post<ScheduleInfo>(`${b2(orgId)}/items/${id}/schedules`, body),
  removeSchedule: (orgId: string, id: string, sid: string) => api.delete<void>(`${b2(orgId)}/items/${id}/schedules/${sid}`),
  activity: (orgId: string, id: string) => api.get<{ at: string; actor: string; action: string }[]>(`${b2(orgId)}/items/${id}/activity`),
  settings: (orgId: string) => api.get<Record<string, any>>(`${b2(orgId)}/settings`),
  setSettings: (orgId: string, body: Record<string, unknown>) => api.put<Record<string, any>>(`${b2(orgId)}/settings`, body),
  // sources
  kinds: (orgId: string) => api.get<{ kinds: SourceKind[]; addresses: string[] }>(`${b2(orgId)}/sources/kinds`),
  fill: (orgId: string, kind: string, text: string) => api.post<{ fields: Record<string, string>; missing: string[] }>(`${b2(orgId)}/sources/fill`, { kind, text }),
  test: (orgId: string, body: Record<string, unknown>) => api.post<{ ok: boolean; message: string; addresses?: string[] }>(`${b2(orgId)}/sources/test`, body),
  look: (orgId: string, body: Record<string, unknown>) => api.post<{ tables: SourceTable[] }>(`${b2(orgId)}/sources/look`, body),
  makeSource: (orgId: string, body: Record<string, unknown>) => api.post<SourceView>(`${b2(orgId)}/sources`, body),
  source: (orgId: string, id: string) => api.get<SourceView>(`${b2(orgId)}/sources/${id}`),
  saveSource: (orgId: string, id: string, body: Record<string, unknown>) => api.put<SourceView>(`${b2(orgId)}/sources/${id}`, body),
  refreshSource: (orgId: string, id: string) => api.post<{ status: string; message: string; set_aside: number; pending: Record<string, string[]> }>(`${b2(orgId)}/sources/${id}/refresh`),
  acceptColumns: (orgId: string, id: string, table: string, add: string[]) => api.post<SourceView>(`${b2(orgId)}/sources/${id}/columns`, { table, add }),
  upload: (orgId: string, id: string, file: File) => { const f = new FormData(); f.append("file", file); return api.upload<SourceView & { note?: string; run?: { message: string } }>(`${b2(orgId)}/sources/${id}/upload`, f); },
  runs: (orgId: string, id: string) => api.get<RunRow[]>(`${b2(orgId)}/items/${id}/runs`),
  setAside: (orgId: string, runId: string) => api.get<{ id: string; row: Record<string, unknown>; reason: string }[]>(`${b2(orgId)}/runs/${runId}/set-aside`),
  store: (orgId: string) => api.get<{ kind: string; bucket?: string; prefix?: string; region?: string; can_change: boolean; policy: unknown }>(`${b2(orgId)}/store`),
  moveStore: (orgId: string, body: Record<string, unknown>) => api.put<{ moved: number }>(`${b2(orgId)}/store`, body),
  // feeds and writing
  stepFromWords: (orgId: string, words: string, columns: string[]) => api.post<{ step?: Record<string, unknown>; ask?: string }>(`${b2(orgId)}/feeds/step-from-words`, { words, columns }),
  previewFeed: (orgId: string, body: Record<string, unknown>, suggest = true) => api.post<any>(`${b2(orgId)}/feeds/preview`, { body, suggest }),
  makeFeed: (orgId: string, name: string, body: Record<string, unknown>) => api.post<Item>(`${b2(orgId)}/feeds`, { name, body }),
  saveFeed: (orgId: string, id: string, name: string, body: Record<string, unknown>) => api.put<Item>(`${b2(orgId)}/feeds/${id}`, { name, body }),
  runFeed: (orgId: string, id: string, dry_run: boolean) => api.post<any>(`${b2(orgId)}/feeds/${id}/run`, { dry_run }),
  promote: (orgId: string, id: string) => api.post<Item>(`${b2(orgId)}/feeds/${id}/promote`),
  scheduleFeed: (orgId: string, id: string, every: Record<string, unknown>) => api.post<{ words: string }>(`${b2(orgId)}/feeds/${id}/schedule`, { every }),
  undo: (orgId: string, runId: string) => api.post<{ message: string }>(`${b2(orgId)}/runs/${runId}/undo`, {}),
  editCell: (orgId: string, record: string, id: string, changes: Record<string, unknown>) => api.post<{ ok: boolean; message: string }>(`${b2(orgId)}/explore/cell`, { record, id, changes }),
  addRows: (orgId: string, record: string, rows: Record<string, unknown>[]) => api.post<{ added: number; results: { row: number; ok: boolean; message: string }[] }>(`${b2(orgId)}/explore/rows`, { record, rows }),
  // data quality, and changing many records at once
  quality: (orgId: string) => api.get<QualityAll>(`${b2(orgId)}/quality`),
  qualityOf: (orgId: string, record: string) => api.get<QualityRecord & { can_fix: boolean }>(`${b2(orgId)}/quality/records/${encodeURIComponent(record)}`),
  bulkPlan: (orgId: string, body: BulkAsk) => api.post<BulkPlan>(`${b2(orgId)}/bulk/plan`, body),
  bulkApply: (orgId: string, body: BulkAsk & { expect: number }) => api.post<BulkDone>(`${b2(orgId)}/bulk/apply`, body),
  bulkRecent: (orgId: string) => api.get<{ changes: BulkChange[] }>(`${b2(orgId)}/bulk/recent`),
  historyDays: (orgId: string, record: string) => api.get<HistoryDays>(`${b2(orgId)}/history/records/${encodeURIComponent(record)}`),
  historyChanges: (orgId: string, record: string, since: string, until?: string | null) => api.post<HistoryChanges>(`${b2(orgId)}/history/changes`, { record, since, until: until ?? null }),
  historyRecord: (orgId: string, record: string, id: string) => api.post<RecordStory>(`${b2(orgId)}/history/record`, { record, id }),
  thisWeek: (orgId: string) => api.get<ThisWeek>(`${b2(orgId)}/insights`),
  understand: (orgId: string, record: string, outcome: Outcome, where?: Condition[]) =>
    api.post<Drivers>(`${b2(orgId)}/understand`, { record, outcome, where: where ?? null }),
  predict: (orgId: string, record: string, outcome: Outcome) => api.post<Predictions>(`${b2(orgId)}/predict`, { record, outcome }),
  bulkUndo: (orgId: string, runId: string) => api.post<{ put_back: number; skipped: string[]; shown: boolean; message: string }>(`${b2(orgId)}/bulk/${runId}/undo`, {}),
};

/** A day as YYYY-MM-DD, so many days before today (by the person's own calendar). */
// ── Understand and predict (plan 2026-12-27, parts 4 and 6) ───────────────

/** What a person wants understood: a value a field can have ("Status is Cancelled"), yes/no, or a number. `open`:
 * the values that mean it isn't decided yet, so those records are predicted for, not learned from. */
export interface Outcome { field: string; is?: string | boolean; open?: string[] }

export interface Driver { field: string; label: string; when: string; count: number; value: number; usual?: number; times: number | null; said: string; ids: string[] }
export interface Segment { when: string[]; count: number; value: number; times: number | null; said: string; ids: string[] }

export interface Drivers {
  record: string; name: string; records: number; usual: number; usual_said: string;
  outcome: { field: string; kind: "yes_no" | "number"; label: string; words: string };
  drivers: Driver[]; segments: Segment[]; fields: { field: string; label: string; strength: number }[];
  left_out: string[]; none: boolean;
}

export interface Prediction { id: string; name: string; score: number; why: { said: string; up: boolean; by: number }[] }

export interface Predictions {
  record: string; name: string; outcome: Drivers["outcome"];
  quality: { grade: "good" | "fair" | "weak"; said: string; auc?: number; lift?: number; held_back: number };
  left_out: string[]; learned_from: number; scored: number; likely?: number | null; rows: Prediction[];
  weights?: { field: string; label: string; weight: number }[]; ids?: string[]; said?: string; note?: string;
}

// ── This week in your data (plan 2026-12-27, part 5) ──────────────────────

export interface WeekInsight {
  record: string; name: string; app: string; when?: string;
  kind: "count" | "amount" | "mix" | "changes"; field?: string; value?: string; up: boolean; score: number;
  said: string; why?: string | null;
  /** The nine 7-day totals ending today, oldest first (count and amount). */
  series?: number[];
  /** The report that shows it, to open as a report. */
  query?: Record<string, unknown>;
  since?: string;
}

export interface ThisWeek { from: string; to: string; said: string; insights: WeekInsight[]; looked: number; quiet: string[]; not_read: string[]; notes?: string[] }

/** The fields an outcome can be named on: a choice, a yes/no, or a number — never a sensitive one. */
export function outcomeFields(rec: StudioRecord | undefined): StudioField[] {
  return (rec?.fields ?? []).filter((f) => !f.sensitive && (f.kind === "choice" || f.kind === "flag" || f.kind === "number" || f.kind === "money" || f.kind === "percent"));
}

export function daysAgo(n: number): string {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export type HistoryDays = { record: string; name: string; days: string[]; first: string | null; last: string | null;
  keeps: { every_day_for: number; monthly_for_months: number } };

export type FieldMove = { field: string; label: string; before?: unknown; after?: unknown };

export type HistoryChanges = {
  record: string; name: string; since: string; until: string | null; read_since: string | null; read_until: string | null;
  now: number; added: number; removed: number; changed: number; words: string;
  fields: { field: string; label: string; count: number }[];
  sample: { id: string; name: string | null; fields: FieldMove[] }[];
  added_sample: { id: string; name: string | null }[]; removed_sample: { id: string; name: string | null }[];
};

export type RecordStory = { record: string; id: string; first: string | null;
  steps: { day: string; first?: boolean; added?: boolean; removed?: boolean; fields: FieldMove[] }[] };

export type QualityCheck = "missing" | "not_allowed" | "broken_link" | "duplicate" | "bad_format" | "odd_date" | "unusual";

export type QualityProblem = {
  check: QualityCheck;
  field: string | null;
  label: string | null;
  severity: "fault" | "note";
  count: number;
  said: string;
  /** The records it names (up to 2,000); only on one record's check. */
  ids?: string[];
  fix: { kind: "set"; field: string } | { kind: "remove"; keeps: string } | null;
  values?: [string, number][];
  choices?: string[];
  groups?: { value: string; count: number; ids: string[] }[];
};

export type QualityRecord = {
  record: string; name: string; app: string;
  rows: number | null; clean?: number; score: number | null;
  problems: QualityProblem[]; error?: string;
};

export type QualityAll = {
  apps: { app: string; name: string; source: boolean; rows: number; score: number | null; faults: number; records: QualityRecord[] }[];
  rows: number; score: number | null; can_fix: boolean; notes: string[];
};

export type BulkAsk = {
  record: string; ids?: string[] | null; where?: Condition[]; every?: boolean;
  set?: Record<string, unknown>; remove?: boolean;
};

export type BulkPlan = {
  record: string; name: string; app: string; app_name: string; side: string;
  count: number; already: number; changes: Record<string, unknown>; remove: boolean;
  sample: { id: string; name: string | null; fields: { field: string; before?: unknown; after?: unknown }[] }[];
  more: number; warnings: string[]; words: string;
};

export type BulkDone = { run: string | null; changed: number; removed: number; refused: number; reasons: string[]; shown: boolean; message: string };

export type BulkChange = {
  id: string; words: string | null; status: string; record: string | null; side: string | null; at: string;
  changed: number; removed: number; refused: number; undone: boolean; can_undo: boolean;
};

/** Download an export as the signed-in person (or through a link). */
export async function download(path: string, body: Record<string, unknown>, fallbackName: string): Promise<void> {
  const { authFetch } = await import("@/lib/api");
  const base = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";
  const res = await authFetch(`${base}${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  if (!res.ok) {
    let msg = `Export failed (${res.status}).`;
    try { const j = await res.json(); msg = (j?.detail as string) || msg; } catch { /* keep the status */ }
    throw new Error(msg);
  }
  const name = /filename="([^"]+)"/.exec(res.headers.get("content-disposition") || "")?.[1] || fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = document.createElement("a");
  a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 2000);
}

export const WINDOWS: { id: string; label: string }[] = [
  { id: "all", label: "All time" }, { id: "today", label: "Today" }, { id: "this_week", label: "This week" },
  { id: "last_week", label: "Last week" }, { id: "this_month", label: "This month" }, { id: "last_month", label: "Last month" },
  { id: "last_7_days", label: "Last 7 days" }, { id: "last_30_days", label: "Last 30 days" }, { id: "last_90_days", label: "Last 90 days" },
  { id: "this_quarter", label: "This quarter" }, { id: "last_quarter", label: "Last quarter" }, { id: "this_year", label: "This year" },
  { id: "last_year", label: "Last year" }, { id: "month_to_date", label: "Month so far" }, { id: "quarter_to_date", label: "Quarter so far" },
  { id: "year_to_date", label: "Year so far" }, { id: "last_12_months", label: "Last 12 months" },
];


// ── words for people ──────────────────────────────────────────────────────

/** "4 min ago", "yesterday", "3 Dec" — how long since, as a person says it. */
export function ago(when: string | number | null | undefined): string {
  if (when === null || when === undefined || when === "") return "";
  // the server keeps UTC; a time written without a zone is still UTC, not the viewer's local time
  const t = typeof when === "number" ? when * (when < 1e12 ? 1000 : 1)
    : Date.parse(/[zZ]|[+-]\d\d:?\d\d$/.test(when) || !when.includes("T") ? when : `${when}Z`);
  if (!Number.isFinite(t)) return "";
  const mins = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins} min ago`;
  if (mins < 1440) return `${Math.round(mins / 60)} h ago`;
  if (mins < 2880) return "yesterday";
  if (mins < 10080) return `${Math.round(mins / 1440)} days ago`;
  return new Date(t).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

/** A piece of an answer's sentence: words, or a figure drawn as a figure. */
export type Said = string | { n: string };

/** How a value moved against what it was compared with, from the columns the engine added beside it
 *  (`<key>__prev` and `<key>__change`, or `<key>__target`), in words; null when it was not compared. */
export function comparison(columns: Column[], row: unknown[], key: string): { change: string; against: string; pct: number | null; before: unknown; kind: FieldKind } | null {
  const at = (suffix: string) => columns.findIndex((c) => c.role === "compare" && c.key === `${key}__${suffix}`);
  const chg = at("change");
  const before = at("prev") >= 0 ? at("prev") : at("target");
  if (chg < 0 || before < 0) return null;
  const pct = typeof row[chg] === "number" ? (row[chg] as number) : null;
  const target = at("target") >= 0;
  const label = columns[before].label;
  const against = target ? "against the target" : `against ${(/\(([^)]*)\)/.exec(label)?.[1] ?? "the period before").replace(/ \(.*$/, "")}`;
  const change = pct === null ? "no earlier figure" : `${pct > 0 ? "+" : ""}${pct.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`;
  return { change, against, pct, before: row[before], kind: columns[before].kind };
}

/** The answer in one plain sentence, worked out from its rows — never by a model,
 *  so it can only say what the rows say. */
export function sayAnswer(a: Pick<Answer, "chart" | "columns" | "rows" | "query">): Said[] {
  const cols = a.columns.map((c, i) => [c, i] as const);
  const dim = cols.find(([c]) => c.role === "dimension");
  const mea = cols.find(([c]) => c.role === "measure");
  const agg = String(((a.query as { measures?: { aggregation?: string }[] })?.measures ?? [])[0]?.aggregation ?? "count");
  if (!a.rows.length) return ["Nothing matches."];
  if (!mea) return [`Here ${a.rows.length === 1 ? "is the 1 row" : `are the ${a.rows.length.toLocaleString()} rows`} that match.`];
  const [m, mi] = mea;
  const fig = (v: unknown) => ({ n: show(v, m.kind) });
  if (a.chart === "histogram" && dim && dim[0].kind === "range") {
    // the band most records fall in, and how many records there are
    const counts = a.rows.map((r) => Number(r[mi]) || 0);
    const all = counts.reduce((x, y) => x + y, 0);
    const most = counts.indexOf(Math.max(...counts));
    return [`Of `, { n: all.toLocaleString() }, ` records, the most (`, { n: counts[most].toLocaleString() }, `) have ${dim[0].label.toLowerCase()} from ${String(a.rows[most][dim[1]])}.`];
  }
  const middle = cols.find(([c]) => c.spread === "median");
  if (a.chart === "boxplot" && middle) {
    const [c, ci] = middle;
    const name = c.label.replace(/^Middle /, "");
    if (!dim) return [`The middle ${name} is `, { n: show(a.rows[0][ci], c.kind) }, `; half of them are between `,
      { n: show(a.rows[0][cols.find(([x]) => x.spread === "q1")![1]], c.kind) }, ` and `, { n: show(a.rows[0][cols.find(([x]) => x.spread === "q3")![1]], c.kind) }, `.`];
    const top = a.rows.reduce((b, r) => (Number(r[ci]) > Number(b[ci]) ? r : b), a.rows[0]);
    return [`${show(top[dim[1]], dim[0].kind)} has the highest middle ${name}, `, { n: show(top[ci], c.kind) }, `.`];
  }
  if (!dim || a.chart === "number") {
    const moved = comparison(a.columns, a.rows[0], m.key);
    return [`${m.label}: `, fig(a.rows[0][mi]), ...(moved ? [", ", { n: moved.change }, ` ${moved.against}`] : []), "."];
  }
  const [d, di] = dim;
  const label = (r: unknown[]) => show(r[di], d.kind);
  const vals = a.rows.map((r) => Number(r[mi]) || 0);
  if (a.chart === "line" || d.bucket) {
    const first = a.rows[0], last = a.rows[a.rows.length - 1];
    const same = Number(first[mi]) === Number(last[mi]);
    const out: Said[] = same
      ? [`${m.label} was `, fig(last[mi]), ` in ${label(first)} and again in ${label(last)}.`]
      : [`${m.label} went from `, fig(first[mi]), ` in ${label(first)} to `, fig(last[mi]), ` in ${label(last)}.`];
    const peak = vals.indexOf(Math.max(...vals));
    if (a.rows.length > 2 && peak !== vals.length - 1 && peak !== 0) out.push(` The highest was `, fig(a.rows[peak][mi]), ` in ${label(a.rows[peak])}.`);
    return out;
  }
  if (a.rows.length === 1) return [`${label(a.rows[0])}: `, fig(a.rows[0][mi]), "."];
  const order = vals.map((v, k) => k).sort((x, y) => vals[y] - vals[x]);
  const top = order[0], low = order[order.length - 1];
  if (vals[top] === vals[low]) return [`Each ${d.label.toLowerCase()} has `, fig(a.rows[top][mi]), "."];
  const adds = agg === "count" || agg === "sum" || agg === "distinct";
  const total = vals.reduce((x, y) => x + y, 0);
  const tied = order.filter((k) => vals[k] === vals[top]);
  if (tied.length > 1) {   // a shared lead is said as one
    const names = tied.slice(0, 3).map((k) => label(a.rows[k]));
    const who = tied.length > 3 ? `${names.join(", ")} and ${tied.length - 3} more` : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
    return adds && total > 0
      ? [`${who} share the lead with `, fig(a.rows[top][mi]), ` each, of the `, fig(total), ` in all.`]
      : [`${who} share the top spot at `, fig(a.rows[top][mi]), "."];
  }
  if (adds && total > 0) {
    const pct = Math.round((vals[top] / total) * 100);
    return [`${label(a.rows[top])} leads with `, fig(a.rows[top][mi]), `, `, { n: `${pct}%` }, ` of the `, fig(total), ` in all.`];
  }
  return [`${label(a.rows[top])} is highest at `, fig(a.rows[top][mi]), `; ${label(a.rows[low])} is lowest at `, fig(a.rows[low][mi]), "."];
}

/** The sentence as plain text — for titles, history and screen readers. */
export function sayText(a: Pick<Answer, "chart" | "columns" | "rows" | "query">): string {
  return sayAnswer(a).map((p) => (typeof p === "string" ? p : p.n)).join("");
}


// ── alerts and Health (plan 2026-12-22, part 3) ─────────────────────────────

export type AlertState = "ok" | "firing" | null;
export type AlertWhen =
  | { kind: "above" | "below"; value: number }
  | { kind: "change"; percent: number }
  | { kind: "stale"; hours: number; field?: string };

/** Any schedule (an export, a feed or an alert) as the schedules routes give it. */
export type Alert = {
  id: string; what: "alert" | "export" | "feed"; item_id: string;
  item: { id: string; name: string; kind: string } | null;
  name: string | null; words: string | null; check: string; every: Record<string, unknown>;
  rule: { when?: AlertWhen; repeat?: "once" | "every"; email?: boolean; channels?: string[]; check?: string;
          watch?: { name: string; tile?: string | null; measure?: string } } | null;
  state: AlertState; enabled: boolean; deliver: { emails?: string[]; principals?: unknown[] };
  snoozed_until: string | null; next_at: string | null; last_at: string | null;
  last_result: string | null; stopped_why: string | null; created_by: string;
};
export type AlertCheck = { at: string | null; state: AlertState; said: string; value: unknown; told: number | null; snoozed: boolean | null };
export type Channel = { id: string; label: string; kind: "teams_channel" | "slack_channel"; ready: boolean };
export type Health = {
  copy: { state?: string; finished_at: string | null; refresh_minutes: number; old: boolean };
  apps: { short_id: string; name: string; copied_at: string | null; from?: string; rows: number; tables: number;
          failed: { table: string; said: string }[]; error?: string | null }[];
  feeds: { id: string; name: string; kind: string; last: null | { status: string; at: string | null; dry_run?: boolean; rows_in: number; rows_written?: number; set_aside: number; said: string | null } }[];
  schedules: Alert[];
  ask: { usd: number; calls: number };
  boards: { most: { id: string; name: string; opens_30d: number; created_at?: string | null }[]; unused: { id: string; name: string; opens_30d: number; created_at?: string | null }[] };
};

// ── Studio keys (plan 2026-12-22, part 4) ───────────────────────────────────

export type StudioKey = {
  id: string; name: string; last4: string; items: { id: string; name: string | null }[]; acts_as: string;
  expires_at: string | null; revoked_at: string | null; last_used_at: string | null; uses: number; created_at: string | null;
};

/** Where an outside tool reads, by the platform's own address. */
export function feedUrls(orgId: string, origin: string) {
  const root = `${origin}/api/studio-feeds/${orgId}`;
  return {
    odata: `${root}/odata`,
    csv: (id: string) => `${root}/items/${id}.csv`,
    json: (id: string) => `${root}/items/${id}.json`,
  };
}

// ── A board on an app page (plan 2026-12-22, §4.4) ──────────────────────────

export type Embed = {
  id: string; item_id: string; item_name: string | null; app: string; page_id: string | null; on: boolean;
  opens: number; last_opened_at: string | null; created_at: string | null; snippet: string;
};
