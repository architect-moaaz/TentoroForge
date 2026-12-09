import { describe, it, expect } from "vitest";
import { SKILL_TEMPLATE, draftProblems, emptyDraft } from "@/lib/skills";

describe("draftProblems", () => {
  const good = { ...emptyDraft(), name: "Brand voice", description: "Whenever customer copy is written.", category: "content",
    body: "- Write headlines in sentence case.\n- Never use exclamation marks.\n- Keep sentences short and plain, and say what the button does." };
  it("accepts a complete draft", () => expect(draftProblems(good)).toEqual({}));
  it("says what is missing from an empty one", () => {
    expect(Object.keys(draftProblems(emptyDraft())).sort()).toEqual(["body", "category", "description", "name"]);
  });
  it("refuses the template left as it is", () => {
    expect(draftProblems({ ...good, body: SKILL_TEMPLATE }).body).toMatch(/still the template/);
    expect(draftProblems({ ...good, body: SKILL_TEMPLATE + "\n- Our own rule: use plain words." }).body).toBeUndefined();
  });
  it("counts a name of symbols only as no name", () => expect(draftProblems({ ...good, name: "!!!" }).name).toBeTruthy());
  it("limits length", () => expect(draftProblems({ ...good, description: "x".repeat(501) }).description).toMatch(/Too long/));
});
