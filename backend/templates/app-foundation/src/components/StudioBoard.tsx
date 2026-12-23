/**
 * A Data Studio board on this page (docs/plans/2026-12-22-data-studio-bi.md §4.4): for what one app can't work out on
 * its own — several apps, outside data, calculations. Each person sees their own rows: Data Studio asks every app on
 * the board, as them, what they may see. Placed by Data Studio's "Put on an app page"; `embed` is the placement's id.
 *
 * Platform file: every app carries it and the platform replaces it.
 */
const BASE = (process.env.NEXT_PUBLIC_BASE_PATH ?? "").replace(/\/+$/, "");

export function StudioBoard({ embed, title = "Data Studio board", height = 640 }: { embed: string; title?: string; height?: number }) {
  return (
    <iframe src={`${BASE}/api/forge/studio/embed/${embed}`} title={title} loading="lazy" referrerPolicy="no-referrer"
      style={{ width: "100%", height, border: 0, borderRadius: 12, background: "transparent" }} />
  );
}

export default StudioBoard;
