// The super admin's Learning view: what the backend serves (routers/admin_learning.py).

export interface Measure {
  key: string;
  label: string;
  better: "lower" | "higher";
  unit?: "%" | "$";
  about: string;
  value: number | null;
  previous: number | null;
}

export interface ComponentRow {
  component: string;
  steps: number;
  repairs: number;
  failures: number;
  review_findings: number;
  runtime_errors: number;
  smith_turns: number;
  commits: number;
  model_calls: number;
  cost_usd: number;
  repairs_per_step: number | null;
  recurring: number;
}

export interface LearningOverview {
  measures: { window: { since: string; until: string; days: number }; measures: Measure[]; now: Record<string, unknown> };
  stream: {
    events: number;
    apps: number;
    orgs: number;
    last_at: string | null;
    waiting: number;
    by_kind: Record<string, { events: number; cost_usd: number }>;
  };
  components: ComponentRow[];
  orgs: { total: number; contributing: number };
  release: {
    current: number;
    latest: { id: number; at: string | null; lessons: number; rollout: string; note: string | null } | null;
  };
  patterns: {
    by_status: Record<string, number>;
    top: { id: string; title: string; kind: string; component: string | null; apps: number; events: number; trend: string; status: string }[];
  };
  upstream: { written_by: string; showed_as: string; errors: number }[];
  iterations: { by_kind: Record<string, number>; by: Record<string, number> };
  lessons?: { by_status: Record<string, number>; waiting_for_you: number; reviewer_calls: number };
}

export interface LearningEvent {
  id: string;
  at: string | null;
  kind: string;
  app: string | null;
  component: string | null;
  node: string | null;
  outcome: string | null;
  release: number | null;
  model: string | null;
  cost_usd: number | null;
  signature: string | null;
  contributes: boolean;
  payload: Record<string, unknown>;
  has_evidence: boolean;
}

/** What each kind of event is, in words. */
export const KIND_SAID: Record<string, string> = {
  "build.run": "Build runs",
  "build.node": "Build steps",
  "build.repair": "Repairs",
  "build.unrepaired": "Not repaired",
  "build.failed": "Failed steps",
  "review.finding": "Review findings",
  "page.look": "Page looks",
  "runtime.error": "Runtime errors",
  "runtime.silent": "Silent failures",
  "runtime.slow": "Slow pages",
  "runtime.heal": "Self-heals",
  "smith.turn": "Smith turns",
  "smith.correction": "Corrections",
  "gate.answer": "Gate answers",
  "blueprint.commit": "Blueprint changes",
  "model.call": "Model calls",
  "lesson.used": "Lessons handed to agents",
  "heal.applied": "Fixes applied",
  "heal.proven": "Fixes proven on a copy",
  "heal.kept": "Fixes kept after the watch",
  "heal.reverted": "Fixes undone by the watch",
  "heal.undone": "Fixes undone by the owner",
  "audit.buttons": "Buttons that do nothing",
  "audit.accessibility": "Accessibility issues",
  "app.session": "App sessions",
};

export const COMPONENT_SAID: Record<string, string> = {
  requirements: "Requirements",
  design: "Design",
  data_model: "Data model",
  business_rules: "Business rules",
  workflows: "Workflows",
  pages: "Pages",
  integrations: "Integrations",
  words: "Words",
  languages: "Languages",
  emails: "Emails",
  analytics: "Analytics",
  sign_in: "Sign-in",
  platform: "Platform",
};

export function showMeasure(m: Pick<Measure, "unit">, v: number | null): string {
  if (v === null || v === undefined) return "—";
  if (m.unit === "%") return `${(v * 100).toFixed(1)}%`;
  if (m.unit === "$") return `$${v.toFixed(2)}`;
  return v.toFixed(2);
}

/** Better, worse or the same as the window before, the way this measure reads. */
export function trend(m: Measure): "better" | "worse" | "same" | null {
  if (m.value === null || m.previous === null) return null;
  if (Math.abs(m.value - m.previous) < 1e-9) return "same";
  const up = m.value > m.previous;
  return (m.better === "higher") === up ? "better" : "worse";
}

export interface Pattern {
  id: string;
  signature: string;
  kind: string;
  component: string | null;
  node: string | null;
  title: string;
  events: number;
  apps: number;
  orgs: number;
  contributing_orgs: number;
  events_week: number;
  events_week_before: number;
  trend: string;
  status: string;
  has_stack: boolean;
  lesson_id: string | null;
  note: string | null;
  first_seen: string | null;
  last_seen: string | null;
}

export const PATTERN_STATUS_SAID: Record<string, string> = {
  no_lesson: "No lesson",
  candidate: "Candidate",
  in_force: "Lesson in force",
  recurring_despite_lesson: "Recurring despite a lesson",
  not_a_fault: "Not a fault",
};

