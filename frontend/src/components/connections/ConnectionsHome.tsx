"use client";

/**
 * Settings → Connections: every system the organisation's apps use, connected once, with keys for Test and for
 * Live. Each card says in a glance which sides are set and how many apps use it; the keys live in the dialog it
 * opens. Payment gateways are shown here as they are: each already is a connection with Test and Live keys.
 *
 * Plan: docs/plans/2026-12-19-connections.md (Connections home).
 */
import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import {
  ArrowDownToLine, Check, Hotel, LogIn, Mail, MapPin, Plug, Plus, Search, X as XIcon, type LucideIcon,
} from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { GatewaysSection } from "@/components/payments/GatewaysSection";
import { ConnectionDialog } from "@/components/connections/ConnectionDialog";
import { AddSystemDialog } from "@/components/connections/AddSystemDialog";
import {
  SIDE_NAME, SIDES, STATE_WORDS, connectionsApi, connectionsKey, matches,
  type Connection, type ConnectionState, type Connector,
} from "@/lib/connections";

/** The order the groups are shown in; payments sit among them as the gateways. */
const GROUPS: { id: string; blurb: string; icon: LucideIcon }[] = [
  { id: "Email", blurb: "Where the apps' email goes out from.", icon: Mail },
  { id: "Sign-in", blurb: "The accounts people sign in to the apps with.", icon: LogIn },
  { id: "Payments", blurb: "Where the apps take money.", icon: Plug },
  { id: "Maps", blurb: "Maps and address search.", icon: MapPin },
  { id: "Business systems", blurb: "The systems the apps read from and write to.", icon: Hotel },
];
const ICON: Record<string, LucideIcon> = Object.fromEntries(GROUPS.map((g) => [g.id, g.icon]));

/** Every group to show: the known ones in order, then any a system made from API documentation named. */
function groupsOf(names: string[]): { id: string; blurb: string; icon: LucideIcon }[] {
  const known = new Set(GROUPS.map((g) => g.id));
  const more = [...new Set(names.filter((n) => n && !known.has(n)))].sort()
    .map((id) => ({ id, blurb: "", icon: Plug }));
  return [...GROUPS, ...more];
}

const STATE_TONE: Record<ConnectionState, string> = {
  connected: "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950/40 dark:text-emerald-300",
  needs_action: "bg-amber-50 text-amber-800 ring-amber-600/20 dark:bg-amber-950/40 dark:text-amber-200",
  failing: "bg-red-50 text-red-700 ring-red-600/20 dark:bg-red-950/40 dark:text-red-300",
  not_connected: "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-800 dark:text-slate-300",
};

function StatePill({ state }: { state: ConnectionState }) {
  return (
    <span data-state={state} className={`inline-flex items-center rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${STATE_TONE[state]}`}>
      {STATE_WORDS[state]}
    </span>
  );
}

