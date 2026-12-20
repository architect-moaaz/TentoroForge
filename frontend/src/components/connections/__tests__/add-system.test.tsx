/**
 * Add any other system: the link is read, what Forge found is shown to check (how it signs in, what it asks for,
 * the harmless test call, each action with whether it changes something), the actions matching what was said are
 * ticked already, and saving sends only the ticked ones — then the parent connects the new system.
 */
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import React from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;

const calls: [string, string, any][] = [];
let refuse = "";

const DRAFT = {
  id: "d1", connectorId: "custom-acme-crm-abc123", from: "openapi",
  problems: ["The documentation does not say the service's address. Enter it before connecting."],
  signIn: { kind: "bearer", words: "An API token pasted when connecting.", scopes: [] },
  test: { method: "GET", path: "/me" },
  data: {
    id: "custom-acme-crm-abc123", name: "Acme CRM", does: "Acme keeps your customers.", base_url: "https://api.acme.example/v1",
    fields: [{ name: "api_token", label: "API token", secret: true, required: true }],
    test: { method: "GET", path: "/me" },
    actions: [
      { id: "createcontact", name: "Add a contact", does: "Adds one.", writes: true, method: "POST", path: "/contacts",
        inputs: [{ name: "email", label: "Email", type: "email", required: true }, { name: "firstname", label: "First name", type: "text", required: false }],
        outputs: [["id", "id"]], suggested: true },
      { id: "listcontacts", name: "List contacts", does: "", writes: false, method: "GET", path: "/contacts", inputs: [], outputs: [], suggested: false },
    ],
  },
};

vi.mock("@/lib/api", () => ({
  api: {
    post: async (path: string, body?: any) => {
      calls.push(["POST", path, body]);
      if (refuse) throw new Error(refuse);
      if (path.endsWith("/propose")) return DRAFT;
      return { id: "row1", connectorId: DRAFT.connectorId };
    },
    get: async () => ({ connectors: [] }),
    delete: async () => undefined,
  },
}));

import { AddSystemDialog } from "../AddSystemDialog";

let root: Root;
let host: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const q = (sel: string) => document.body.querySelector(sel) as HTMLElement | null;

function type(el: HTMLInputElement | HTMLTextAreaElement, value: string) {
  const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, "value")!.set!.call(el, value);
  el.dispatchEvent(new Event("input", { bubbles: true }));
}
const button = (text: string) => [...document.body.querySelectorAll("button")].find((b) => b.textContent?.includes(text)) as HTMLButtonElement;

async function render(onSaved = vi.fn()) {
  host = document.createElement("div");
  document.body.appendChild(host);
  root = createRoot(host);
  await act(async () => {
    root.render(<QueryClientProvider client={new QueryClient({ defaultOptions: { mutations: { retry: false } } })}>
      <AddSystemDialog orgId="org1" onClose={() => {}} onSaved={onSaved} />
    </QueryClientProvider>);
  });
  await flush();
  return onSaved;
}

beforeEach(() => { calls.length = 0; refuse = ""; });
afterEach(() => { act(() => root.unmount()); host.remove(); });

describe("Add any other system", () => {
  it("reads the link, shows what it found, and saves only the ticked actions", async () => {
    const onSaved = await render();
    type(q("[data-docs-url]") as HTMLInputElement, "https://docs.acme.example/openapi.json");
    type(q("[data-wanted]") as HTMLTextAreaElement, "add contacts");
    await flush();
    await act(async () => { button("Read it").click(); });
    await flush();
    expect(calls[0]).toEqual(["POST", "/api/orgs/org1/connectors/propose", { docsUrl: "https://docs.acme.example/openapi.json", wanted: "add contacts" }]);

    expect(q("[data-review]")).toBeTruthy();
    expect(q("[data-problems]")?.textContent).toContain("service's address");
    expect(q("[data-sign-in]")?.textContent).toContain("API token");
    expect(q("[data-test-call]")?.textContent).toContain("GET /me");
    const make = q('[data-action="createcontact"]')!;
    expect(make.querySelector("[data-writes]")?.textContent).toBe("Changes something");
    expect(make.textContent).toContain("First name (optional)");
    expect((make.querySelector("input[type=checkbox]") as HTMLInputElement).checked).toBe(true);
    expect((q('[data-action="listcontacts"] input[type=checkbox]') as HTMLInputElement).checked).toBe(false);

    await act(async () => { button("Save and connect").click(); });
    await flush();
    const [, path, body] = calls[1];
    expect(path).toBe("/api/orgs/org1/connectors");
    expect(body.draftId).toBe("d1");
    expect(body.actions).toEqual(["createcontact"]);
    expect(body.data.name).toBe("Acme CRM");
    expect(onSaved).toHaveBeenCalledWith("custom-acme-crm-abc123");
  });

  it("says why a link could not be read, and saves nothing with nothing ticked", async () => {
    await render();
    type(q("[data-docs-url]") as HTMLInputElement, "https://intranet.local/docs");
    await flush();
    refuse = "intranet.local is not on the public internet, so it is not opened.";
    await act(async () => { button("Read it").click(); });
    await flush();
    expect(q("[role=alert]")?.textContent).toContain("not on the public internet");
    expect(q("[data-review]")).toBeNull();

    refuse = "";
    await act(async () => { button("Read it").click(); });
    await flush();
    await act(async () => { (q('[data-action="createcontact"] input[type=checkbox]') as HTMLInputElement).click(); });
    await flush();
    expect(button("Save and connect").disabled).toBe(true);
  });
});
