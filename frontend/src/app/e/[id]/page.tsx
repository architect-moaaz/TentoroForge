"use client";
// A Data Studio board inside one of the organisation's app pages (plan 2026-12-22 §4.4) — no Forge sign-in. The app
// said who is signed in there; Data Studio gave this frame a grant for that person (in the address's #), and every
// read carries it. Each person sees their own rows.

import { use, useCallback, useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { BoardGrid } from "@/components/data-studio/BoardGrid";
import { type RunResult } from "@/lib/data-studio";
import { Notice } from "@/components/data-studio/kit";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

function Framed({ id }: { id: string }) {
  const [grant, setGrant] = useState<string | null>(null);
  const [data, setData] = useState<(RunResult & { name: string }) | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const g = new URLSearchParams(window.location.hash.slice(1)).get("g");
    if (!g) { setError("Open the app’s page again to see this board."); return; }
    setGrant(g);
    history.replaceState(null, "", window.location.pathname);      // the grant is not left in the address
  }, []);
  const run = useCallback(async () => {
    if (!grant) return;
    try {
      const res = await fetch(`${API}/api/studio-embeds/${id}/run`, { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ grant }) });
      if (!res.ok) {
        let msg = "This board could not be shown.";
        try { msg = (await res.json()).detail ?? msg; } catch { /* keep the words */ }
        throw new Error(msg);
      }
      setData(await res.json()); setError(null);
    } catch (e) { setError((e as Error).message); }
  }, [grant, id]);
  useEffect(() => { run(); }, [run]);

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
          <BoardGrid tiles={data.tiles} />
        </div>
      )}
    </main>
  );
}

export default function EmbedPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <Framed id={id} />;
}
