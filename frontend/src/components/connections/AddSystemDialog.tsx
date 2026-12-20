"use client";

/**
 * Add any other system, in three steps: paste the link to the system's API documentation and say what the apps
 * should do with it; review what Forge read (how it signs in, the address, each action it found — tick the ones the
 * apps need); save. The parent then connects it like any built-in system: keys for Test and Live, then Test.
 *
 * Plan: docs/plans/2026-12-19-connections.md (phase 3).
 */
import { useMemo, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, BookOpen, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { customConnectorsApi, type Draft, type DraftAction } from "@/lib/customConnectors";

const message = (err: unknown) => (err instanceof Error ? err.message : "unknown error");

export function AddSystemDialog({ orgId, onClose, onSaved }: {
  orgId: string;
  onClose: () => void;
  /** The new connector's id: the parent connects it. */
  onSaved: (connectorId: string) => void;
}) {
  const [docsUrl, setDocsUrl] = useState("");
  const [wanted, setWanted] = useState("");
  const [draft, setDraft] = useState<Draft | null>(null);
  const [name, setName] = useState("");
  const [does, setDoes] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [ticked, setTicked] = useState<Set<string>>(new Set());

  const propose = useMutation({
    mutationFn: () => customConnectorsApi.propose(orgId, docsUrl.trim(), wanted.trim()),
    onSuccess: (d) => {
      setDraft(d);
      setName(d.data.name);
      setDoes(d.data.does);
      setBaseUrl(d.data.base_url);
      setTicked(new Set(d.data.actions.filter((a) => a.suggested).map((a) => a.id)));
    },
  });
  const save = useMutation({
    mutationFn: () => customConnectorsApi.save(orgId, {
      draftId: draft!.id, actions: [...ticked],
      data: { ...draft!.data, name: name.trim() || draft!.data.name, does: does.trim(), base_url: baseUrl.trim() },
    }),
    onSuccess: (r) => onSaved(r.connectorId),
  });

  const typed = useMemo(() => (draft?.data.fields ?? []).filter((f) => !f.obtained), [draft]);
  const toggle = (id: string) => setTicked((old) => {
    const next = new Set(old);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent data-add-system="" className="max-h-[90vh] max-w-3xl overflow-y-auto" onOpenAutoFocus={(e) => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle>Add any other system</DialogTitle>
          <DialogDescription>
            {draft
              ? "Check what Forge read, and tick what the apps should be able to do. Nothing is connected until you add its keys."
              : "Paste the link to the system's API documentation. Forge reads it and proposes how to connect, for you to check."}
          </DialogDescription>
        </DialogHeader>

        {!draft && (
          <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (docsUrl.trim()) propose.mutate(); }}>
            <label className="block text-sm font-medium">
              API documentation link
              <Input data-docs-url="" className="mt-1" type="url" required placeholder="https://developer.example.com/api"
                     value={docsUrl} onChange={(e) => setDocsUrl(e.target.value)} />
              <span className="mt-1 block text-xs font-normal text-muted-foreground">
                The reference page, or its OpenAPI (Swagger) file. Only this site is read.
              </span>
            </label>
            <label className="block text-sm font-medium">
              What should the apps do with it? <span className="font-normal text-muted-foreground">(optional)</span>
              <Textarea data-wanted="" className="mt-1" rows={2} placeholder="e.g. add each new hire as a contact, and send them a text"
                        value={wanted} onChange={(e) => setWanted(e.target.value)} />
            </label>
            {propose.isError && <p role="alert" className="text-sm text-red-600">{message(propose.error)}</p>}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
              <Button type="submit" disabled={!docsUrl.trim() || propose.isPending}>
                <BookOpen className="mr-1.5 h-4 w-4" /> {propose.isPending ? "Reading the documentation…" : "Read it"}
              </Button>
            </div>
          </form>
        )}

        {draft && (
          <div className="space-y-6" data-review="">
            {draft.problems.length > 0 && (
              <ul data-problems="" className="space-y-1 rounded-lg bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950/40 dark:text-amber-200">
                {draft.problems.map((p) => (
                  <li key={p} className="flex gap-2"><AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" /> {p}</li>
                ))}
              </ul>
            )}
            <div className="grid gap-4 md:grid-cols-2">
              <label className="block text-sm font-medium">Name
                <Input className="mt-1" value={name} onChange={(e) => setName(e.target.value)} aria-label="Name" />
              </label>
              <label className="block text-sm font-medium">Address of the service
                <Input className="mt-1" value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} aria-label="Address of the service" />
              </label>
              <label className="block text-sm font-medium md:col-span-2">What it does
                <Input className="mt-1" value={does} onChange={(e) => setDoes(e.target.value)} aria-label="What it does" />
              </label>
            </div>

            <section data-sign-in="" className="rounded-lg border p-3 text-sm">
              <h3 className="font-medium">How it signs in</h3>
              <p className="text-muted-foreground">{draft.signIn.words}</p>
              {typed.length > 0 && (
                <p className="mt-1">Asks for: {typed.map((f) => f.label).join(", ")}{typed.some((f) => f.secret) && " (kept encrypted)"}</p>
              )}
              {draft.signIn.scopes.length > 0 && (
                <p className="mt-1 text-muted-foreground">Permissions: only those the ticked actions need, from {draft.signIn.scopes.join(", ")}.</p>
              )}
              <p className="mt-1 text-muted-foreground" data-test-call="">
                {draft.test ? <>Tested with a harmless call: <code>{draft.test.method} {draft.test.path || "/"}</code></>
                            : "The documentation gives no harmless call to test with: the first action proves it."}
              </p>
            </section>

            <section>
              <div className="mb-2 flex items-baseline justify-between">
                <h3 className="text-sm font-medium">What the apps can do with it</h3>
                <span className="text-xs text-muted-foreground">{ticked.size} of {draft.data.actions.length} ticked</span>
              </div>
              {draft.data.actions.length === 0 && <p className="text-sm text-muted-foreground">Forge found nothing it can call in this documentation.</p>}
              <ul className="divide-y rounded-lg border">
                {draft.data.actions.map((a) => <ActionRow key={a.id} a={a} ticked={ticked.has(a.id)} onToggle={() => toggle(a.id)} />)}
              </ul>
            </section>

            {save.isError && <p role="alert" className="text-sm text-red-600">{message(save.error)}</p>}
            <div className="flex justify-between gap-2">
              <Button type="button" variant="outline" onClick={() => { setDraft(null); propose.reset(); }}>Back</Button>
              <div className="flex gap-2">
                <Button type="button" variant="outline" onClick={onClose}>Cancel</Button>
                <Button type="button" disabled={!ticked.size || save.isPending} onClick={() => save.mutate()}>
                  <Check className="mr-1.5 h-4 w-4" /> {save.isPending ? "Saving…" : "Save and connect"}
                </Button>
              </div>
            </div>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function ActionRow({ a, ticked, onToggle }: { a: DraftAction; ticked: boolean; onToggle: () => void }) {
  return (
    <li data-action={a.id} className="flex gap-3 p-3">
      <input type="checkbox" className="mt-1 h-4 w-4" checked={ticked} onChange={onToggle} aria-label={a.name} />
      <div className="min-w-0 flex-1 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium">{a.name}</span>
          {a.writes ? <Badge variant="secondary" data-writes="">Changes something</Badge> : <Badge variant="outline">Reads only</Badge>}
          {a.suggested && <Badge variant="outline" data-suggested="">Matches what you said</Badge>}
        </div>
        {a.does && <p className="text-muted-foreground">{a.does}</p>}
        {a.inputs.length > 0 && (
          <p className="mt-0.5 text-xs text-muted-foreground">
            Needs: {a.inputs.map((i) => i.label + (i.required ? "" : " (optional)")).join(", ")}
          </p>
        )}
        <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">{a.method} {a.path}</p>
      </div>
    </li>
  );
}
