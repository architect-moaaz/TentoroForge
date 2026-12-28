/**
 * A click on a chart drills down any way: the report's saved drill path names where it goes next, the person can
 * break the clicked group down by any grouping offered, and the charts whose points are not plain groups — a
 * matrix's rows and cells, a filled-in country, a histogram's band — say the whole of what was clicked.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { PickBar, atOf } from "@/components/data-studio/Drill";
import { AnswerChart } from "@/components/data-studio/AnswerChart";
import type { Picked } from "@/components/data-studio/charts";
import { filterFor, nextOnPath, type Column, type DrillChoices, type MatrixData } from "@/lib/data-studio";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement;
afterEach(() => { if (root) act(() => root!.unmount()); root = null; host?.remove(); vi.unstubAllGlobals(); });
const draw = (el: React.ReactNode) => {
  host = document.createElement("div");
  document.body.appendChild(host);
  act(() => { root = createRoot(host); root.render(el); });
};
const flush = () => act(async () => { await new Promise((r) => setTimeout(r, 0)); });

const STATUS: Column = { key: "status", label: "Status", kind: "choice", role: "dimension", bucket: null };
const CARRIER: Column = { key: "carrierId", label: "Carrier", kind: "link", role: "dimension", bucket: null };
const YEAR: Column = { key: "dateFiled", label: "Date filed", kind: "date", role: "dimension", bucket: "year" };
const N: Column = { key: "n", label: "Claims", kind: "number", role: "measure" };
const CHOICES: DrillChoices = {
  by: [{ field: "status", label: "Status", kind: "choice" }, { field: "carrierId", label: "Carrier", kind: "link" },
       { field: "dateFiled", label: "Date filed", kind: "date" }],
  path: [{ field: "status", bucket: null, label: "Status" }, { field: "carrierId", bucket: null, label: "Carrier" }],
};

const g = (c: Column) => ({ field: c.key, bucket: c.bucket ?? null });

describe("the drill path", () => {
  it("goes to the level after the one clicked, and has nothing past its end", () => {
    expect(nextOnPath(CHOICES.path, [g(STATUS)])?.field).toBe("carrierId");
    expect(nextOnPath(CHOICES.path, [g(CARRIER)])).toBeNull();
    expect(nextOnPath(CHOICES.path, [g(YEAR)])?.field).toBe("status");          // off the path: its first level
    expect(nextOnPath(undefined, [g(STATUS)])).toBeNull();
  });
  it("counts every group a click names, so a matrix cell on the whole path has nothing past it", () => {
    expect(nextOnPath(CHOICES.path, [g(STATUS), g(CARRIER), g(YEAR)])).toBeNull();
  });
  it("goes down a date to a finer step of it", () => {
    const path = [{ field: "dateFiled", bucket: "year", label: "Date filed" }, { field: "dateFiled", bucket: "month", label: "Date filed" }];
    expect(nextOnPath(path, [g(YEAR)])?.bucket).toBe("month");
  });
});

describe("the bar under a click", () => {
  const picked: Picked = { column: STATUS, value: "Settled", row: ["Settled", 3] };

  it("names where the path goes and drills there", () => {
    const onDrill = vi.fn();
    draw(<PickBar picked={picked} columns={[STATUS, N]} choices={CHOICES} recordsOk onDrill={onDrill} onClose={() => {}} />);
    const down = Array.from(host.querySelectorAll("button")).find((b) => b.textContent?.includes("Drill down"))!;
    expect(down.textContent).toBe("Drill down to carrier");
    act(() => down.click());
    expect(onDrill).toHaveBeenCalledWith("down");
  });

  it("offers every other grouping to break it down by, a date by month", () => {
    const onDrill = vi.fn();
    draw(<PickBar picked={picked} columns={[STATUS, N]} choices={CHOICES} recordsOk onDrill={onDrill} onClose={() => {}} />);
    const select = host.querySelector<HTMLSelectElement>('select[aria-label="Break it down by"]')!;
    expect(Array.from(select.options).map((o) => o.value)).toEqual(["", "carrierId", "dateFiled"]);     // never the one clicked
    act(() => { select.value = "dateFiled"; select.dispatchEvent(new Event("change", { bubbles: true })); });
    expect(onDrill).toHaveBeenCalledWith("down", { field: "dateFiled", bucket: "month" });
  });

  it("offers nothing to pick from where the board shows its owner's numbers", () => {
    draw(<PickBar picked={picked} columns={[STATUS, N]} choices={{ ...CHOICES, by: [] }} recordsOk={false} onDrill={() => {}} onClose={() => {}} />);
    expect(host.querySelector("select")).toBeNull();
    expect(host.textContent).toContain("Drill down to carrier");
  });

  it("drills a plain group with no path only when it was given what to break it down by", () => {
    draw(<PickBar picked={picked} columns={[STATUS, N]} choices={{ by: [], path: [] }} recordsOk onDrill={() => {}} onClose={() => {}} />);
    expect(host.textContent).not.toContain("Drill down");
  });
});

describe("the charts whose points are not plain groups", () => {
  const matrix: MatrixData = {
    rows: [STATUS, CARRIER], across: YEAR, values: [N], heads: ["2026"], cut: false, heads_cut: false,
    lines: [
      { at: ["Settled"], level: 1, total: true, cells: [[3]], all: [3] },
      { at: ["Settled", "Maersk Line"], level: 2, total: false, cells: [[2]], all: [2] },
    ],
    grand: { cells: [[3]], all: [3] },
  };

  it("a matrix cell is its row groups and the column it sits under", () => {
    const onPick = vi.fn();
    draw(<AnswerChart chart="matrix" columns={[STATUS, CARRIER, YEAR, N]} rows={[["Settled", "Maersk Line", "2026", 2]]} matrix={matrix} onPick={onPick} />);
    const cell = Array.from(host.querySelectorAll("tbody tr")).find((tr) => tr.textContent?.includes("Maersk"))!.querySelector("td")!;
    act(() => cell.click());
    const p: Picked = onPick.mock.calls[0][0];
    expect(atOf(p)).toEqual([{ field: "status", value: "Settled" }, { field: "carrierId", value: "Maersk Line" }, { field: "dateFiled", value: "2026" }]);
    expect(p.deeper).toBe(false);
    // the bar names the whole cell, and goes down the cell's date (its year to its quarters), never back up the path
    act(() => root!.render(<PickBar picked={p} columns={[STATUS, CARRIER, YEAR, N]} choices={CHOICES} recordsOk onDrill={() => {}} onClose={() => {}} />));
    expect(host.textContent).toContain("Settled › Maersk Line › 2026");
    expect(host.textContent).toContain("Drill down");
    expect(host.textContent).not.toContain("Drill down to");
  });

  it("a matrix row's name is its row groups, with the next row grouping under it", () => {
    const onPick = vi.fn();
    draw(<AnswerChart chart="matrix" columns={[STATUS, CARRIER, YEAR, N]} rows={[["Settled", "Maersk Line", "2026", 2]]} matrix={matrix} onPick={onPick} />);
    const total = Array.from(host.querySelectorAll("tbody tr"))[0].querySelectorAll("td");
    act(() => (total[total.length - 1] as HTMLElement).click());               // the Settled subtotal
    const p: Picked = onPick.mock.calls[0][0];
    expect(atOf(p)).toEqual([{ field: "status", value: "Settled" }]);
    expect(p.deeper).toBe(true);
    const name = Array.from(host.querySelectorAll("tbody th button")).find((b) => b.textContent === "Maersk Line")!;
    act(() => (name as HTMLElement).click());
    expect(atOf(onPick.mock.calls[1][0])).toEqual([{ field: "status", value: "Settled" }, { field: "carrierId", value: "Maersk Line" }]);
  });

  it("a histogram's band is its range, and is not a board filter", () => {
    const band: Column = { key: "approvedPayoutAmount", label: "Approved payout amount", kind: "range", role: "dimension", bucket: null,
                           edges: [[0, 1000], [1000, 2000]] } as Column;
    const onPick = vi.fn();
    draw(<AnswerChart chart="histogram" columns={[band, N]} rows={[["0 to 1K", 1], ["1K to 2K", 1]]} onPick={onPick} />);
    act(() => (host.querySelectorAll("rect")[1] as unknown as HTMLElement).dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(atOf(onPick.mock.calls[0][0])).toEqual([{ field: "approvedPayoutAmount", range: [1000, 2000] }]);
    expect(filterFor(band, "1K to 2K")).toBeNull();
  });

  it("a filled-in country picks every way the data wrote it", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ regions: { US: "M0 0L1 1Z", FR: "M2 2L3 3Z" } }) })));
    const COUNTRY: Column = { key: "country", label: "Country", kind: "place", role: "dimension", bucket: null };
    const onPick = vi.fn();
    draw(<AnswerChart chart="regions" columns={[COUNTRY, N]} rows={[["US", 1], ["United States", 2]]} onPick={onPick}
      map={{ points: [{ code: "US", name: "United States", lat: 0, lng: 0, value: 3, values: ["US", "United States"] }], unplaced: [] }} />);
    await flush();
    const us = Array.from(host.querySelectorAll("path")).find((p) => p.getAttribute("d") === "M0 0L1 1Z")!;
    act(() => us.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(atOf(onPick.mock.calls[0][0])).toEqual([{ field: "country", values: ["US", "United States"] }]);
    const fr = Array.from(host.querySelectorAll("path")).find((p) => p.getAttribute("d") === "M2 2L3 3Z")!;
    act(() => fr.dispatchEvent(new MouseEvent("click", { bubbles: true })));
    expect(onPick).toHaveBeenCalledTimes(1);                                   // a country with no number is not a group
  });
});
