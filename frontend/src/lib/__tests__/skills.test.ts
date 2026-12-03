import { describe, it, expect } from "vitest";
import { filterSkills, safeSourceUrl, viaLabel, type Skill } from "@/lib/skills";

const mk = (o: Partial<Skill>): Skill => ({
  ref: "library:x", slug: "x", source: "library", name: "X", summary: "", description: "", category: "seo",
  category_name: "SEO", tags: [], author: "", license: "MIT", source_url: "", source_ref: "", size: 1, files: [],
  on_for_org: false, ...o,
});

describe("skills helpers", () => {
  const list = [mk({ slug: "a", name: "SEO Audit", tags: ["search"] }), mk({ slug: "b", name: "Copywriting", category: "content", category_name: "Content", summary: "words that sell" })];
  it("filters by every word, any field, case-insensitively", () => {
    expect(filterSkills(list, "seo", "").map((s) => s.slug)).toEqual(["a"]);
    expect(filterSkills(list, "WORDS sell", "").map((s) => s.slug)).toEqual(["b"]);
    expect(filterSkills(list, "search audit", "").map((s) => s.slug)).toEqual(["a"]);
    expect(filterSkills(list, "zzz", "")).toEqual([]);
    expect(filterSkills(list, "  ", "")).toHaveLength(2);
  });
  it("filters by category", () => {
    expect(filterSkills(list, "", "content").map((s) => s.slug)).toEqual(["b"]);
  });
  it("links only to https github.com", () => {
    expect(safeSourceUrl("https://github.com/a/b")).toContain("github.com/a/b");
    for (const bad of ["javascript:alert(1)", "http://github.com/a", "https://github.com.evil.com/a", "", "not a url"]) {
      expect(safeSourceUrl(bad)).toBe("");
    }
  });
  it("says who turned a skill on", () => {
    expect(viaLabel("app", true)).toBe("All apps");
    expect(viaLabel("smith", false)).toBe("Added by Smith");
    expect(viaLabel("app", false)).toBe("This app");
  });
});
