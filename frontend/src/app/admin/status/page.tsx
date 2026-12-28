"use client";

// The status page's notices: what a super admin tells everyone while something is wrong, and each step to fixed.
import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { api, ApiError } from "@/lib/api";
import { NOTICE_SAID, type Notice, type NoticeState } from "@/lib/status";

const STATES: NoticeState[] = ["investigating", "identified", "monitoring", "resolved"];
const KEY = ["admin", "status", "notices"];
const field = "block w-full rounded-md border bg-transparent px-2 py-1.5 text-sm";

export default function AdminStatusPage() {
  const qc = useQueryClient();
  const notices = useQuery({ queryKey: KEY, queryFn: () => api.get<{ notices: Notice[] }>("/api/admin/status/notices") });
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const post = useMutation({
    mutationFn: () => api.post<Notice>("/api/admin/status/notices", { title, body, state: "investigating" }),
    onSuccess: () => { setTitle(""); setBody(""); qc.invalidateQueries({ queryKey: KEY }); },
  });
  const err = (e: unknown) => (e instanceof ApiError ? e.message : "That did not work.");

  return (
    <div className="max-w-3xl space-y-6 p-6">
      <div className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">Status notices</h1>
        <Link href="/status" target="_blank" className="inline-flex items-center gap-1 text-sm text-slate-500 hover:text-slate-800">
          Open the status page <ExternalLink className="h-3.5 w-3.5" />
        </Link>
      </div>
      <p className="text-sm text-slate-500">
        Everyone sees these on the status page, without your name. Say what people notice and what you&apos;re doing,
        not internal details.
      </p>

      <section className="space-y-2 rounded-lg border p-4">
        <h2 className="text-sm font-medium">New notice</h2>
        <input className={field} placeholder="Builds are slow to start" value={title} onChange={(e) => setTitle(e.target.value)} />
        <textarea className={field} rows={3} placeholder="What people see, and what is being done." value={body}
          onChange={(e) => setBody(e.target.value)} />
        <button type="button" disabled={post.isPending || title.trim().length < 3} onClick={() => post.mutate()}
          className="rounded-md bg-slate-900 px-3 py-1.5 text-sm text-white disabled:opacity-50 dark:bg-white dark:text-slate-900">
          Post as investigating
        </button>
        {post.isError && <p className="text-sm text-red-700">{err(post.error)}</p>}
      </section>

      {(notices.data?.notices ?? []).map((n) => <NoticeRow key={n.id} n={n} />)}
    </div>
  );
}

function NoticeRow({ n }: { n: Notice }) {
  const qc = useQueryClient();
  const [state, setState] = useState<NoticeState>(n.state === "resolved" ? "resolved" : STATES[Math.min(STATES.indexOf(n.state) + 1, 3)]);
  const [body, setBody] = useState("");
  const update = useMutation({
    mutationFn: () => api.patch<Notice>(`/api/admin/status/notices/${n.id}`, { state, body }),
    onSuccess: () => { setBody(""); qc.invalidateQueries({ queryKey: KEY }); },
  });
  return (
    <section className="space-y-2 rounded-lg border p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="font-medium">{n.title}</h3>
        <span className="text-xs text-slate-500">{NOTICE_SAID[n.state]} · {new Date(n.at).toLocaleString()}</span>
      </div>
      <ol className="space-y-1 text-sm text-slate-600">
        {n.updates.map((u, i) => <li key={i}><b>{NOTICE_SAID[u.state]}</b>{u.body ? ` — ${u.body}` : ""}</li>)}
      </ol>
      <div className="flex flex-wrap items-center gap-2">
        <select className="rounded-md border bg-transparent px-2 py-1.5 text-sm" value={state}
          onChange={(e) => setState(e.target.value as NoticeState)} aria-label="New state">
          {STATES.map((s) => <option key={s} value={s}>{NOTICE_SAID[s]}</option>)}
        </select>
        <input className={field + " min-w-[14rem] flex-1"} placeholder="An update (optional)" value={body}
          onChange={(e) => setBody(e.target.value)} />
        <button type="button" disabled={update.isPending} onClick={() => update.mutate()}
          className="rounded-md border px-3 py-1.5 text-sm disabled:opacity-50">Update</button>
      </div>
    </section>
  );
}
