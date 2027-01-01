/** Skills — the wire shapes of /api/orgs/{id}/skills and /api/projects/{id}/skills. */

export interface Skill {
  ref: string;
  slug: string;
  /** "feature": the guidance of a feature skill this app took in (see lib/featureSkills). */
  source: "library" | "org" | "feature";
  name: string;
  summary: string;
  description: string;
  category: string;
  category_name: string;
  tags: string[];
  author: string;
  license: string;
  source_url: string;
  source_ref: string;
  size: number;
  files: string[];
  /** GitHub stars of the repository it came from (0 = unknown). */
  stars?: number;
  /** The build stages that read it, in words (what each one writes). Empty: only Smith applies it. */
  applies_to?: string[];
  /** Where it came from: the platform's library, a GitHub import, written by a person in the organisation, or a feature skill. */
  origin?: "library" | "github" | "created" | "feature";
  /** The viewer may change or remove it. */
  can_edit?: boolean;
  /** Its stages were picked by hand (not left to the platform). */
  agents_chosen?: boolean;
  agents?: string[];
  updated_at?: string;
  on_for_org: boolean;
  apps_using?: number | null;
  body?: string;
  /** Skills already in use here that say the same kind of thing as this one (it cannot be added alongside them). */
  clashes?: ClashRef[];
}

/** A skill that overlaps another, and why, in words. */
export interface ClashRef { ref: string; name: string; why: string }

export interface SkillCategory { key: string; name: string; count: number }

export interface SkillCatalogue {
  skills: Skill[];
  categories: SkillCategory[];
  max_in_use: number;
  can_manage: boolean;
  /** Any member may write a custom skill. */
  can_create?: boolean;
}

/** A skill held back because it overlaps one that has priority. */
export interface HeldSkill { skill: Skill; because: ClashRef }

export interface ActiveSkill { skill: Skill; via: string; by: string; at: string }

export interface SkillOffer { skill: Skill; by: string; note: string; at: string }

export interface AppStatus { id: string; short_id: string; name: string; status: "on" | "offered" | "off"; via: string }

export interface ApplyResult { id: string; name: string; result: "offered" | "on" | "already" | "full" | "clash" | "error"; note: string }
export interface ApplyOutcome { results: ApplyResult[]; offered: number; switched_on: number; skipped: number }

export interface ProjectSkills {
  offers?: SkillOffer[];
  in_use: ActiveSkill[];
  catalogue: Skill[];
  categories: SkillCategory[];
  gone: string[];
  /** In the app's list but not followed, because it overlaps a skill that is. The person removes one of the two. */
  held?: HeldSkill[];
  max_in_use: number;
}

/** Who switched a skill on, in words. */
export function viaLabel(via: string, onForOrg: boolean): string {
  if (onForOrg) return "All apps";
  if (via === "smith") return "Added by Smith";
  if (via === "feature") return "Came with a feature";
  return "This app";
}

