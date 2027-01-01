/**
 * App settings → Code & Git: an unconnected organisation is offered GitHub; a connected one links the app to a
 * repository; a linked app shows its last push, its pull request and its last error, pushes on demand, brings in
 * changes from GitHub with what came and what conflicts, and publishes a chosen commit.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

let status: any;
let github: any;
const calls: [string, string, unknown][] = [];
const started: unknown[] = [];

const linked = (over: any = {}) => ({
  repo: "acme/corner-shop", htmlUrl: "https://github.com/acme/corner-shop", defaultBranch: "main", forgeBranch: "forge",
  lastPushedSha: "abc1234def", lastPushedAt: "2027-01-01T10:00:00Z", lastImportedSha: null, lastImportedAt: null,
  prNumber: 4, prUrl: "https://github.com/acme/corner-shop/pull/4", lastError: null, lastErrorAt: null, conflicts: [],
  ...over,
});
const connected = { connected: true, kind: "token", account: "acme", accountType: "Organization", tokenHint: "1234",
  appAvailable: false, appCanVerify: false };

vi.mock("@/lib/api", () => ({
  api: {
    get: async (u: string) => {
      calls.push(["GET", u, null]);
      if (u.endsWith("/git/github")) return github;
      if (u.endsWith("/git/commits")) return { commits: [
        { sha: "c2".padEnd(40, "0"), short: "c200000", subject: "smith: v2", author: "Forge", date: "2027-01-01T10:00:00Z", actor: "smith", where: "forge" },
        { sha: "c1".padEnd(40, "0"), short: "c100000", subject: "Reword", author: "Pat", date: "2026-12-31T10:00:00Z", actor: "", where: "github" },
      ] };
      return status;
    },
    post: async (u: string, b: any) => {
      calls.push(["POST", u, b]);
      if (u.endsWith("/git/link")) { status = { ...status, link: linked({ repo: `acme/${b.create?.name ?? "x"}` }) }; return status; }
      if (u.endsWith("/git/push")) { status = { ...status, link: linked({ lastError: "Push: GitHub could not be reached." }) }; return { ...status, ok: false }; }
      if (u.endsWith("/git/pull")) {
        const conflicts = b?.takeTheirs?.length ? [] : [{ path: "app/src/lib/engine.ts", commit: "c1", subject: "Hand changes", author: "Pat" }];
        status = { ...status, link: linked({ conflicts }), keptByHand: ["app/src/app/page.tsx"] };
        return { ...status, result: { came: [{ path: "app/src/app/page.tsx", action: "changed", commit: "c1", author: "Pat" }], conflicts,
          commits: [{ sha: "c1", subject: "Reword", author: "Pat" }] } };
      }
      return {};
    },
    put: async (u: string, b: any) => { calls.push(["PUT", u, b]); github = connected; status = { ...status, connection: connected }; return github; },
    delete: async (u: string) => { calls.push(["DELETE", u, null]); return status; },
  },
}));
vi.mock("@/hooks/useDeployStream", () => ({
  useDeployStream: () => ({ events: [], status: "idle", start: (b?: unknown) => { started.push(b); }, reset: () => {} }),
}));

import { GitSection } from "../GitSection";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 12; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const click = async (el: Element | null | undefined) => { await act(async () => { (el as HTMLElement).click(); }); await flush(); };
const button = (text: string) => [...host.querySelectorAll("button")].find((b) => b.textContent?.includes(text));
const type = async (el: HTMLInputElement, value: string) => {
  await act(async () => {
    const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
    set.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
  });
};

beforeEach(() => {
  calls.length = 0; started.length = 0;
  github = { connected: false, appAvailable: false, appCanVerify: false };
  status = { orgId: "o1", connection: github, link: null, local: { head: "c2", waiting: 0 }, pushing: false, keptByHand: [] };
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
});
afterEach(() => { act(() => root.unmount()); host.remove(); });

const render = async () => {
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient()}><GitSection projectId="p1" /></QueryClientProvider>);
  });
  await flush();
};

describe("Code & Git in App settings", () => {
  it("offers to connect the organisation's GitHub with a token when it is not connected", async () => {
    await render();
    expect(host.querySelector("[data-github-connection='unset']")).not.toBeNull();
    expect(button("Install the GitHub App")).toBeUndefined();
    await type(host.querySelector("input[aria-label='GitHub token']") as HTMLInputElement, "github_pat_test_value_1234");
    await click(button("Connect with this token"));
    expect(calls.find((c) => c[0] === "PUT")).toEqual(["PUT", "/api/orgs/o1/git/github", { token: "github_pat_test_value_1234", account: "" }]);
  });

  it("links the app to a new repository", async () => {
    status = { ...status, connection: connected };
    await render();
    expect(host.textContent).toContain("personal access token ending 1234");
    await type(host.querySelector("input[aria-label='Repository name']") as HTMLInputElement, "corner-shop");
    await click(button("Make the repository and link it"));
    expect(calls.find((c) => c[0] === "POST")).toEqual(["POST", "/api/projects/p1/git/link",
      { create: { name: "corner-shop", private: true }, forgeBranch: "forge" }]);
    expect(host.querySelector("[data-git-status]")?.textContent).toContain("acme/corner-shop");
  });

  it("shows the pull request, pushes now and says the last error", async () => {
    status = { ...status, connection: connected, link: linked() };
    await render();
    expect((host.querySelector("[data-git-pr]") as HTMLAnchorElement).href).toBe("https://github.com/acme/corner-shop/pull/4");
    expect(host.textContent).toContain("abc1234");
    await click(button("Push now"));
    expect(host.querySelector("[data-git-error]")?.textContent).toContain("GitHub could not be reached");
  });

  it("brings in changes, lists them and settles a conflict", async () => {
    status = { ...status, connection: connected, link: linked() };
    await render();
    await click(button("Bring in changes from GitHub"));
    expect(host.querySelector("[data-git-result]")?.textContent).toContain("app/src/app/page.tsx");
    expect(host.querySelector("[data-git-conflicts]")?.textContent).toContain("app/src/lib/engine.ts");
    expect(host.querySelector("[data-git-kept]")?.textContent).toContain("1 file(s) kept");
    await click(button("Take GitHub"));
    expect(calls.filter((c) => c[1].endsWith("/git/pull")).at(-1)?.[2]).toEqual({ takeTheirs: ["app/src/lib/engine.ts"] });
    expect(host.querySelector("[data-git-conflicts]")).toBeNull();
  });

  it("publishes the chosen commit", async () => {
    status = { ...status, connection: connected, link: linked() };
    await render();
    const pick = host.querySelector("select[aria-label='Commit to publish']") as HTMLSelectElement;
    expect(pick.options.length).toBe(2);
    expect(pick.options[1].textContent).toContain("Reword");
    expect(pick.options[1].textContent).toContain("on GitHub");
    await act(async () => { pick.value = pick.options[1].value; pick.dispatchEvent(new Event("change", { bubbles: true })); });
    await click(button("Publish this commit"));
    expect(started).toEqual([{ environment: "test", commit: "c1".padEnd(40, "0") }]);
  });
});
