/**
 * Studio's header is blurred (backdrop-filter), and a blurred box becomes the frame of every `fixed`
 * thing inside it. The "Who can do what" dialog, opened from the header, was shut inside the header's
 * strip and cut off after one row (forge-v3, 2026-12-27). A Studio dialog is drawn on <body> instead,
 * wherever it is opened from, and still closes as before.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Dialog } from "@/components/data-studio/kit";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

let root: Root | null = null;
let host: HTMLElement;
afterEach(() => { if (root) act(() => root!.unmount()); root = null; host?.remove(); });

describe("a Studio dialog", () => {
  it("is drawn on the page, not inside the blurred header it was opened from", () => {
    host = document.createElement("div");
    document.body.appendChild(host);
    const onClose = vi.fn();
    act(() => {
      root = createRoot(host);
      root.render(
        <header className="sticky top-0 backdrop-blur">
          <Dialog title="Who can do what in Data Studio" onClose={onClose}><p>Make reports, boards and feeds</p></Dialog>
        </header>,
      );
    });
    const dialog = document.querySelector('[role="dialog"]')!;
    expect(dialog.textContent).toContain("Make reports, boards and feeds");
    expect(host.querySelector("header")!.contains(dialog)).toBe(false);
    expect(dialog.parentElement!.parentElement).toBe(document.body);

    act(() => { window.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" })); });
    expect(onClose).toHaveBeenCalledTimes(1);

    act(() => root!.unmount()); root = null;
    expect(document.querySelector('[role="dialog"]')).toBeNull();
  });
});
