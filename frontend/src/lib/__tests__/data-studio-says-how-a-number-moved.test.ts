// A number that was compared says how it moved — from the columns the engine added beside it, in words, and
// never by guessing: no earlier figure is said as exactly that, a target is a target, a percentage is signed.
import { describe, expect, it } from "vitest";
import { comparison, sayText, type Column } from "@/lib/data-studio";
import { consistent, type Query } from "@/components/data-studio/ReportBuilder";

const m: Column = { key: "m1", label: "Number of claim records", kind: "number", role: "measure" };
const prev: Column = { key: "m1__prev", label: "Number of claim records (the month before)", kind: "number", role: "compare" };
const chg: Column = { key: "m1__change", label: "Number of claim records: change", kind: "percent", role: "compare" };
const q = { measures: [{ aggregation: "count" }] };

describe("how a number moved", () => {
  it("says an increase with its sign, and what it was set against", () => {
    const s = sayText({ chart: "number", columns: [m, prev, chg], rows: [[150, 120, 25]], query: q });
    expect(s).toBe("Number of claim records: 150, +25% against the month before.");
  });
  it("says a fall without a plus sign", () => {
    expect(sayText({ chart: "number", columns: [m, prev, chg], rows: [[141, 143, -1.4]], query: q }))
      .toBe("Number of claim records: 141, -1.4% against the month before.");
  });
  it("says there is nothing to set it against rather than inventing a figure", () => {
    expect(sayText({ chart: "number", columns: [m, prev, chg], rows: [[5, 0, null]], query: q }))
      .toBe("Number of claim records: 5, no earlier figure against the month before.");
  });
  it("says a target as a target", () => {
    const target: Column = { key: "m1__target", label: "Target", kind: "number", role: "compare" };
    expect(sayText({ chart: "number", columns: [m, target, chg], rows: [[3, 5, -40]], query: q }))
      .toBe("Number of claim records: 3, -40% against the target.");
  });
  it("is silent when nothing was compared", () => {
    expect(sayText({ chart: "number", columns: [m], rows: [[7]], query: q })).toBe("Number of claim records: 7.");
    expect(comparison([m], [7], "m1")).toBeNull();
  });
  it("ignores a comparison that belongs to another value", () => {
    expect(comparison([m, prev, chg], [1, 2, 3], "other")).toBeNull();
  });
});

describe("a comparison the report no longer supports is dropped, never sent to be refused", () => {
  const base: Query = { from: { record: "a.b" }, measures: [{ key: "m1", aggregation: "count" }], dimensions: [], where: [],
    period: { field: "d", window: "last_month" }, compare: "previous_period" };
  it("keeps an earlier-period comparison while there is a period", () => expect(consistent(base).compare).toBe("previous_period"));
  it("drops it when the period goes", () => expect(consistent({ ...base, period: null }).compare).toBeNull());
  it("drops it when the report becomes a list of records", () => expect(consistent({ ...base, columns: ["x"] }).compare).toBeNull());
  it("keeps a target for one ungrouped number, with or without a period", () => {
    expect(consistent({ ...base, period: null, compare: { target: 5 } }).compare).toEqual({ target: 5 });
  });
  it("keeps a target beside one grouping (bars draw the target line), drops it at two or a second value", () => {
    expect(consistent({ ...base, compare: { target: 5 }, dimensions: [{ field: "s" }] }).compare).toEqual({ target: 5 });
    expect(consistent({ ...base, compare: { target: 5 }, dimensions: [{ field: "s" }, { field: "t" }] }).compare).toBeNull();
    expect(consistent({ ...base, compare: { target: 5 }, measures: [base.measures[0], { key: "m2", aggregation: "count" }] }).compare).toBeNull();
  });
  it("leaves a report with no comparison alone", () => {
    const plain = { ...base, compare: undefined };
    expect(consistent(plain)).toBe(plain);
  });
});

describe("comparing with how it was on a day (plan 2026-12-27 part 3)", () => {
  const q = { from: { record: "r" }, measures: [{ key: "n", aggregation: "count" }] } as Parameters<typeof consistent>[0];
  it("keeps it with no period and with groupings", () =>
    expect(consistent({ ...q, compare: { as_at: "2026-11-30" }, dimensions: [{ field: "s" }, { field: "t" }] }).compare).toEqual({ as_at: "2026-11-30" }));
  it("drops it for a list of records", () => expect(consistent({ ...q, compare: { as_at: "2026-11-30" }, columns: ["x"] }).compare).toBeNull());
});
