/**
 * While the server walks the journeys, the review window shows the browser as pictures in a row.
 * The address arrives as a `review` event with phase "live"; it is not a phase of its own, it ends
 * with the walk, and it never outlives the run.
 */
import { describe, expect, it } from "vitest";

import { reduce, finalizeReview, foldLive, type BlueprintRun } from "@/hooks/useBlueprintRun";

const EMPTY: BlueprintRun = {
  messages: [], thoughts: [], events: [], nodes: [], nodesDone: 0,
  nodesTotal: 0, callsDone: 0, alreadyComplete: [], awaitingApproval: false,
  unbuilt: [], forecast: null, usage: null, status: "running", error: null,
  review: null,
};

const started = () => reduce(EMPTY, "review", { phase: "start" });

describe("the live picture of the browser", () => {
  it("comes up with the walk and keeps the window open", () => {
    const s = reduce(started(), "review", { phase: "live", view: "/api/live-view/abc" });
    expect(s.review?.live).toMatch(/\/api\/live-view\/abc$/);
    expect(s.review?.live?.startsWith("http")).toBe(true);
    expect(s.review?.active).toBe(true);
    expect(s.review?.phase).toBe("start");          // not a phase of its own
  });

  it("goes when the walk ends", () => {
    const up = reduce(started(), "review", { phase: "live", view: "/api/live-view/abc" });
    const s = reduce(up, "review", { phase: "live_ended" });
    expect(s.review?.live).toBeUndefined();
    expect(s.review?.active).toBe(true);
  });

  it("goes when the review is done", () => {
    const up = reduce(started(), "review", { phase: "live", view: "/api/live-view/abc" });
    const s = reduce(up, "review", { phase: "done", skipped: false, converged: true });
    expect(s.review?.live).toBeUndefined();
  });

  it("goes when the run ends and the stream dropped before it said so", () => {
    const up = reduce(started(), "review", { phase: "live", view: "/api/live-view/abc" });
    const s = reduce(up, "done", { report: {} });
    expect(s.review?.live).toBeUndefined();
    expect(finalizeReview(up.review)?.live).toBeUndefined();
  });

  it("an event with no address shows nothing", () => {
    const s = reduce(started(), "review", { phase: "live" });
    expect(s.review?.live).toBeUndefined();
  });
});

describe("the live picture after a reload", () => {
  it("is put back from the run's snapshot, and the window opens for it", () => {
    const s = foldLive(EMPTY, "/api/live-view/abc");
    expect(s.review?.live).toMatch(/\/api\/live-view\/abc$/);
    expect(s.review?.active).toBe(true);
  });

  it("is left alone when it is already showing", () => {
    const up = foldLive(EMPTY, "/api/live-view/abc");
    expect(foldLive(up, "/api/live-view/abc")).toBe(up);
  });

  it("is taken away when the server no longer has one", () => {
    const up = foldLive(EMPTY, "/api/live-view/abc");
    expect(foldLive(up, undefined).review?.live).toBeUndefined();
  });

  it("does nothing when there was none and there is none", () => {
    expect(foldLive(EMPTY, undefined)).toBe(EMPTY);
  });
});
