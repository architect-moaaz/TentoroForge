import { describe, expect, it } from "vitest";
import { namesApart } from "../data-studio";

// Two boards drafted a minute apart were both "Customer Reviewer / Approver Board", and the key form,
// Health and "Add it to" showed two identical lines (forge-v3, 2026-12-23).
describe("namesApart", () => {
  it("leaves a name used once as it is", () => {
    const items = [{ id: "a", name: "Sales", created_at: "2026-12-09T09:19:48Z" }, { id: "b", name: "People", created_at: null }];
    const name = namesApart(items);
    expect(items.map(name)).toEqual(["Sales", "People"]);
  });

  it("says when each same-named item was made, so no two lines read the same", () => {
    const items = [
      { id: "a", name: "Customer Reviewer / Approver Board", created_at: "2026-12-09T09:19:48Z" },
      { id: "b", name: "customer reviewer / approver board ", created_at: "2026-12-09T09:20:40Z" },
      { id: "c", name: "Customer Reviewer / Approver Board", created_at: "2026-12-09T09:20:40Z" },
    ];
    const name = namesApart(items);
    const shown = items.map(name);
    expect(new Set(shown).size).toBe(3);
    for (const s of shown) expect(s).toContain("· made ");
  });

  it("numbers them when nothing says when they were made", () => {
    const items = [{ id: "a", name: "Board" }, { id: "b", name: "Board" }];
    const shown = items.map(namesApart(items));
    expect(new Set(shown).size).toBe(2);
  });
});