/** Filter by free text (name, summary, tags, author) and category; empty query keeps everything. */
export function filterSkills(skills: Skill[], query: string, category: string): Skill[] {
  const q = query.trim().toLowerCase();
  const words = q.split(/\s+/).filter(Boolean);
  return skills.filter((s) => {
    if (category && s.category !== category) return false;
    if (!words.length) return true;
    const hay = `${s.name} ${s.slug} ${s.summary} ${s.author} ${s.tags.join(" ")} ${s.category_name}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

/** 1234 → "1.2k", 31000 → "31k". */
export function compactStars(n: number): string {
  if (n < 1000) return String(n);
  const k = n / 1000;
  return `${k >= 10 ? Math.round(k) : Math.round(k * 10) / 10}k`;
}

export type SkillSort = "top" | "az";

/** "top": most GitHub stars first (unknown last), then A–Z; "az": by name. */
export function sortSkills(skills: Skill[], by: SkillSort): Skill[] {
  const copy = [...skills];
  copy.sort((a, b) =>
    by === "top"
      ? (b.stars ?? 0) - (a.stars ?? 0) || a.name.localeCompare(b.name)
      : a.name.localeCompare(b.name));
  return copy;
}

/** The GitHub address a skill came from, for a link; "" when it is not a github.com address. */
export function safeSourceUrl(url: string): string {
  try {
    const u = new URL(url);
    return u.protocol === "https:" && u.hostname === "github.com" ? u.toString() : "";
  } catch {
    return "";
  }
}

export function errorText(err: unknown, fallback: string): string {
  return err instanceof Error && err.message ? err.message : fallback;
}

/** What happened, in a sentence a person reads after choosing apps. */
export function applySummary(o: ApplyOutcome, mode: "ask" | "now"): string {
  const bits: string[] = [];
  if (o.offered) bits.push(`${o.offered} app${o.offered === 1 ? "" : "s"} will ask when opened`);
  if (o.switched_on) bits.push(`on in ${o.switched_on} app${o.switched_on === 1 ? "" : "s"}`);
  if (o.skipped) bits.push(`${o.skipped} skipped`);
  if (!bits.length) return mode === "ask" ? "Nothing to offer." : "Nothing changed.";
  const text = bits.join(" · ");
  return text.charAt(0).toUpperCase() + text.slice(1) + ".";
}

/** A custom skill is one the organisation wrote or imported (its own), not a built-in. */
export const isCustom = (s: Skill): boolean => s.source === "org";

/** The limits the server enforces, so the form can say so before a save is refused. */
export const LIMITS = {
  name: { min: 3, max: 80 },
  description: { min: 10, max: 500 },
  body: { min: 80, max: 40_000 },
} as const;

export interface SkillDraft {
  name: string;
  description: string;
  body: string;
  category: string;
  /** null: the platform decides which stages follow it. A list (even empty): chosen by hand. */
  agents: string[] | null;
}

export interface SkillPreview {
  category: string | null;
  category_name: string;
  suggested: boolean;
  why: string;
  agents: string[];
  applies_to: string[];
  routed_by: string;
  /** Existing skills this draft covers the same ground as. */
  similar?: ClashRef[];
}

export interface SkillStage { key: string; label: string }

export const emptyDraft = (): SkillDraft => ({ name: "", description: "", body: "", category: "", agents: null });

/** What is wrong with a draft, per field, in words ("" fields are fine). Mirrors the server's checks. */
export function draftProblems(d: SkillDraft): Partial<Record<"name" | "description" | "body" | "category", string>> {
  const out: Partial<Record<"name" | "description" | "body" | "category", string>> = {};
  const name = d.name.replace(/\s+/g, " ").trim();
  if (name.length < LIMITS.name.min || !/[\p{L}\p{N}]/u.test(name)) out.name = `Give the skill a name of at least ${LIMITS.name.min} characters.`;
  else if (name.length > LIMITS.name.max) out.name = `The name is too long: ${LIMITS.name.max} characters at most.`;
  const desc = d.description.replace(/\s+/g, " ").trim();
  if (desc.length < LIMITS.description.min) out.description = "Say when this skill should be used, in a sentence.";
  else if (desc.length > LIMITS.description.max) out.description = `Too long: ${LIMITS.description.max} characters at most. Put the detail in the instructions.`;
  const body = d.body.trim();
  if (body === SKILL_TEMPLATE.trim()) out.body = "That is still the template. Replace it with your own rules.";
  else if (body.length < LIMITS.body.min) out.body = `Write at least ${LIMITS.body.min} characters: what to do, and what to avoid.`;
  else if (body.length > LIMITS.body.max) out.body = `Too long: ${LIMITS.body.max.toLocaleString()} characters at most. Split it into two skills.`;
  if (!d.category) out.category = "Choose what kind of work this skill is about.";
  return out;
}

/** A starting point for the instructions. */
export const SKILL_TEMPLATE = `## When this applies
Describe the situations where this skill should guide the work.

## What to do
- First rule, written as an instruction ("Write headlines in sentence case.")
- Second rule

## What to avoid
- Something the AI should never do here

## Example
Good: …
Not good: …
`;

/** "3 days ago" from an ISO time; "" when unknown. */
export function timeAgo(iso?: string, now: number = Date.now()): string {
  if (!iso) return "";
  const t = Date.parse(iso.endsWith("Z") || /[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(t)) return "";
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return "just now";
  const units: [number, string][] = [[60, "minute"], [3600, "hour"], [86400, "day"], [2_592_000, "month"], [31_536_000, "year"]];
  let label = "minute", div = 60;
  for (const [limit, name] of units) { if (s >= limit) { label = name; div = limit; } }
  const n = Math.floor(s / div);
  return `${n} ${label}${n === 1 ? "" : "s"} ago`;
}