export const TREND_SAID: Record<string, string> = {
  new: "New this week",
  rising: "Rising",
  steady: "Steady",
  falling: "Falling",
  quiet: "Quiet",
};

export const ITERATION_SAID: Record<string, string> = {
  misread: "Misread",
  unsaid: "Unsaid",
  taste: "Taste",
  changed_mind: "Changed mind",
  unsorted: "Unsorted",
};

// ── Lessons, the reviewer, releases ─────────────────────────────────────────

export interface Lesson {
  id: string;
  status: string;
  version: number;
  ladder: string;
  pattern_id: string | null;
  created_at: string | null;
  in_force_at: string | null;
  uses: number;
  statement: string;
  cause: string;
  components: string[];
  rung: string;
  scope: { level?: string; org_id?: string; project_id?: string; [k: string]: unknown };
  carrier: { kind?: string; agents?: string[]; node?: string; describe?: string; title?: string; [k: string]: unknown };
  evidence: { apps?: number; orgs?: number; contributing_orgs?: number; events?: number; walked?: { component: string; finding: string }[]; cause_by?: string; [k: string]: unknown };
  proof: { kind?: string; passed?: boolean; checks?: { check: string; passed: boolean }[]; pr?: { ok: boolean; path?: string; title?: string; why?: string }; [k: string]: unknown };
  approved_by: string | null;
  approved_at: string | null;
}

export interface Review {
  id: string;
  at: string | null;
  lesson_id: string | null;
  version: number | null;
  stage: string;
  decision: string;
  confidence: number | null;
  relied_on: Record<string, unknown>;
  checked: { item: string; passed: boolean }[];
  hard_rules: { rule: string; passed: boolean; detail: string }[];
  reasons: string;
  model: string | null;
  criteria_version: number | null;
  sent_to_owner: boolean;
  why_sent: string | null;
  owner_decision: string | null;
  outcome: string | null;
  overrules: string | null;
}

export interface Release {
  id: number;
  created_at: string | null;
  forge_commit: string | null;
  entries: { lesson: string; version: number }[];
  rollout: string;
  stopped_reason: string | null;
  note: string | null;
  current: boolean;
}

export const LESSON_STATUS_SAID: Record<string, string> = {
  candidate: "Candidate",
  proving: "Proving",
  approved: "Approved, waiting to merge",
  in_force: "In force",
  paused: "Paused",
  retired: "Retired",
  rejected: "Rejected",
};

export const RUNG_SAID: Record<string, string> = {
  platform_code: "Platform code",
  projection_rule: "Projection rule",
  check: "Check",
  building_block: "Building block",
  skill: "Skill",
  prompt: "Prompt",
  platform_default: "Platform default",
  type_default: "Default for the app type",
  org_default: "Organisation default",
  gate_question: "Question at the gate",
  agent_note: "Note for an agent",
};

export const SCOPE_SAID: Record<string, string> = {
  platform: "Everyone",
  type: "This kind of app",
  domain: "This domain",
  type_domain: "This kind of app in this domain",
  users: "These users",
  traits: "Apps with these traits",
  org: "One organisation",
  app: "One app",
};

export const DECISION_SAID: Record<string, string> = {
  accept: "Accepted",
  accept_narrower: "Accepted, narrower",
  lower_rung: "Sent a rung lower",
  reject: "Rejected",
  to_owner: "Sent to you",
  go_on: "Go on",
  hold: "Held",
  roll_back: "Rolled back",
  keep: "Kept",
  retire: "Retired",
  rework: "Rework",
  merged: "Merged",
  rolled_back: "Rolled back",
  waiting: "Waiting",
};

export const WHY_SENT_SAID: Record<string, string> = {
  low_confidence: "its confidence is below the bar",
  conflicting_evidence: "the evidence conflicts",
  sensitive_area: "it touches one of your five areas",
  new_kind_of_app: "it is the first lesson for this kind of app",
  drift: "a fresh review disagreed with it",
  merge_bar_not_met: "not every condition for merging held",
  rollback_failed: "the rollback did not apply",
};

export function scopeSaid(scope: Lesson["scope"]): string {
  return SCOPE_SAID[scope?.level ?? "platform"] ?? scope?.level ?? "Everyone";
}

export interface ReplayCase {
  id: string;
  source: "review" | "incident" | "statement" | string;
  signature: string;
  app: string | null;
  component: string | null;
  node: string | null;
  expected: { finding?: boolean; fails?: boolean };
  last_run: string | null;
  passed: boolean | null;
  lessons: string[];
}

export interface ReplayResult {
  at?: string;
  cases?: number;
  passed?: number;
  library?: { run: number; regressions: number };
}

