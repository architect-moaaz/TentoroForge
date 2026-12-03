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

export interface ProjectSkills {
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
