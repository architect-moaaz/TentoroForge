"use client";

/**
 * What a connection dialog shows after its keys: sign in at the provider (for systems connected that way), Test
 * (a harmless call, the answer in plain words and the fix), what to set at the provider (each value with a copy
 * button, checked where Forge can and ticked where it cannot), and trying one of the system's actions once.
 */
import React, { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, CircleAlert, CircleHelp, Copy, ExternalLink, Loader2, LogIn, Play, RefreshCw } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  SIDE_NAME, connectionsApi, connectionsKey,
  type CheckResult, type Connection, type Connector, type RegisterAnswer, type SetupItem, type Side,
} from "@/lib/connections";

const failed = (what: string) => (err: unknown) =>
  toast.error(`${what}: ${err instanceof Error ? err.message : "unknown error"}`);

function Said({ result }: { result: CheckResult }) {
  const tone = result.ok === true ? "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950/40 dark:text-emerald-100"
    : result.ok === false ? "border-red-200 bg-red-50 text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-100"
    : "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950/40 dark:text-amber-100";
  const Icon = result.ok === true ? Check : result.ok === false ? CircleAlert : CircleHelp;
  return (
    <div data-check-result={String(result.ok)} role={result.ok === false ? "alert" : "status"}
         className={`flex gap-2 rounded-md border p-3 text-sm ${tone}`}>
      <Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <div className="space-y-1">
        <p>{result.said}</p>
        {result.fix && <p><b>To fix it:</b> {result.fix}</p>}
        {result.at && <p className="text-xs opacity-70">Tested {new Date(result.at).toLocaleString()}</p>}
      </div>
    </div>
  );
}

/** Sign in and Test, for one side. */
export function SideTest({ orgId, connection, connector, side, canChange }: {
  orgId: string; connection: Connection; connector: Connector | undefined; side: Side; canChange: boolean;
}) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
    void queryClient.invalidateQueries({ queryKey: ["connectionSetup", connection.id] });
  };
  const state = connection.sides[side];
  const [last, setLast] = useState<CheckResult | null>(state.check);
  useEffect(() => setLast(state.check), [state.check]);
  const name = connection.shared ? "" : ` ${SIDE_NAME[side]}`;

  const test = useMutation({
    mutationFn: () => connectionsApi.test(orgId, connection.id, side),
    onSuccess: (c) => { setLast(c.result); refresh(); },
    onError: failed("The test did not run"),
  });
  const signIn = useMutation({
    mutationFn: () => connectionsApi.signIn(orgId, connection.id, side, window.location.href),
    onSuccess: ({ url }) => {
      const popup = window.open(url, "forge-connection-signin", "width=560,height=720");
      if (!popup) window.location.assign(url);
    },
    onError: failed("The sign-in did not start"),
  });
  useEffect(() => {
    const heard = (e: MessageEvent) => {
      const d = e.data as { source?: string; ok?: boolean; said?: string; connectionId?: string } | null;
      // The landing page is Forge's API (another origin than this page); what it posts carries no key.
      if (!d || d.source !== "forge-connection") return;
      if (d.ok) toast.success(d.said || "Signed in."); else toast.error(d.said || "Not signed in.");
      refresh();
    };
    window.addEventListener("message", heard);
    return () => window.removeEventListener("message", heard);
  });

  if (!connector || !canChange) {
    return last ? <Said result={last} /> : null;
  }
  return (
    <div data-side-test={side} className="space-y-2 rounded-lg border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium">
          {connector.signIn ? (state.signedIn ? `Signed in${name ? ` (${name.trim()})` : ""}` : `Not signed in${name ? ` (${name.trim()})` : ""}`)
                            : `Test${name}`}
        </p>
        <div className="flex gap-2">
          {connector.signIn && (
            <Button type="button" size="sm" variant={state.signedIn ? "outline" : "default"} disabled={!state.set || signIn.isPending}
                    title={state.set ? undefined : "Save the client ID and secret first"} onClick={() => signIn.mutate()}>
              <LogIn className="mr-1 h-4 w-4" /> {state.signedIn ? "Sign in again" : `Sign in to ${connector.name}`}
            </Button>
          )}
          <Button type="button" size="sm" variant="outline" disabled={!state.set || test.isPending} onClick={() => test.mutate()}>
            {test.isPending ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Play className="mr-1 h-4 w-4" />} Test
          </Button>
        </div>
      </div>
      {!state.set && <p className="text-xs text-muted-foreground">Save the keys above, then test them.</p>}
      {last && <Said result={last} />}
    </div>
  );
}

