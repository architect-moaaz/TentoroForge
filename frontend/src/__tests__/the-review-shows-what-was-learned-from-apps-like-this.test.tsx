/**
 * The review before a build shows what Forge took the app to be, with a way to
 * correct it, and the questions learned from apps like it, each with "Add this".
 * A need the requirements already cover is shown as settled, not asked.
 */
import { describe, it, expect, vi, afterEach } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";

const posted: { url: string; body: unknown }[] = [];
vi.mock("@/lib/api", () => ({
  authFetch: vi.fn(async (url: string, init?: RequestInit) => {
    posted.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
    return new Response("{}", { status: 200 });
  }),
}));

import { GateLearning, type GateLearningView } from "@/components/smith/GateLearning";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const VIEW: GateLearningView = {
  profile: { type: ["recruitment"], domain: ["healthcare"], users: ["staff"], traits: [] },
  profile_said: "Hiring and applications for healthcare, used by staff",
  confirmed: false,
  low_confidence: false,
  questions: [{ lesson: "L-0001", need: "export", text: "Should people be able to export lists to a spreadsheet?",
                add: "Every list can be exported to a spreadsheet with the filters applied." }],
  defaults: [],
  settled: [{ lesson: "L-0002", need: "reminders", text: "Should people get reminders?" }],
  release: 4,
  without_guidance: false,
};

let roots: Root[] = [];
function mount(view: GateLearningView, onAdd = vi.fn(), onChanged = vi.fn()) {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  roots.push(root);
  act(() => root.render(<GateLearning projectId="p1" view={view} onAdd={onAdd} onChanged={onChanged} />));
  const button = (name: string) => [...el.querySelectorAll("button")].find((b) => b.textContent?.includes(name))!;
  return { el, text: () => el.textContent ?? "", button, onAdd, onChanged };
}

afterEach(() => {
  roots.forEach((r) => act(() => r.unmount()));
  roots = [];
  posted.length = 0;
});

describe("what was learned, at the review", () => {
  it("says what kind of app Forge took this to be, and what is already settled", () => {
    const v = mount(VIEW);
    expect(v.text()).toContain("Forge reads this as Hiring and applications for healthcare, used by staff");
    expect(v.text()).toContain("Should people be able to export lists to a spreadsheet?");
    expect(v.text()).toContain("Already in your requirements: reminders");
    expect(v.text()).not.toContain("lessons ·"); // the lessons themselves are the super admin's
  });

  it("adds a learned need as the person's own ask, once", () => {
    const v = mount(VIEW);
    act(() => v.button("Add this").click());
    expect(v.onAdd).toHaveBeenCalledWith("Every list can be exported to a spreadsheet with the filters applied.");
    expect(v.button("Asked").disabled).toBe(true);
  });

  it("sends the person's correction of what the app is", async () => {
    const v = mount(VIEW);
    act(() => v.button("Correct").click());
    const domain = v.el.querySelector<HTMLInputElement>('input[aria-label="Industry"]')!;
    act(() => {
      const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!;
      set.call(domain, "logistics, healthcare");
      domain.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await act(async () => v.button("Save").click());
    expect(posted[0].url).toContain("/api/projects/p1/profile");
    expect(posted[0].body).toMatchObject({ type: ["recruitment"], domain: ["logistics", "healthcare"] });
    expect(v.onChanged).toHaveBeenCalled();
  });

  it("says when it is unsure, or when nothing learned applies", () => {
    expect(mount({ ...VIEW, low_confidence: true }).text()).toContain("not sure what kind of app this is");
    expect(mount({ ...VIEW, without_guidance: true }).text()).toContain("Built without learned guidance");
  });
});