function SidePill({ name, set }: { name: string; set: boolean }) {
  return (
    <span data-side-pill={name} data-set={set ? "yes" : "no"}
          className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${set
            ? "bg-emerald-50 text-emerald-700 ring-emerald-600/20 dark:bg-emerald-950/40 dark:text-emerald-300"
            : "bg-slate-100 text-slate-600 ring-slate-500/20 dark:bg-slate-800 dark:text-slate-300"}`}>
      {set && <Check className="h-3 w-3" />}{name}: {set ? "set" : "not set"}
    </span>
  );
}

function ConnectionCard({ c, onOpen, canChange }: { c: Connection; onOpen: () => void; canChange: boolean }) {
  const Icon = ICON[c.group] ?? Plug;
  return (
    <div data-connection={c.id} className="flex flex-col rounded-xl border border-slate-200 bg-white p-5 shadow-sm dark:border-slate-800 dark:bg-slate-900">
      <div className="flex items-start justify-between gap-3">
        <span className="grid h-10 w-10 shrink-0 place-items-center rounded-lg bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-200">
          <Icon className="h-5 w-5" />
        </span>
        <div className="flex flex-wrap justify-end gap-1">
          {c.shared ? <SidePill name="Test and Live" set={c.sides.live.set} />
                    : SIDES.map((s) => <SidePill key={s} name={SIDE_NAME[s]} set={c.sides[s].set} />)}
        </div>
      </div>
      <div className="mt-4 flex items-center gap-2">
        <h3 className="text-[15px] font-semibold text-slate-900 dark:text-white">{c.label}</h3>
        {c.status && <StatePill state={c.status.state} />}
      </div>
      {c.label !== c.connectorName && <p className="text-sm text-muted-foreground">{c.connectorName}</p>}
      {c.broughtOver && <p className="mt-1 text-xs text-muted-foreground">Keys read from the Integrations page.</p>}
      {c.status && c.status.reasons.length > 0 && (
        <p data-reason="" className={`mt-2 text-xs ${c.status.state === "failing" ? "text-red-700 dark:text-red-300" : "text-muted-foreground"}`}>
          {c.status.reasons[0]}{c.status.reasons.length > 1 ? ` (+${c.status.reasons.length - 1} more)` : ""}
        </p>
      )}
      <div className="mt-4 flex flex-1 items-end justify-between gap-3">
        <span data-in-use={c.inUse} className="text-xs text-muted-foreground">
          {c.inUse ? `Used by ${c.inUse} app${c.inUse === 1 ? "" : "s"}` : "Not used by any app yet"}
        </span>
        <Button variant="outline" size="sm" onClick={onOpen}>{canChange ? "Manage" : "View"}</Button>
      </div>
    </div>
  );
}

function ConnectPicker({ connectors, onPick, onClose, busy }: {
  connectors: Connector[]; onPick: (c: Connector) => void; onClose: () => void; busy: boolean;
}) {
  const [q, setQ] = useState("");
  const shown = connectors.filter((c) => matches(q, c.name, c.does, c.group, c.tags, c.actions?.map((a) => a.name)));
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent data-connect-picker="" className="max-h-[90vh] max-w-2xl overflow-y-auto">
        <DialogHeader>
          <DialogTitle>Connect a system</DialogTitle>
          <DialogDescription>Choose the system. Its keys come next, for Test and for Live. Payment gateways are added in the Payments group.</DialogDescription>
        </DialogHeader>
        <Input type="search" autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search: a name, or what it does" aria-label="Search systems" />
        {groupsOf(connectors.map((c) => c.group)).filter((g) => g.id !== "Payments").map((g) => {
          const members = shown.filter((c) => c.group === g.id);
          if (!members.length) return null;
          return (
            <section key={g.id} className="space-y-2">
              <h3 className="text-sm font-semibold">{g.id}</h3>
              <div className="grid gap-2 sm:grid-cols-2">
                {members.map((c) => (
                  <button key={c.id} type="button" data-connector={c.id} disabled={busy} onClick={() => onPick(c)}
                          className="rounded-lg border p-3 text-left hover:border-slate-400 disabled:opacity-60 dark:hover:border-slate-500">
                    <span className="block text-sm font-medium">{c.name}</span>
                    <span className="block text-xs text-muted-foreground">{c.does}</span>
                  </button>
                ))}
              </div>
            </section>
          );
        })}
        {!shown.length && <p className="text-sm text-muted-foreground">Nothing matches &ldquo;{q}&rdquo;.</p>}
      </DialogContent>
    </Dialog>
  );
}

export function ConnectionsHome({ orgId }: { orgId: string }) {
  const queryClient = useQueryClient();
  const { data, isLoading, isError, error } = useQuery({
    queryKey: connectionsKey(orgId),
    queryFn: () => connectionsApi.list(orgId),
  });
  const [query, setQuery] = useState("");
  const [picking, setPicking] = useState(false);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);

  const connectors = useMemo(() => data?.connectors ?? [], [data]);
  const connections = useMemo(() => data?.connections ?? [], [data]);
  const canChange = Boolean(data?.canChange);
  // By name, or by what it does: the system's words, its tags and its actions.
  const shown = connections.filter((c) => {
    const k = connectors.find((x) => x.id === c.connector);
    return matches(query, c.label, c.connectorName, c.group, k?.does, k?.tags, k?.actions?.map((a) => a.name));
  });
  const opened = connections.find((c) => c.id === open);

  const create = useMutation({
    mutationFn: (c: Connector) => connectionsApi.create(orgId, { connector: c.id }),
    onSuccess: (made) => {
      void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
      queryClient.setQueryData(connectionsKey(orgId), (old: typeof data) =>
        old ? { ...old, connections: [...old.connections, made] } : old);
      setPicking(false);
      setOpen(made.id);
    },
    onError: (err: unknown) => toast.error(`Not connected: ${err instanceof Error ? err.message : "unknown error"}`),
  });
  const bringOver = useMutation({
    mutationFn: () => connectionsApi.bringOver(orgId),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
      void queryClient.invalidateQueries({ queryKey: ["appConnections"] });
      toast.success(r.made.length
        ? `Brought over ${r.made.length} connection${r.made.length === 1 ? "" : "s"}; ${r.pointed} app setting${r.pointed === 1 ? "" : "s"} now point at them.`
        : "Nothing new to bring over: every set of keys already has its connection.");
    },
    onError: (err: unknown) => toast.error(`Not brought over: ${err instanceof Error ? err.message : "unknown error"}`),
  });

  if (isLoading) {
    return <div className="p-8"><h1 className="mb-2 text-2xl font-semibold">Connections</h1><p className="text-muted-foreground">Loading…</p></div>;
  }

  return (
    <div className="p-8">
      <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-2xl">
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight"><Plug className="h-6 w-6" /> Connections</h1>
          <p className="mt-2 text-[15px] leading-relaxed text-muted-foreground">
            The systems your apps use. Connect each one once, with keys for <b>Test</b> and for <b>Live</b>, then choose it in any
            app&rsquo;s settings. The test version and previews only ever get Test keys, and the live app only Live keys.
            Keys are encrypted and never shown again.
          </p>
        </div>
        {canChange && (
          <div className="flex gap-2">
            <Button variant="outline" disabled={bringOver.isPending} onClick={() => bringOver.mutate()}
                    title="Make a connection for each set of keys already saved on the Integrations page">
              <ArrowDownToLine className="mr-1.5 h-4 w-4" /> {bringOver.isPending ? "Bringing over…" : "Bring over from Integrations"}
            </Button>
            <Button variant="outline" onClick={() => setAdding(true)}>Add any other system</Button>
            <Button onClick={() => setPicking(true)}><Plus className="mr-1.5 h-4 w-4" /> Connect a system</Button>
          </div>
        )}
      </div>

      {isError && (
        <p role="alert" className="mb-8 rounded-lg bg-red-50 p-3 text-sm text-red-700 dark:bg-red-950/40 dark:text-red-300">
          The connections could not be loaded: {error instanceof Error ? error.message : "unknown error"}
        </p>
      )}
      {data && !canChange && (
        <p data-admin-only="" className="mb-8 rounded-lg bg-slate-50 p-3 text-sm text-muted-foreground dark:bg-slate-900">
          Only your organisation&rsquo;s admins connect systems and change their keys. You can see what is connected.
        </p>
      )}

      <div className="relative mb-8 max-w-md">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
        <Input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search: a name, or what it does"
               className="h-10 pl-9" aria-label="Search connections" />
        {query && (
          <button type="button" aria-label="Clear search" onClick={() => setQuery("")}
                  className="absolute right-3 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
            <XIcon className="h-4 w-4" />
          </button>
        )}
      </div>

      {data && connections.length === 0 && (
        <div data-empty="" className="mb-10 rounded-xl border border-dashed border-slate-300 p-6 text-sm text-muted-foreground dark:border-slate-700">
          Nothing is connected here yet.{canChange && <> <b>Connect a system</b> to start, or <b>Bring over from Integrations</b> to turn
          the keys already saved there into connections your apps keep using.</>}
        </div>
      )}

      <div className="space-y-10">
        {groupsOf(connections.map((c) => c.group)).map((g) => {
          if (g.id === "Payments") return <GatewaysSection key={g.id} orgId={orgId} query={query} />;
          const members = shown.filter((c) => c.group === g.id);
          if (!members.length) return null;
          return (
            <section key={g.id} data-group={g.id}>
              <div className="mb-3">
                <h2 className="text-base font-semibold">{g.id}</h2>
                {g.blurb && <p className="text-sm text-muted-foreground">{g.blurb}</p>}
              </div>
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
                {members.map((c) => <ConnectionCard key={c.id} c={c} canChange={canChange} onOpen={() => setOpen(c.id)} />)}
              </div>
            </section>
          );
        })}
      </div>

      {adding && (
        <AddSystemDialog orgId={orgId} onClose={() => setAdding(false)}
                         onSaved={(id) => {
                           setAdding(false);
                           void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
                           create.mutate({ id } as Connector);
                         }} />
      )}
      {picking && <ConnectPicker connectors={connectors} busy={create.isPending} onPick={(c) => create.mutate(c)} onClose={() => setPicking(false)} />}
      {opened && (
        <ConnectionDialog orgId={orgId} connection={opened} connector={connectors.find((c) => c.id === opened.connector)}
                          canChange={canChange} onClose={() => setOpen(null)} />
      )}
    </div>
  );
}