function CopyValue({ value }: { value: string }) {
  return (
    <span className="inline-flex max-w-full items-center gap-1">
      <code className="min-w-0 break-all rounded bg-slate-100 px-1.5 py-0.5 text-xs dark:bg-slate-800">{value}</code>
      <button type="button" aria-label={`Copy ${value}`} title="Copy"
              onClick={() => { void navigator.clipboard?.writeText(value); toast.success("Copied."); }}
              className="text-muted-foreground hover:text-foreground"><Copy className="h-3.5 w-3.5" /></button>
    </span>
  );
}

/** What has to be set at the provider, for Test and Live. */
export function ProviderSetup({ orgId, connection, canChange }: { orgId: string; connection: Connection; canChange: boolean }) {
  const queryClient = useQueryClient();
  const key = ["connectionSetup", connection.id];
  const { data } = useQuery({ queryKey: key, queryFn: () => connectionsApi.setup(orgId, connection.id) });
  const keep = (out: { items: SetupItem[]; resumed: string[] }) => {
    queryClient.setQueryData(key, { items: out.items });
    void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
    if (out.resumed.length) toast.success(`Moving ${out.resumed.join(", ")} to its new address now.`);
  };
  const check = useMutation({ mutationFn: () => connectionsApi.checkSetup(orgId, connection.id), onSuccess: keep,
                              onError: failed("Not checked") });
  const tick = useMutation({ mutationFn: ({ k, done }: { k: string; done: boolean }) => connectionsApi.tickSetup(orgId, connection.id, k, done),
                             onSuccess: keep, onError: failed("Not ticked") });
  const [answers, setAnswers] = useState<RegisterAnswer[]>([]);
  const register = useMutation({
    mutationFn: () => connectionsApi.registerSetup(orgId, connection.id),
    onSuccess: (out) => { keep(out); setAnswers(out.answers); },
    onError: failed("Not added"),
  });
  const items = data?.items ?? [];
  if (!items.length) return null;
  const open = items.reduce((n, i) => n + i.values.filter((v) => !v.done).length, 0);
  return (
    <section data-provider-setup="" className="space-y-3 rounded-lg border p-3">
      <div className="flex items-center justify-between gap-2">
        <div>
          <p className="text-sm font-medium">Provider setup</p>
          <p className="text-xs text-muted-foreground">
            {open ? `${open} thing${open === 1 ? "" : "s"} to set at the provider.` : "Everything is set at the provider."}
          </p>
        </div>
        {canChange && items.some((i) => i.checkable && i.values.length) && (
          <Button type="button" size="sm" variant="outline" disabled={check.isPending} onClick={() => check.mutate()}>
            <RefreshCw className={`mr-1 h-4 w-4 ${check.isPending ? "animate-spin" : ""}`} /> Check
          </Button>
        )}
      </div>
      <ul className="space-y-3">
        {items.map((item) => (
          <li key={item.id} data-setup-item={item.id} className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2">
              <p className="text-sm">{item.label}</p>
              {item.helpUrl && (
                <a href={item.helpUrl} target="_blank" rel="noreferrer" className="inline-flex shrink-0 items-center gap-1 text-xs text-muted-foreground hover:underline">
                  Open <ExternalLink className="h-3 w-3" />
                </a>
              )}
            </div>
            {item.how && <p className="text-xs text-muted-foreground">{item.how}</p>}
            {canChange && item.registerLabel && item.values.some((v) => !v.done) && (
              <Button type="button" size="sm" variant="outline" disabled={register.isPending} onClick={() => register.mutate()}
                      data-register={item.registers ?? ""}>
                {register.isPending ? "Adding…" : item.registerLabel}
              </Button>
            )}
            {answers.filter((a) => a.item === item.label).map((a) => (
              <p key={a.side} data-register-answer={String(a.ok)}
                 className={`text-xs ${a.ok === true ? "text-emerald-700 dark:text-emerald-300" : a.ok === false ? "text-red-700 dark:text-red-300" : "text-muted-foreground"}`}>
                {SIDE_NAME[a.side]}: {a.said}{a.fix ? ` ${a.fix}` : ""}
              </p>
            ))}
            {item.values.length === 0 && item.kind === "callback" && (
              <p className="text-xs text-muted-foreground">No app signs in with this connection yet: its addresses appear here once one does.</p>
            )}
            <ul className="space-y-1">
              {item.values.map((v) => (
                <li key={v.key} className="flex flex-wrap items-center gap-2 text-xs">
                  <input type="checkbox" aria-label={`Done: ${item.label}${v.value ? ` ${v.value}` : ""}`} checked={v.done}
                         disabled={!canChange || tick.isPending || (v.done && !v.ticked)}
                         onChange={(e) => tick.mutate({ k: v.key, done: e.target.checked })} />
                  {v.side !== "both" && <span className="rounded bg-slate-100 px-1.5 py-0.5 dark:bg-slate-800">{SIDE_NAME[v.side]}</span>}
                  {v.app && <span className="text-muted-foreground">{v.app}</span>}
                  {v.copies?.length ? (
                    <span className="grid min-w-0 basis-full grid-cols-[max-content_minmax(0,1fr)] items-center gap-x-2 gap-y-1 pl-5">
                      {v.copies.map((c) => (
                        <React.Fragment key={c.name}>
                          <span className="text-muted-foreground">{c.name}</span>
                          <span className="min-w-0"><CopyValue value={c.value} /></span>
                        </React.Fragment>
                      ))}
                    </span>
                  ) : null}
                  {v.value && <CopyValue value={v.value} />}
                  {v.check?.said && (
                    <span className={v.check.ok === true ? "text-emerald-700 dark:text-emerald-300" : v.check.ok === false ? "text-red-700 dark:text-red-300" : "text-muted-foreground"}>
                      {v.check.said}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Perform one of the system's actions once, as a workflow step would. */
export function TryAction({ orgId, connection, connector, side }: {
  orgId: string; connection: Connection; connector: Connector | undefined; side: Side;
}) {
  const actions = connector?.actions ?? [];
  const [actionId, setActionId] = useState(actions[0]?.id ?? "");
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [sure, setSure] = useState(false);
  const action = actions.find((a) => a.id === actionId);
  const run = useMutation({
    mutationFn: () => connectionsApi.tryAction(orgId, connection.id, actionId, side,
      Object.fromEntries(Object.entries(inputs).filter(([, v]) => v !== ""))),
    onSettled: () => setSure(false),
    onError: failed("It did not run"),
  });
  if (!actions.length || !connection.sides[side].set) return null;
  return (
    <details data-try-action="" className="rounded-lg border p-3">
      <summary className="cursor-pointer text-sm font-medium">Try an action</summary>
      <div className="mt-3 space-y-3">
        <select aria-label="Action" value={actionId} onChange={(e) => { setActionId(e.target.value); setInputs({}); run.reset(); }}
                className="h-9 w-full rounded-md border bg-transparent px-2 text-sm">
          {actions.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        {action && <p className="text-xs text-muted-foreground">{action.does}</p>}
        {action?.inputs.map((i) => (
          <div key={i.name} className="space-y-1">
            <Label htmlFor={`try-${i.name}`} className="text-xs">{i.label}{i.required && <span className="ml-0.5 text-red-500">*</span>}</Label>
            <Input id={`try-${i.name}`} value={inputs[i.name] ?? ""} placeholder={i.help}
                   type={i.type === "number" ? "number" : i.type === "email" ? "email" : "text"}
                   onChange={(e) => setInputs((v) => ({ ...v, [i.name]: e.target.value }))} />
          </div>
        ))}
        {action?.writes && !sure ? (
          <Button type="button" size="sm" variant="outline" onClick={() => setSure(true)}>Run it…</Button>
        ) : (
          <div className="flex items-center gap-2">
            {action?.writes && <span className="text-xs">This changes something in {connector?.name} ({SIDE_NAME[side]}). Run it?</span>}
            <Button type="button" size="sm" disabled={run.isPending} onClick={() => run.mutate()}>
              {run.isPending ? <Loader2 className="mr-1 h-4 w-4 animate-spin" /> : <Play className="mr-1 h-4 w-4" />} Run
            </Button>
          </div>
        )}
        {run.data && (run.data.ok
          ? <div data-try-result="ok" className="rounded-md border border-emerald-200 bg-emerald-50 p-3 text-xs dark:border-emerald-900 dark:bg-emerald-950/40">
              <p className="font-medium">It worked. A workflow step gets:</p>
              <ul className="mt-1">{Object.entries(run.data.outputs).map(([k, v]) => <li key={k}><b>{k}</b>: {String(v ?? "—")}</li>)}</ul>
            </div>
          : <Said result={{ ok: false, said: run.data.said, fix: run.data.fix }} />)}
      </div>
    </details>
  );
}
