"use client";
// A Data Studio board inside one of the organisation's app pages (plan 2026-12-22 §4.4) — no Forge sign-in. The app
// said who is signed in there; Data Studio gave this frame a grant for that person (in the address's #), and every
// read carries it. Each person sees their own rows.

import { use, useCallback, useEffect, useState } from "react";
import { Loader2, X } from "lucide-react";
import { BoardGrid } from "@/components/data-studio/BoardGrid";
import { filterFor, show, type BoardFilter, type BoardLook, type DrillStep, type RunResult, type Tile } from "@/lib/data-studio";
import { themeStyle } from "@/components/data-studio/BoardLook";
import type { Picked } from "@/components/data-studio/charts";
import { atOf, DrillView, PickBar } from "@/components/data-studio/Drill";
import { Notice } from "@/components/data-studio/kit";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

function Framed({ id }: { id: string }) {
  const [grant, setGrant] = useState<string | null>(null);
  const [data, setData] = useState<(RunResult & { name: string; layout?: BoardLook | null }) | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filters, setFilters] = useState<BoardFilter[]>([]);
  const [picked, setPicked] = useState<{ tile: Tile; p: Picked } | null>(null);
  const [drill, setDrill] = useState<{ tile: Tile; steps: DrillStep[] } | null>(null);
  const [drilled, setDrilled] = useState<{ tile?: Tile; error?: string; loading: boolean }>({ loading: false });

  useEffect(() => {
    const g = new URLSearchParams(window.location.hash.slice(1)).get("g");
    if (!g) { setError("Open the app’s page again to see this board."); return; }
    setGrant(g);
    history.replaceState(null, "", window.location.pathname);      // the grant is not left in the address
  }, []);
  const post = useCallback(async (body: Record<string, unknown>) => {
    const res = await fetch(`${API}/api/studio-embeds/${id}/run`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ grant, ...body }) });
    if (!res.ok) {
      let msg = "This board could not be shown.";
      try { msg = (await res.json()).detail ?? msg; } catch { /* keep the words */ }
      throw new Error(msg);
    }
    return res.json();
  }, [grant, id]);
  const run = useCallback(async () => {
    if (!grant) return;
    try { setData(await post({ filters })); setError(null); } catch (e) { setError((e as Error).message); }
  }, [grant, post, filters]);
  useEffect(() => { run(); }, [run]);
  // a drill runs that one tile, under the same filters (plan 2026-12-22-data-studio-beyond.md part B)
  useEffect(() => {
    if (!grant || !drill) return;
    setDrilled({ loading: true });
    post({ filters, drill: { tile: drill.tile.id, steps: drill.steps } })
      .then((r: RunResult) => setDrilled({ tile: r.tiles[0], loading: false }))
      .catch((e: Error) => setDrilled({ error: e.message, loading: false }));
  }, [grant, post, filters, drill]);

  return (
    <main className="min-h-screen bg-transparent p-3 text-ds-ink">
      {error && !data && <p className="p-3 text-sm text-ds-ink-2">{error}</p>}
      {!error && !data && <div className="flex items-center gap-2 p-3 text-sm text-ds-ink-2"><Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />Opening…</div>}
      {data && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <h1 className="text-lg font-semibold">{data.name}</h1>
            <span className="text-[12px] text-ds-ink-3">{data.fresh}</span>
          </div>
          {(data.notes ?? []).map((n) => <Notice key={n} tone="info">{n}</Notice>)}
          {filters.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {filters.map((f) => (
                <span key={f.label} className="inline-flex items-center gap-1 rounded-full bg-ds-act-soft py-1 pl-3 pr-1.5 text-[13px]">
                  {f.label}: <b>{Array.isArray(f.value) ? (f.value as unknown[]).join(" – ") : show(f.value, "choice")}</b>
                  <button type="button" aria-label={`Take off the ${f.label} filter`} onClick={() => setFilters(filters.filter((x) => x !== f))} className="rounded-full p-1 hover:bg-ds-paper">
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </span>
              ))}
            </div>
          )}
          {picked && (
            <PickBar picked={picked.p} columns={picked.tile.columns ?? []} recordsOk={data.rows_mode === "own"} onClose={() => setPicked(null)}
              onFilter={filterFor(picked.p.column, picked.p.value) ? () => {
                const f = filterFor(picked.p.column, picked.p.value)!;
                setFilters([...filters.filter((x) => x.label !== f.label), f]); setPicked(null);
              } : undefined}
              choices={picked.tile.drill}
            onDrill={(to, by) => { setDrill({ tile: picked.tile, steps: [{ at: atOf(picked.p), to, ...(by ? { by } : {}) }] }); setPicked(null); }} />
          )}
          <div style={themeStyle(data.layout?.theme)}>
            <BoardGrid tiles={data.tiles} onPick={(tile, p) => setPicked({ tile, p })} layout={data.layout?.layout} density={data.layout?.density}
              pages={data.layout?.pages} sections />
          </div>
          {drill && (
            <DrillView title={drill.tile.title ?? "Drilled"} said={drilled.tile?.drilled} columns={drilled.tile?.columns} rows={drilled.tile?.rows}
              chart={drilled.tile?.chart} map={drilled.tile?.map} matrix={drilled.tile?.matrix} choices={drilled.tile?.drill} loading={drilled.loading} error={drilled.error ? new Error(drilled.error) : null}
              depth={drill.steps.length} recordsOk={data.rows_mode === "own"}
              onDrill={(at, to, by) => setDrill({ ...drill, steps: [...drill.steps, { at, to, ...(by ? { by } : {}) }] })}
              onBack={() => setDrill(drill.steps.length > 1 ? { ...drill, steps: drill.steps.slice(0, -1) } : null)}
              onClose={() => setDrill(null)} />
          )}
        </div>
      )}
    </main>
  );
}

export default function EmbedPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <Framed id={id} />;
}
