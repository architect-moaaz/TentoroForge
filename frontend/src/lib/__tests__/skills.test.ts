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

import { compactStars, sortSkills } from "@/lib/skills";

describe("stars", () => {
  it("compacts counts", () => {
    expect(compactStars(950)).toBe("950");
    expect(compactStars(1234)).toBe("1.2k");
    expect(compactStars(31000)).toBe("31k");
  });
  it("sorts top rated first, unknown last, ties by name", () => {
    const a = mk({ slug: "a", name: "Bravo", stars: 10 });
    const b = mk({ slug: "b", name: "Alpha", stars: 10 });
    const c = mk({ slug: "c", name: "Zed", stars: 500 });
    const d = mk({ slug: "d", name: "Aaa" });
    expect(sortSkills([a, b, c, d], "top").map((s) => s.slug)).toEqual(["c", "b", "a", "d"]);
    expect(sortSkills([a, b, c, d], "az").map((s) => s.slug)).toEqual(["d", "b", "a", "c"]);
  });
});