export interface Watch {
  id: string;
  app: string | null;
  commit: string;
  files: string[];
  proof: { passed?: boolean; why?: string };
  started_at: string | null;
  until_at: string | null;
  sessions_needed: number;
  sessions_seen: number;
  status: "watching" | "kept" | "reverted" | "undone" | "revert_failed" | string;
  reason: string | null;
}

export interface ReplayView {
  cases: ReplayCase[];
  by_source: Record<string, number>;
  lessons: { id: string; statement: string; rung: string; replay: ReplayResult }[];
  watches: Watch[];
  heals: { signature: string; apps: number; files: string[]; why: string }[];
}

export const CASE_SOURCE_SAID: Record<string, string> = {
  review: "Review findings",
  incident: "Runtime errors",
  statement: "Expected behaviour",
};

export const WATCH_SAID: Record<string, string> = {
  watching: "Watching",
  kept: "Kept",
  reverted: "Undone by the watch",
  undone: "Undone by the owner",
  revert_failed: "Could not be undone",
};

// ── Phase 5: kinds of app, staged releases, code merges, experiments ───────

export interface MapCell {
  type: string;
  domain: string;
  apps: number;
  lessons: number;
}

export interface KnowledgeMap {
  cells: MapCell[];
  types: string[];
  domains: string[];
  apps: number;
  platform_lessons: number;
  taxonomy: {
    proposed: { kind: string; value: string; label: string; from: number }[];
    approved: Record<string, number>;
  };
}

export interface CellDetail {
  type: string;
  domain: string;
  said: string;
  apps: number;
  orgs: number;
  lessons: Record<string, { lesson: string; statement: string; rung: string }[]>;
  platform_lessons: number;
  questions: { lesson: string; text: string; kind: string }[];
  users: { value: string; apps: number }[];
  references: ReferencePattern[];
  curve: { n: number; rounds: number; at: string | null }[];
  curve_said: string;
  app_list: { project_id: string; app: string | null; confirmed: boolean }[];
}

export interface ReferencePattern {
  key: string;
  type: string;
  domain: string | null;
  component: string;
  title: string;
  fragment: Record<string, unknown>;
  orgs: number;
  apps: number;
  uses: number;
  accepted_rate: number | null;
}

export interface StageCall {
  id: string;
  at: string | null;
  stage: string;
  decision: string;
  reasons: string;
  checked: { item: string; passed: boolean; detail?: string }[];
  relied_on: Record<string, unknown>;
  release: number | null;
  by: string | null;
  sent_to_owner: boolean;
  why_sent: string | null;
}

export interface RolloutView {
  staged: (Release & { stable: number; share: number; orgs: number }) | null;
  stable: number;
  stages: StageCall[];
  code: StageCall[];
}

export const STAGE_SAID: Record<string, string> = {
  canary: "Canary: your test organisations and a few new builds",
  orgs: "A tenth of organisations",
  all: "Everyone",
  rolled_back: "Rolled back",
  code_merge: "Merge",
  deploy_canary: "Deployed to canary",
  deploy_all: "Deployed to everyone",
};

export interface Experiment {
  id: string;
  setting: string;
  arms: { name: string; value: string }[];
  share: number;
  measure: "repairs" | "failed" | "cost";
  budget_usd: number;
  spent_usd: number;
  min_runs: number;
  status: "running" | "won" | "no_winner" | "stopped";
  result: { arms?: Record<string, { builds: number; repairs: number; failed: number; cost: number }>; winner?: string | null; why?: string };
  started_at: string | null;
  ended_at: string | null;
}

export const EXPERIMENT_SAID: Record<Experiment["status"], string> = {
  running: "Running",
  won: "Kept the better arm",
  no_winner: "No clear winner",
  stopped: "Stopped",
};

export interface LearnedAskRow {
  lesson: string;
  need: string | null;
  text: string;
  why?: string;
  scope?: { level?: string };
}

export interface AppLessonsUsed {
  release: number | null;
  app: string;
  name: string;
  profile: Record<"type" | "domain" | "users" | "traits", string[]>;
  profile_said: string;
  confirmed: boolean;
  low_confidence: boolean;
  by_scope: Record<string, number>;
  references: ReferencePattern[];
  questions: LearnedAskRow[];
  defaults: LearnedAskRow[];
  settled: LearnedAskRow[];
  lessons: {
    lesson: string;
    statement: string;
    scope: { level?: string };
    rung: string;
    carrier: string;
    for: string[] | string | null;
    off: boolean;
    handed_to: string[];
  }[];
  agents: { agent: string; release: number | null; at: string | null; lessons: { id: string; statement: string | null }[] }[];
  without_guidance: boolean;
}

export const words = (v: string) => v.replace(/_/g, " ");
