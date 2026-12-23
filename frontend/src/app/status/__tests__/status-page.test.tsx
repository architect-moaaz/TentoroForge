import { describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import type { StatusView } from "@/lib/status";

const days = (n: number, last: number | null) =>
  Array.from({ length: n }, (_, i) => ({ date: `2026-12-${String(i + 1).padStart(2, "0")}`, uptime: i === n - 1 ? last : null }));

const view: StatusView = {
  overall: "degraded", checked_at: 1766512800, since: 1766500000,
  components: [
    { id: "api", name: "Forge", state: "operational", uptime: 99.5, days: days(3, 99.5) },
    { id: "database", name: "Database", state: "down", uptime: 90, days: days(3, 90) },
  ],
  notices: [{ id: "n1", title: "Builds are slow to start", state: "investigating", at: "2026-12-23T10:00:00Z",
              resolved_at: null, updates: [{ at: "2026-12-23T10:00:00Z", state: "investigating", body: "Looking into it." }] }],
};

vi.mock("@/lib/api", () => ({ api: { get: vi.fn(async () => view) } }));

describe("the status page", () => {
  it("says the overall state, each part, its days and the notices", async () => {
    const { default: StatusPage } = await import("../page");
    const { container } = render(<StatusPage />);
    await waitFor(() => expect(screen.getByText("Some things are not working as they should")).toBeTruthy());
    expect(screen.getByText("Builds are slow to start")).toBeTruthy();
    expect(screen.getByText("Looking into it.")).toBeTruthy();
    expect(screen.getByText("Not working")).toBeTruthy();
    expect(container.querySelector('[data-status-part="database"] [role="img"]')?.getAttribute("aria-label"))
      .toBe("Database: 90.00% up over 3 days");
    expect(container.querySelectorAll('[data-status-part="api"] [role="img"] > span').length).toBe(3);
  });
});
