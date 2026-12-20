"use client";

/**
 * One connection, opened from Settings → Connections: its name, whether one set of keys serves Test and Live or
 * each has its own, and each side's keys. A key is typed here and nowhere else, and never shown again: a set
 * field shows its mask, a field left blank keeps what it has.
 */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { toast } from "sonner";
import { Check, ExternalLink, Eye, EyeOff, Trash2, X as XIcon } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { ProviderSetup, SideTest, TryAction } from "@/components/connections/ConnectionChecks";
import {
  SIDE_NAME, SIDES, connectionsApi, connectionsKey,
  type Connection, type Connector, type Side,
} from "@/lib/connections";

const failed = (what: string) => (err: unknown) =>
  toast.error(`${what}: ${err instanceof Error ? err.message : "unknown error"}`);

export function ConnectionDialog({ orgId, connection, connector, canChange, onClose }: {
  orgId: string;
  connection: Connection;
  connector: Connector | undefined;
  canChange: boolean;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: connectionsKey(orgId) });
    void queryClient.invalidateQueries({ queryKey: ["appConnections"] });
  };
  const [label, setLabel] = useState(connection.label);
  const [side, setSide] = useState<Side>(connection.sides.test.set || connection.shared ? "test" : "live");
  const [confirmRemove, setConfirmRemove] = useState(false);
  // What a side's keys are saved under: one set for both is kept as Live's.
  const shownSide: Side = connection.shared ? "live" : side;

  const rename = useMutation({
    mutationFn: () => connectionsApi.change(orgId, connection.id, { label }),
    onSuccess: () => { toast.success("Renamed."); refresh(); },
    onError: failed("Not renamed"),
  });
  const share = useMutation({
    mutationFn: (shared: boolean) => connectionsApi.change(orgId, connection.id, { shared }),
    onSuccess: (c) => { toast.success(c.shared ? "One set of keys now serves Test and Live." : "Test and Live now keep their own keys."); refresh(); },
    onError: failed("Not changed"),
  });
  const remove = useMutation({
    mutationFn: () => connectionsApi.remove(orgId, connection.id),
    onSuccess: () => { toast.success(`${connection.label} removed.`); refresh(); onClose(); },
    onError: failed("Not removed"),
  });

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      {/* Opened to read as often as to change: no field is focused (and its text selected) until one is clicked. */}
      <DialogContent data-connection-dialog={connection.id} className="max-h-[90vh] max-w-xl overflow-y-auto"
                     onOpenAutoFocus={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle>{connection.label}</DialogTitle>
          <DialogDescription>
            {connection.connectorName}{connector ? ` · ${connector.does}` : ""}
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-6">
          {canChange && (
            <div className="space-y-1.5">
              <Label htmlFor="connection-label">Name</Label>
              <div className="flex gap-2">
                <Input id="connection-label" value={label} maxLength={80} onChange={(e) => setLabel(e.target.value)} />
                <Button type="button" variant="outline" disabled={!label.trim() || label === connection.label || rename.isPending}
                        onClick={() => rename.mutate()}>Rename</Button>
              </div>
            </div>
          )}

          <div className="flex items-start justify-between gap-4 rounded-lg border p-3">
            <div>
              <p className="text-sm font-medium">One set of keys for Test and Live</p>
              <p className="text-xs text-muted-foreground">
                Off: the test version and previews use the Test keys, the live app the Live keys, and neither ever gets the other&rsquo;s.
              </p>
            </div>
            <Switch aria-label="One set of keys for Test and Live" checked={connection.shared}
                    disabled={!canChange || share.isPending} onCheckedChange={(v) => share.mutate(v)} />
          </div>

          {connection.broughtOver && (
            <p data-brought-over="" className="rounded-lg bg-slate-50 p-3 text-sm text-muted-foreground dark:bg-slate-900">
              Brought over from the Integrations page: its keys are read from there until you save keys here.
            </p>
          )}

          {!connection.shared && (
            <div role="tablist" aria-label="Which keys" className="inline-flex rounded-lg border p-0.5">
              {SIDES.map((s) => (
                <button key={s} type="button" role="tab" aria-selected={side === s} onClick={() => setSide(s)}
                        className={`flex items-center gap-1.5 rounded-md px-3 py-1 text-sm ${side === s
                          ? "bg-slate-900 text-white dark:bg-white dark:text-slate-900" : "text-slate-600 dark:text-slate-300"}`}>
                  {SIDE_NAME[s]} keys {connection.sides[s].set && <Check className="h-3.5 w-3.5" />}
                </button>
              ))}
            </div>
          )}

          <SideKeys key={`${shownSide}-${connection.updatedAt}`} orgId={orgId} connection={connection} connector={connector}
                    side={shownSide} canChange={canChange} onSaved={refresh} />

          <SideTest orgId={orgId} connection={connection} connector={connector} side={shownSide} canChange={canChange} />

          {connection.status && connection.status.reasons.length > 0 && (
            <ul data-status-reasons="" className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
              {connection.status.reasons.map((r) => <li key={r}>{r}</li>)}
            </ul>
          )}

          <ProviderSetup orgId={orgId} connection={connection} canChange={canChange} />

          {canChange && <TryAction orgId={orgId} connection={connection} connector={connector} side={shownSide} />}
        </div>

        <DialogFooter className="items-center sm:justify-between">
          {canChange ? (
            confirmRemove ? (
              <div className="flex items-center gap-2 text-sm">
                <span>{connection.inUse ? `Used by ${connection.inUse} app${connection.inUse === 1 ? "" : "s"}: they lose it.` : "Remove it?"}</span>
                <Button type="button" variant="destructive" size="sm" disabled={remove.isPending} onClick={() => remove.mutate()}>Yes, remove</Button>
                <Button type="button" variant="ghost" size="sm" onClick={() => setConfirmRemove(false)}>Keep</Button>
              </div>
            ) : (
              <Button type="button" variant="ghost" size="sm" className="text-red-600" onClick={() => setConfirmRemove(true)}>
                <Trash2 className="mr-1 h-4 w-4" /> Remove connection
              </Button>
            )
          ) : <span />}
          <Button type="button" variant="outline" onClick={onClose}>Close</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function SideKeys({ orgId, connection, connector, side, canChange, onSaved }: {
  orgId: string; connection: Connection; connector: Connector | undefined; side: Side; canChange: boolean; onSaved: () => void;
}) {
  const state = connection.sides[side];
  const masks = state.fields ?? {};
  const [values, setValues] = useState<Record<string, string>>({});
  const [shown, setShown] = useState<Record<string, boolean>>({});
  const typed = Object.fromEntries(Object.entries(values).filter(([, v]) => v.trim() !== ""));
  const name = connection.shared ? "Keys" : `${SIDE_NAME[side]} keys`;

  const save = useMutation({
    mutationFn: (body: Record<string, string | null>) => connectionsApi.saveKeys(orgId, connection.id, side, body),
    onSuccess: () => { toast.success(`${name} saved.`); setValues({}); onSaved(); },
    onError: failed(`${name} not saved`),
  });
  const forget = useMutation({
    mutationFn: () => connectionsApi.forgetKeys(orgId, connection.id, side),
    onSuccess: () => { toast.success(`${name} forgotten.`); onSaved(); },
    onError: failed(`${name} not forgotten`),
  });

  if (!connector) {
    return <p className="text-sm text-muted-foreground">Forge no longer offers this system, so its keys cannot be changed.</p>;
  }
  if (!canChange) {
    return (
      <p data-side-state={side} className="text-sm text-muted-foreground">
        {name}: {state.set ? "set" : "not set"}. Only your organisation&rsquo;s admins see and change keys.
      </p>
    );
  }
  return (
    <div data-side-keys={side} className="space-y-4">
      {connector.fields.map((f) => {
        const id = `${connection.id}-${side}-${f.name}`;
        const mask = masks[f.name];
        return (
          <div key={f.name} className="space-y-1.5">
            <div className="flex items-baseline justify-between gap-2">
              <Label htmlFor={id} className="text-sm">{f.label}{f.required && <span className="ml-0.5 text-red-500">*</span>}</Label>
              <div className="flex items-center gap-3 text-xs">
                {mask ? <span className="inline-flex items-center gap-1 text-emerald-700 dark:text-emerald-300"><Check className="h-3 w-3" />{f.secret ? mask : "Set"}</span>
                      : <span className="text-muted-foreground">Not set</span>}
                {f.helpUrl && (
                  <a href={f.helpUrl} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-muted-foreground hover:underline">
                    Where to find it <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            </div>
            <div className="flex gap-2">
              {f.options.length ? (
                <select id={id} value={values[f.name] ?? ""} onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
                        className="h-9 w-full rounded-md border bg-transparent px-2 text-sm">
                  <option value="">{mask ? `Keep: ${mask}` : "Choose…"}</option>
                  {f.options.map((o) => <option key={o} value={o}>{o}</option>)}
                </select>
              ) : f.long ? (
                <textarea id={id} rows={4} value={values[f.name] ?? ""} placeholder={mask ? "(leave blank to keep)" : ""}
                          onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
                          className="w-full rounded-md border bg-transparent px-2 py-1.5 font-mono text-xs" />
              ) : (
                <div className="relative flex-1">
                  <Input id={id} type={f.secret && !shown[f.name] ? "password" : "text"} autoComplete="new-password"
                         placeholder={mask ? (f.secret ? "•••••••• (leave blank to keep)" : `${mask} (leave blank to keep)`) : ""}
                         value={values[f.name] ?? ""} onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
                         className={f.secret ? "pr-9" : ""} />
                  {f.secret && (
                    <button type="button" aria-label={shown[f.name] ? "Hide" : "Show"} onClick={() => setShown((s) => ({ ...s, [f.name]: !s[f.name] }))}
                            className="absolute right-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground">
                      {shown[f.name] ? <EyeOff className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
                    </button>
                  )}
                </div>
              )}
              {mask && !f.required && (
                <Button type="button" variant="outline" size="icon" title={`Clear ${f.label}`} aria-label={`Clear ${f.label}`}
                        disabled={save.isPending} onClick={() => save.mutate({ [f.name]: null })}>
                  <XIcon className="h-4 w-4" />
                </Button>
              )}
            </div>
            {f.help && <p className="text-xs text-muted-foreground">{f.help}</p>}
          </div>
        );
      })}
      <div className="flex items-center justify-between gap-2">
        {state.set && !connection.broughtOver ? (
          <Button type="button" variant="ghost" size="sm" disabled={forget.isPending} onClick={() => forget.mutate()}>Forget {name.toLowerCase()}</Button>
        ) : <span />}
        <Button type="button" disabled={save.isPending || Object.keys(typed).length === 0} onClick={() => save.mutate(typed)}>
          {save.isPending ? "Saving…" : `Save ${name.toLowerCase()}`}
        </Button>
      </div>
    </div>
  );
}
