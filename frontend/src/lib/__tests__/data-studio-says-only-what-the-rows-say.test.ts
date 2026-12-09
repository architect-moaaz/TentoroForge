// Data Studio says each answer in one sentence, worked out from its rows — so it
// can only say what the rows say: who leads, a shared lead, a level field, a run
// over time, a single figure, nothing at all.
import { describe, expect, it } from "vitest";
import { ago, sayText, type Column } from "@/lib/data-studio";

const dim: Column = { key: "d", label: "Carrier", kind: "text", role: "dimension" };
const count: Column = { key: "m", label: "Number of claims", kind: "number", role: "measure" };
const q = (aggregation = "count") => ({ measures: [{ aggregation }] });

describe("an answer in one sentence", () => {
  it("names the leader and its share of the whole when the figures add up", () => {
    const s = sayText({ chart: "bar", columns: [dim, count], rows: [["Atlas", 30], ["Kestrel", 10]], query: q() });
    expect(s).toBe("Atlas leads with 30, 75% of the 40 in all.");
  });

  it("says a shared lead as shared, never as one winner", () => {
    const s = sayText({ chart: "bar", columns: [dim, count], rows: [["Open", 56], ["Paid", 56], ["Rejected", 19]], query: q() });
    expect(s).toBe("Open and Paid share the lead with 56 each, of the 131 in all.");
  });

  it("says a level field plainly", () => {
    const s = sayText({ chart: "bar", columns: [dim, count], rows: [["A", 1], ["B", 1]], query: q() });
    expect(s).toBe("Each carrier has 1.");
  });

  it("never adds up averages", () => {
    const avg: Column = { ...count, label: "Average payout" };
    const s = sayText({ chart: "bar", columns: [dim, avg], rows: [["Atlas", 900], ["Kestrel", 300]], query: q("avg") });
    expect(s).toBe("Atlas is highest at 900; Kestrel is lowest at 300.");
  });

  it("tells a run over time by its ends, and its peak when the peak is between them", () => {
    const month: Column = { key: "d", label: "Filed on", kind: "date", role: "dimension", bucket: "month" };
    const s = sayText({ chart: "line", columns: [month, count], rows: [["Jan", 4], ["Feb", 9], ["Mar", 6]], query: q() });
    expect(s).toBe("Number of claims went from 4 in Jan to 6 in Mar. The highest was 9 in Feb.");
    const flat = sayText({ chart: "line", columns: [month, count], rows: [["Jan", 1], ["Mar", 1]], query: q() });
    expect(flat).toBe("Number of claims was 1 in Jan and again in Mar.");
  });

  it("gives a single figure as itself, and nothing as nothing", () => {
    expect(sayText({ chart: "number", columns: [count], rows: [[180]], query: q() })).toBe("Number of claims: 180.");
    expect(sayText({ chart: "bar", columns: [dim, count], rows: [], query: q() })).toBe("Nothing matches.");
  });
});

describe("how long ago", () => {
  it("reads a server time without a zone as UTC", () => {
    const tenMinutesAgo = new Date(Date.now() - 10 * 60000).toISOString().replace("Z", "");
    expect(ago(tenMinutesAgo)).toBe("10 min ago");
  });
});
