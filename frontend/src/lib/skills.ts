/** Skills — the wire shapes of /api/orgs/{id}/skills and /api/projects/{id}/skills. */

export interface Skill {
  ref: string;
  slug: string;
  source: "library" | "org";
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
  on_for_org: boolean;
  apps_using?: number | null;
  body?: string;
}

export interface SkillCategory { key: string; name: string; count: number }

export interface SkillCatalogue {
  skills: Skill[];
  categories: SkillCategory[];
  max_in_use: number;
  can_manage: boolean;
}

export interface ActiveSkill { skill: Skill; via: string; by: string; at: string }

export interface SkillOffer { skill: Skill; by: string; note: string; at: string }

export interface AppStatus { id: string; short_id: string; name: string; status: "on" | "offered" | "off"; via: string }

export interface ApplyResult { id: string; name: string; result: "offered" | "on" | "already" | "full" | "error"; note: string }
export interface ApplyOutcome { results: ApplyResult[]; offered: number; switched_on: number; skipped: number }

export interface ProjectSkills {
  offers?: SkillOffer[];
  in_use: ActiveSkill[];
  catalogue: Skill[];
  categories: SkillCategory[];
  gone: string[];
  max_in_use: number;
}

/** Who switched a skill on, in words. */
export function viaLabel(via: string, onForOrg: boolean): string {
  if (onForOrg) return "All apps";
  if (via === "smith") return "Added by Smith";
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
