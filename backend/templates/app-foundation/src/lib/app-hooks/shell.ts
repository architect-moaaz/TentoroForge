/**
 * THE APPLICATION'S SAY IN ITS SHELL: PARTS CLOSED TO A PERSON, AND NOTICES.
 *
 * Asked by the signed-in shell (`(dashboard)/layout.tsx`) each time it is
 * drawn for a person. This file is the APPLICATION'S, not the platform's: the
 * platform writes this default only where the application has none, and never
 * replaces it.
 *
 *   actor      the signed-in person ({ id, email, role })
 *   ask.lang   the interface language the person reads ("en", "ar", …)
 *
 * Answer null for nothing to say. Otherwise:
 *   closed    parts of the application closed to this person — a page whose
 *             address is `path` or under it shows `title` and `message`
 *             instead (`"/"` closes every page of the shell). Closing a page
 *             hides it; the application's own data and process doors
 *             (`access.ts`) are where what it does is refused.
 *   notices   cards shown above the page (what's new, a planned outage): each
 *             `id` is shown until the person dismisses it on that device.
 * Each text is one string (in `ask.lang`) or one per language —
 * `{ en: "…", ar: "…" }` — and the shell shows the one the person reads.
 * A hook that throws is treated as null.
 */
export type ShellActor = { id: string; email: string | null; role: string | null };

export type Text = string | Record<string, string>;

export type ClosedArea = { path: string; title: Text; message?: Text };

export type ShellNotice = { id: string; title: Text; body?: Text; href?: string; linkLabel?: Text };

export type ShellSay = { closed?: ClosedArea[]; notices?: ShellNotice[] } | null;

export async function shellFor(actor: ShellActor, ask: { lang: string }): Promise<ShellSay> {
  void actor;
  void ask;
  return null;
}
