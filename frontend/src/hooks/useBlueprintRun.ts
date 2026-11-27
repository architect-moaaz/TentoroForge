"use client";

/**
 * The Blueprint engine's run, as React state.
 *
 * `POST /api/projects/{id}/generate/blueprint` has streamed a complete SDLC
 * feed since it was written — `started`, `plan`, `node:start`, `node:done`,
 * `forecast`, `usage`, `done`, `error` — and nothing has ever consumed it. The
 * product UI drives `routers/generate.py`, which does not import
 * `services.blueprint` at all, so the 20-node DAG, its verification edges and
 * its projections were unreachable from anything a user touches (§1, §115).
 * This hook is the reader that closes that gap.
 *
 * Two units, never conflated. `nodesDone/nodesTotal` is progress through the
 * graph; `callsDone` counts executor calls, which a fan-out node multiplies —
 * `page_layouts` alone makes one call per page. Reporting calls as nodes is
 * what made an earlier progress bar read "44 of 22" and keep climbing.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { describeRefusal } from "@/lib/spend-refusal";

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";

/** Idle answers to tolerate before a recovery concludes the run is really over
 *  — four polls, so about sixteen seconds of asking. */
const IDLE_POLLS_BEFORE_GIVING_UP = 4;

/** What the orchestrator says about one node, as the run unfolds. */
/**
 * A node's outcome. `skipped` and `blocked` are NOT failures: a paused run
 * skips every node it had not reached ("paused: stopped by the person") and
 * the next build continues from there, which is what the panel's own banner
 * promises. Folding them into `failed` drew a red cross on all 28 nodes of a
 * build the person had simply stopped (forge-v3, 2026-11-02).
 */
export type NodeState =
  | "waiting" | "running" | "done" | "failed" | "skipped" | "blocked";

export interface RunNode {
  key: string;
  state: NodeState;
  /** Fan-out nodes report the subject they are working on (a page id). */
  subject?: string;
  /** Executor calls attributed to this node — >1 only for fan-out. */
  calls: number;
}

export interface RunForecast {
  requirements?: number;
  pages?: number;
  entities?: number;
  workflows?: number;
  businessRules?: number;
  apis?: number;
  [k: string]: number | undefined;
}

export interface RunUsage {
  nodes?: number;
  tokens?: number;
  cost_usd?: number;
  elapsed_s?: number;
  [k: string]: unknown;
}

/** One event as it arrived, so nothing the engine says is invisible. */
export interface RunEvent {
  seq: number;
  event: string;
  detail: string;
}

/**
 * One thing that happened to one subject of one node — the grain the run
 * panel's level map draws: a page landing, the reviewer's verdict on it, a
 * repair round, a retry, a wait on the API. Kept structured beside the
 * `events` summaries so the map is derived, never guessed from text.
 */
export interface RunMoment {
  kind: "subject" | "verdict" | "repair" | "unrepaired" | "retry" | "stalled" | "paused" | "look";
  node: string;
  subject: string;
  ok?: boolean;
  findings?: number;
  attempt?: number;
  of?: number;
  reason?: string;
  /** What landed, in a line ("Doctor — 9 fields: name, specialization…"). */
  summary?: string;
  /** A page looked at as it was written: the reviewer's score and pictures. */
  look?: RunLook;
}

export interface RunLook {
  route: string;
  attempt: number;
  score: number;
  verdict: "pass" | "revise";
  issues: string[];
  broken: number;
  /** Which screenshots exist — fetched by name from the looks endpoint. */
  shots: string[];
}

/**
 * One line of Smith working, as it worked.
 *
 * `reasoning` is the model thinking. `step` is deterministic work naming
 * itself — "Regenerating the frontend" — which is not something anybody
 * thought, and rendering the two alike would be a small lie told on every
 * turn. §111 wants build progress shown as observable status; `node` carries
 * the DAG key so a step can be labelled from the same table the stage list
 * uses.
 */
export interface RunThought {
  kind: "reasoning" | "step";
  text: string;
  node?: string;
}

/**
 * A field Smith asks the person to fill in the chat — a key, say. It names the integration
 * row to write and what to say after; it never holds a value, and the panel sends what is
 * typed straight to that row instead of into the conversation.
 */
export interface SecretField {
  provider: string;
  key: string;
  label: string;
  placeholder?: string;
  /** The words sent as the next turn once the value is stored. */
  saved: string;
  /** The submit button's words; "Save key" when absent. */
  action?: string;
  /** The value is already stored: ask only for `extra` and store nothing. */
  skipSave?: boolean;
  /**
   * A second, plain (not secret) field asked for with the value — a link, say. What is typed
   * is sent in the next turn after `saved` (`"<saved>: <typed>"`): it is not a secret, so it
   * may be part of the conversation, unlike the value above.
   */
  extra?: { label: string; placeholder?: string };
  /**
   * The person may sign in to this service instead of pasting a key ("figma": Connect Figma).
   * Once connected the key field is not asked for: their own sign-in is what reads.
   */
  connect?: "figma";
}

/** Something Smith said, in the order it said it. */
export interface RunMessage {
  text: string;
  options?: string[];
  diffSummary?: string;
  /** The server's word for the message: "progress" is a line said while a
   *  turn runs, drawn quieter than an answer. */
  status?: string;
  secret?: SecretField;
  /** The build waits for the owner to choose the app's payment gateways. */
  paymentChoice?: boolean;
}

/**
 * Smith's post-build render review, live. The screenshots it took, the vision
 * critic's analysis, and which pages it is re-composing — the utility window
 * that comes up while Smith looks at what it built and narrates in chat.
 * `null` until a review starts; carries no history (it means something only
 * while it is happening), so it is never rebuilt from the run registry.
 */
export interface ReviewShot { route: string; image: string }
export interface ReviewFinding {
  route: string; kind: string; severity: string; note: string;
}
export interface ReviewState {
  phase: "start" | "shots" | "analysis" | "fixing" | "done";
  active: boolean;
  round: number;
  shots: ReviewShot[];
  findings: ReviewFinding[];
  fixing: string[];
  converged?: boolean;
  recomposed?: string[];
  remaining?: string[];
  /** The address of the live picture of the server's browser while the journeys are walked (pictures in a row), else unset. */
  live?: string;
}

export interface BlueprintRun {
  /** Smith's own words — it decides what to do, and says so. */
  messages: RunMessage[];
  /**
   * How Smith got to what it said, while it is getting there.
   *
   * A turn that composes a screen runs for a minute behind a single
   * `message`, and until it lands the panel shows a spinner — a long turn and
   * a stuck one look exactly alike. These arrive as the model produces them.
   *
   * Cleared per run, not accumulated across the conversation: this is the
   * reasoning behind the turn in flight, and the transcript keeps only what
   * Smith actually said.
   */
  thoughts: RunThought[];
  /** Every event, in order. The engine's own account of the run. */
  events: RunEvent[];
  /** The moments the level map draws (see `RunMoment`), in order. */
  moments?: RunMoment[];
  /** The plan's concurrency levels — the nodes that may run side by side. */
  levels?: string[][];
  /** Ordered as the orchestrator planned them, not as they finish. */
  nodes: RunNode[];
  nodesDone: number;
  nodesTotal: number;
  callsDone: number;
  /** Nodes the orchestrator skipped because they were already complete (§72). */
  alreadyComplete: string[];
  awaitingApproval: boolean;
  /**
   * Pages the run declared and never composed — routes that will 404.
   *
   * Every node can complete and a page still have no layout: composition is
   * per-page, and a page that fails is one the run carries on without. The
   * outcome said "built" and the route was simply absent until somebody
   * opened it.
   */
  unbuilt: { page?: string; detail?: string }[];
  forecast: RunForecast | null;
  usage: RunUsage | null;
  status: "idle" | "running" | "complete" | "error";
  error: string | null;
  /** Smith's live render review, or null when none is happening. */
  review: ReviewState | null;
  /**
   * The stage name a REATTACHED run is on, when this client did not watch the
   * stream that produced it and so has no `nodes` to read a label from.
   */
  reattachedStage?: string | null;
  /** How long the reattached run has ACTUALLY been going, per the server. */
  reattachedElapsedMs?: number | null;
  /**
   * THE CHECKS AFTER A HAND-OVER. The application is built and in use; the
   * engine is opening every page, route, process and rule as each kind of
   * person and fixing what is red. Its own phase, never `status: "running"`:
   * a panel that said "Building…" over a handed-over app was lying.
   */
  checks?: RunChecks | null;
}

export interface RunChecks {
  active: boolean;
  phase: string;
  scorecard?: Record<string, { total: number; green: number; red: number; untried: number }>;
}

const EMPTY: BlueprintRun = {
  messages: [],
  thoughts: [],
  events: [],
  nodes: [],
  nodesDone: 0,
  nodesTotal: 0,
  callsDone: 0,
  alreadyComplete: [],
  awaitingApproval: false,
  unbuilt: [],
  forecast: null,
  usage: null,
  status: "idle",
  error: null,
  review: null,
};

export interface StartOptions {
  description: string;
  /** Earlier turns, oldest first — what Smith asked and what was answered. */
  history?: Array<{ role: "user" | "smith"; text: string }>;
  domain?: string;
  /** §14 — text of documents the user supplied rather than typed. */
  evidence?: string[];
  /** §25 — false stops after the definition and waits to be accepted. */
  approved?: boolean;
  defineOnly?: boolean;
  /** Start over rather than resuming an existing Blueprint. */
  fresh?: boolean;
  /**
   * Which review `approved` answers: `requirements` locks them and works out
   * the product model; `product_model` builds. Omitted, the open one.
   */
  gate?: "requirements" | "product_model";
  /** At the product model's review: the modules to build. Omitted is all. */
  modules?: string[] | null;
  /** Requirements documents attached to this message (BRD, PRD as .docx/.pdf/.md/.txt),
   *  already uploaded and read; the server adds their text to the evidence. */
  attachmentIds?: string[];
}

/**
 * The live picture after a reload. The stream said where the picture is once; a page that was reloaded (or whose stream
 * dropped) never heard it, so the run's snapshot says it again. `live` is the address path the server gives while the
 * picture exists, none when it does not: the picture is put back, or taken away when it has ended.
 */
export function foldLive(prev: BlueprintRun, live: string | undefined): BlueprintRun {
  if (live) {
    return prev.review?.live?.endsWith(live) ? prev : reduce(prev, "review", { phase: "live", view: live });
  }
  return prev.review?.live ? reduce(prev, "review", { phase: "live_ended" }) : prev;
}

export function useBlueprintRun(projectId: string | null) {
  const [run, setRun] = useState<BlueprintRun>(EMPTY);
  const abortRef = useRef<AbortController | null>(null);
  // True while this hook is driving its own stream. A reattached run must not
  // be overwritten by polling, and polling must stop the moment we start one.
  const ownStreamRef = useRef(false);
  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pollCancelRef = useRef(false);
  // WHY WE STOPPED READING, HELD BACK RATHER THAN SHOWN. A stream that dies
  // mid-run is not a run that died: the DAG is detached server-side and keeps
  // going with nobody listening, which is the whole reason polling exists. So
  // the reason is kept here and only surfaced if polling turns out to have
  // nothing to track — otherwise the user is told a working build failed.
  const dropReasonRef = useRef<string | null>(null);
  // Consecutive polls that found nothing while recovering. "Idle" is not proof
  // the run is over — the registry lives in ONE backend process, so a backend
  // serving this endpoint from more than one worker answers idle from whichever
  // worker did not start the run. Ask a few times before believing it.
  const idlePollsRef = useRef(0);

  // REATTACH BY POLLING. The run's progress arrives over SSE, but that stream
  // is not the only way it reaches the panel: a reload, an expired-then-restored
  // session, OR a stream that simply dropped mid-run (a proxy idle-timeout, a
  // sleep, a flaky network) all leave the DAG running server-side with nobody
  // listening. The registry keeps every node's state from the same events this
  // reducer folds, so polling `/run` rebuilds the true state and keeps it
  // current until the run is no longer active — this is what makes the status
  // reliable when the stream is not.
  const pollOnce = useCallback(async () => {
    if (!projectId || pollCancelRef.current || ownStreamRef.current) return;
    try {
      const snap = await api.get<{
        active?: boolean;
        phase?: string;
        stage?: string | null;
        nodesDone?: number;
        nodesTotal?: number;
        callsDone?: number;
        nodes?: { key: string; state: NodeState; subject?: string; calls?: number }[];
        moments?: ({ event: string } & Record<string, unknown>)[];
        elapsedMs?: number;
        awaitingApproval?: boolean;
        status?: string;
        error?: string | null;
        checks?: RunChecks | null;
        live?: string;
      }>(`/api/projects/${projectId}/run`);
      if (pollCancelRef.current || ownStreamRef.current) return;
      setRun((prev) => foldLive(prev, snap.live));

      // THE APPLICATION IS HANDED OVER; THE CHECKS GO ON. Either worker says so
      // — the one that ran the build through its registry (`checks`), the other
      // through the checks' own ledger (`phase: "checking"`). Neither is a build
      // in flight: the run stays complete, the input stays open, the strip says
      // what is being checked, and the transcript is re-read for what the
      // checks say. Polled slowly; nothing here is a step bar.
      const checking = snap.phase === "checking" || Boolean(snap.checks?.active);
      if (checking) {
        idlePollsRef.current = 0;
        dropReasonRef.current = null;
        setRun((prev) => ({
          ...prev,
          status: prev.status === "running" ? "complete" : prev.status,
          checks: {
            active: true,
            phase: snap.checks?.phase ?? "checking",
            scorecard: snap.checks?.scorecard ?? prev.checks?.scorecard,
          },
          error: null,
        }));
        pollTimerRef.current = setTimeout(pollOnce, 8000);
        return;
      }
      if (snap.active) {
        idlePollsRef.current = 0;
        dropReasonRef.current = null;
        setRun((prev) => ({
          ...prev,
          nodesDone: snap.nodesDone ?? 0,
          nodesTotal: snap.nodesTotal ?? 0,
          callsDone: snap.callsDone ?? prev.callsDone,
          nodes:
            Array.isArray(snap.nodes) && snap.nodes.length > 0
              ? snap.nodes.map((n) => ({
                  key: n.key,
                  state: n.state,
                  subject: n.subject,
                  calls: n.calls ?? 0,
                }))
              : prev.nodes,
          awaitingApproval: Boolean(snap.awaitingApproval),
          reattachedStage: snap.stage ?? null,
          reattachedElapsedMs: snap.elapsedMs ?? null,
          // THE MAP COMES BACK WITH THE COUNTS. The registry keeps the moments
          // the level map is drawn from; a page that loads mid-build gets
          // its cells, verdicts and looks, not just "14 of 31".
          ...(Array.isArray(snap.moments) && snap.moments.length > (prev.moments?.length ?? 0)
            ? { moments: snap.moments.map((m) => momentOf(m.event, m)).filter((m): m is RunMoment => m !== null) }
            : {}),
          status: "running",
          // Polling took over — a stream that dropped is no longer an error.
          error: null,
        }));
        pollTimerRef.current = setTimeout(pollOnce, 4000);
      } else if (snap.status === "error") {
        idlePollsRef.current = 0;
        dropReasonRef.current = null;
        setRun((prev) => ({ ...prev, status: "error", error: snap.error ?? null }));
      } else if (snap.status === "complete") {
        idlePollsRef.current = 0;
        dropReasonRef.current = null;
        setRun((prev) =>
          prev.checks?.active
            ? { ...prev, checks: { ...prev.checks, active: false, phase: snap.checks?.phase ?? "done" } }
            : prev,
        );
        // Apply the FINAL node states the snapshot carries — every node done,
        // preview included. Flipping only `status` left the last active poll's
        // nodes frozen, and that poll caught the run on its last node
        // (`preview`) still running, so the panel stayed stuck at preview after
        // the run had actually ended.
        setRun((prev) =>
          prev.status === "running"
            ? {
                ...prev,
                nodes:
                  Array.isArray(snap.nodes) && snap.nodes.length > 0
                    ? snap.nodes.map((n) => ({
                        key: n.key,
                        state: n.state,
                        subject: n.subject,
                        calls: n.calls ?? 0,
                      }))
                    : prev.nodes,
                nodesDone: snap.nodesDone ?? prev.nodesDone,
                nodesTotal: snap.nodesTotal ?? prev.nodesTotal,
                callsDone: snap.callsDone ?? prev.callsDone,
                awaitingApproval: Boolean(snap.awaitingApproval),
                status: "complete",
                // The `review` events never reach a polling client (the run
                // registry does not carry them), so a review window caught
                // mid-phase would spin forever after the run ended. Settle it.
                review: finalizeReview(prev.review),
              }
            : prev,
        );
      } else if (dropReasonRef.current) {
        // NOTHING TO TRACK — or nobody who knows about it answered. We are here
        // because a stream dropped out from under a run that was in flight, so
        // one idle answer is not enough to call it over: a restarted backend,
        // a poll that raced the registry, or a second worker process all look
        // exactly like this. Keep asking for a short while.
        idlePollsRef.current += 1;
        if (idlePollsRef.current < IDLE_POLLS_BEFORE_GIVING_UP) {
          pollTimerRef.current = setTimeout(pollOnce, 4000);
          return;
        }
        // It really is gone. NOW the drop is worth reporting — and it is the
        // only account the user will get of why the run stopped.
        const reason = dropReasonRef.current;
        dropReasonRef.current = null;
        idlePollsRef.current = 0;
        setRun((prev) =>
          prev.status === "running" ? { ...prev, status: "error", error: reason } : prev,
        );
      }
    } catch {
      // A project with no run answers plainly; a transient failure is retried
      // rather than surfaced — the panel must not flicker to an error because
      // one poll missed.
      if (!pollCancelRef.current && !ownStreamRef.current) {
        pollTimerRef.current = setTimeout(pollOnce, 4000);
      }
    }
  }, [projectId]);

  // Hand control back to polling — the stream dropped or detached, but the run
  // is (or may be) still going. Clears any pending poll and starts a fresh one.
  const resumePolling = useCallback(() => {
    ownStreamRef.current = false;
    if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
    void pollOnce();
  }, [pollOnce]);

  useEffect(() => {
    if (!projectId) return;
    pollCancelRef.current = false;
    void pollOnce();
    return () => {
      pollCancelRef.current = true;
      if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
    };
  }, [projectId, pollOnce]);

  // CATCH UP WHEN THE TAB WAKES. `smith/chat` streams the build over one
  // connection; Chrome suspends a backgrounded/asleep tab's network I/O
  // (net::ERR_NETWORK_IO_SUSPENDED), dropping the stream — and a suspended tab
  // also throttles/pauses the 4s poll timer, so after a wake the run can sit
  // stale for seconds (or look stuck) before the poll catches it up. On the tab
  // becoming visible or the browser reporting `online`, poll once immediately.
  // Safe: `pollOnce` no-ops while a live stream is still owned (its own guard),
  // and only advances state once polling has taken over from a dropped stream.
  useEffect(() => {
    if (!projectId) return;
    const onWake = () => {
      if (typeof document !== "undefined" && document.visibilityState !== "visible") return;
      if (pollTimerRef.current) clearTimeout(pollTimerRef.current);
      void pollOnce();
    };
    document.addEventListener("visibilitychange", onWake);
    window.addEventListener("online", onWake);
    return () => {
      document.removeEventListener("visibilitychange", onWake);
      window.removeEventListener("online", onWake);
    };
  }, [projectId, pollOnce]);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    ownStreamRef.current = false;
    dropReasonRef.current = null;
    idlePollsRef.current = 0;
    // AND THE WORK ITSELF. Closing the stream only stopped the watching; the
    // build ran on, unseen (forge-v3, 2026-10-10). The engine ends the build
    // at its next step, hands over what is built, or ends the checks at
    // their next page. Fire-and-forget: the poll reports what happened.
    if (projectId) {
      void api.post(`/api/projects/${projectId}/build/stop`, {}).catch(() => {
        /* a stop that did not reach the engine is reported by the next poll */
      });
    }
  }, [projectId]);

  const start = useCallback(
    async (opts: StartOptions) => {
      if (!projectId) {
        setRun({ ...EMPTY, status: "error", error: "No project selected." });
        return;
      }
      stop();
      const ctrl = new AbortController();
      abortRef.current = ctrl;
      ownStreamRef.current = true;
      setRun({ ...EMPTY, status: "running" });

      const token =
        typeof window !== "undefined" ? localStorage.getItem("token") : null;
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
        Accept: "text/event-stream",
      };
      if (token) headers["Authorization"] = `Bearer ${token}`;

      let res: Response;
      try {
        res = await fetch(
          // SMITH DECIDES, NOT THIS HOOK. The routing — first build, consult
          // the architect, does a verdict start the graph — used to live in
          // the panel, where a second client would have to reimplement it.
          // §6 puts it in Smith; this reads one stream and renders it.
          `${API_BASE}/api/projects/${projectId}/smith/chat`,
          {
            method: "POST",
            headers,
            credentials: "include",
            signal: ctrl.signal,
            body: JSON.stringify({
              message: opts.description,
              // §8 layer 1. Smith asks "is that right?" and the next request
              // used to arrive as the bare word "yes" — nothing for it to be
              // a yes to, so it asked what the message meant. The server
              // persists no turn, so the transcript this client is already
              // holding is the only place the exchange exists.
              history: opts.history ?? [],
              approved: opts.approved ?? false,
              // §14 — text of documents supplied with the brief. Carried on
              // every turn: the definition re-reads the whole brief each time.
              // Files attached in the composer travel as attachment_ids.
              evidence: opts.evidence ?? [],
              ...(opts.attachmentIds?.length ? { attachment_ids: opts.attachmentIds } : {}),
              ...(opts.gate ? { gate: opts.gate } : {}),
              ...(opts.modules ? { modules: opts.modules } : {}),
            }),
          },
        );
      } catch (e) {
        // RELEASE THE CLAIM ON THE WAY OUT. `pollOnce` refuses to run while this
        // hook owns a stream; leaving the flag set on an early return silenced
        // polling for the life of the page, so nothing recovered and nothing
        // tried to — the panel sat on its error until the user reloaded.
        ownStreamRef.current = false;
        if (ctrl.signal.aborted) return;
        setRun((r) => ({ ...r, status: "error", error: String(e) }));
        return;
      }

      // A redirect is not a result. An expired session answers 307 to /login
      // and `fetch` follows it, so `res.ok` is true and the body is HTML —
      // which parses as zero events and looks exactly like a run that did
      // nothing. The same blindness cost a generated app its form submits.
      if (res.redirected || !res.ok || !res.body) {
        ownStreamRef.current = false;
        // A refusal at the door (402) comes with its reasons in the body —
        // the administrator's words, shown as they are.
        const body = res.ok ? null : await res.json().catch(() => null);
        const detail = typeof body?.detail === "string" ? body.detail : null;
        setRun((r) => ({
          ...r,
          status: "error",
          error: res.redirected
            ? `Not signed in — the request was redirected to ${res.url}.`
            : describeRefusal(res.status, detail, `The engine refused the run (HTTP ${res.status}).`),
        }));
        return;
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let currentEvent = "";
      // A terminal `done` means the turn is genuinely over; anything else that
      // ends the stream is a drop, and the run may still be going.
      let gotTerminal = false;

      const apply = (event: string, data: Record<string, unknown>) => {
        if (event === "done" && data.status === "timeout") {
          // The turn was released because it ran long — but the DAG is STILL
          // running server-side. Do not mark it complete; hand back to polling,
          // which tracks it to the real end and updates the panel the whole way.
          gotTerminal = true;
          resumePolling();
          return;
        }
        if (event === "done") {
          gotTerminal = true;
          // A HAND-OVER WITH CHECKS PENDING: the turn is over, the checks run
          // on in the background and speak through the registry and the
          // transcript — poll for them.
          if ((data as { checks?: { pending?: boolean } }).checks?.pending) {
            setTimeout(() => resumePolling(), 1500);
          }
        }
        setRun((prev) => reduce(prev, event, data));
        // The Foundry is not told from here: it reads every job's ledger itself
        // (`virtual-office/feed.ts`), this build included.
      };

      try {
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() || "";
          for (const line of lines) {
            if (line.startsWith(":")) continue;
            if (line.startsWith("event:")) {
              currentEvent = line.slice(6).trim();
            } else if (line.startsWith("data:") && currentEvent) {
              try {
                apply(currentEvent, JSON.parse(line.slice(5).trim()));
              } catch {
                /* a partial frame — the next chunk completes it */
              }
              currentEvent = "";
            }
          }
        }
      } catch (e) {
        if (ctrl.signal.aborted) {
          ownStreamRef.current = false;
          return;
        }
        // THE STREAM DIED, NOT THE RUN. `reader.read()` rejects when the
        // connection is cut under it — a proxy that caps how long one request
        // may live, a suspended tab, a network that blinked. That is the SAME
        // situation as the clean-EOF case below, and it was the common one:
        // calling it an error froze the panel on "TypeError: network error"
        // over a build that ran happily to completion, and nothing polled
        // afterwards because the stream claim above was never released.
        dropReasonRef.current =
          `The connection to the engine dropped (${String(e)}) and could not be picked back up.`;
        resumePolling();
        return;
      }

      // The stream ended without a terminal `done`: the connection dropped
      // mid-run (proxy idle-timeout, sleep, flaky network). The DAG is almost
      // certainly still running, so DO NOT call it an error and DO NOT leave the
      // panel frozen at the last event — hand back to polling, which reads the
      // registry and tracks the run to its real end. This is the fix for a
      // status that used to stop updating whenever the stream blinked.
      if (!gotTerminal) {
        dropReasonRef.current =
          "The connection to the engine ended before the run said how it finished.";
        resumePolling();
      }
    },
    [projectId, stop, resumePolling],
  );

  return { run, start, stop };
}

/** Close out a review left mid-phase. The render review streams its phases —
 *  shots, analysis, fixing, done — over the same connection as everything else;
 *  a long re-compose drops the stream, the panel falls back to polling the run
 *  registry (which carries node state but NOT `review` events), and the window
 *  never receives its terminal `review:done`, so it spins on "fixing… round 2"
 *  forever even though the turn ended. When the run itself completes, settle the
 *  window: stop the spinner, mark it done, keep it up only if it did work. */
export function finalizeReview(review: ReviewState | null): ReviewState | null {
  if (!review || (review.phase === "done" && !review.live)) return review;
  // A live picture of a run that is over is a picture of nothing: it goes with the run.
  return { ...review, phase: "done", fixing: [], live: undefined, active: review.round > 0 };
}

/** One event → the next run state. Pure, so the reducer is testable alone. */
export function reduce(
  prev: BlueprintRun,
  event: string,
  data: Record<string, unknown>,
): BlueprintRun {
  // Recorded FIRST and unconditionally. A reducer that only keeps what it
  // understands makes an unrecognised event indistinguishable from one that
  // never arrived — and the engine is free to emit more than this file knows.
  prev = {
    ...prev,
    events: [
      ...prev.events,
      { seq: prev.events.length, event, detail: describe(event, data) },
    ],
  };
  const moment = momentOf(event, data);
  if (moment) prev = { ...prev, moments: [...(prev.moments ?? []), moment] };

  switch (event) {
    case "started":
      return { ...prev, status: "running" };

    case "thought":
      // Smith's reasoning, as it arrives. Not folded into `messages`: it is
      // how the answer was reached, not part of the conversation, and the
      // server does not write it to the transcript either.
      // A blank step is nothing, and a blank OPENING fragment is nothing —
      // but a reasoning fragment that is only a space or a newline in the
      // middle of a stream is part of the text: dropping it ran the words on
      // either side together once the fragments were joined for display.
      {
        const text = String(data.text ?? "");
        const prior = prev.thoughts[prev.thoughts.length - 1];
        const midStream = data.kind !== "step" && prior?.kind === "reasoning";
        if (midStream ? !text : !text.trim()) return prev;
      }
      return {
        ...prev,
        thoughts: [...prev.thoughts, {
          kind: data.kind === "step" ? "step" : "reasoning",
          text: String(data.text),
          node: String(data.node ?? "") || undefined,
        }],
      };

    case "message":
      // What Smith is doing, in its words. `asked` turns arrive this way too,
      // carrying the options §16 wants offered instead of a guess.
      //
      // The thinking that led here has served its purpose — the answer is now
      // on screen and says it better. Clearing keeps the reasoning from one
      // turn out of the next.
      return {
        ...prev,
        // A progress post ("Still at it (12 min): …") is not the answer: the
        // trail of steps the person is following stays until the turn ends.
        thoughts: data.status === "progress" ? prev.thoughts : [],
        messages: [...prev.messages, {
          text: String(data.text ?? ""),
          options: (data.options as string[]) ?? undefined,
          diffSummary: (data.diffSummary as string) || undefined,
          status: (data.status as string) || undefined,
          secret: (data.secret as SecretField) ?? undefined,
          // The build waits for the owner to choose how the app takes money.
          paymentChoice: data.paymentChoice ? true : undefined,
        }].filter((m) => m.text),
      };

    case "review": {
      // The live render review. Each phase folds into one running ReviewState
      // so the window is a single evolving view, not a stack of events.
      const phase = String(data.phase ?? "");
      const cur: ReviewState = prev.review ?? {
        phase: "start", active: true, round: 0,
        shots: [], findings: [], fixing: [],
      };
      if (phase === "start") {
        return { ...prev, review: {
          phase: "start", active: true, round: 0,
          shots: [], findings: [], fixing: [] } };
      }
      if (phase === "live") {
        // The browser's own picture, from the server, while the journeys are walked. It is not a phase of its own.
        const path = String(data.view ?? "");
        return { ...prev, review: { ...cur, active: true, live: path ? `${API_BASE}${path}` : undefined } };
      }
      if (phase === "live_ended") {
        return { ...prev, review: { ...cur, live: undefined } };
      }
      if (phase === "shots") {
        return { ...prev, review: {
          ...cur, phase: "shots", active: true, fixing: [],
          shots: (data.pages as ReviewShot[]) ?? [] } };
      }
      if (phase === "analysis") {
        return { ...prev, review: {
          ...cur, phase: "analysis", active: true,
          findings: (data.findings as ReviewFinding[]) ?? [] } };
      }
      if (phase === "fixing") {
        return { ...prev, review: {
          ...cur, phase: "fixing", active: true,
          round: cur.round + 1,
          fixing: (data.pages as string[]) ?? [] } };
      }
      if (phase === "done") {
        return { ...prev, review: {
          ...cur, phase: "done", live: undefined,
          // A review that found nothing, or could not run, closes itself; one
          // that did work stays up so the user can see what changed.
          active: !data.skipped && (cur.round > 0),
          fixing: [],
          converged: Boolean(data.converged),
          recomposed: (data.recomposed as string[]) ?? [],
          remaining: (data.remaining as string[]) ?? [] } };
      }
      return prev;
    }

    case "plan": {
      const keys = (data.nodes as string[]) ?? [];
      return {
        ...prev,
        nodes: keys.map((key) => ({ key, state: "waiting", calls: 0 })),
        nodesTotal: (data.total as number) ?? keys.length,
        levels: (data.levels as string[][]) ?? undefined,
        moments: [],
        alreadyComplete: (data.alreadyComplete as string[]) ?? [],
        awaitingApproval: Boolean(data.awaitingApproval),
      };
    }

    case "node:start":
      return {
        ...prev,
        nodes: prev.nodes.map((n) =>
          n.key === data.node ? { ...n, state: "running", subject: undefined } : n,
        ),
      };

    // ONE PAGE OF A FAN-OUT FINISHED; THE NODE HAS NOT. The stream reads the
    // run ledger, which says so in two different lines: a subject per page,
    // and one `node:done` when the node itself is complete. Ticking on the
    // first subject is what showed Page Design complete while fourteen more
    // pages were still composing.
    case "node:subject":
      return {
        ...prev,
        nodes: prev.nodes.map((n) =>
          n.key === data.node
            ? {
                ...n,
                state: "running",
                calls: n.calls + 1,
                // How many are finished — `index` is which one finished, and
                // subjects land out of order ("11 of 15", then "3 of 15").
                subject:
                  data.total && (data.done != null || data.index != null)
                    ? `${Math.min(Number(data.done ?? data.index), Number(data.total))} of ${data.total}`
                    : (data.subject as string | undefined),
              }
            : n,
        ),
        nodesDone: (data.nodesDone as number) ?? prev.nodesDone,
        nodesTotal: (data.nodesTotal as number) ?? prev.nodesTotal,
        callsDone: (data.callsDone as number) ?? prev.callsDone,
      };

    case "node:done":
      return {
        ...prev,
        nodes: prev.nodes.map((n) =>
          n.key === data.node ? { ...n, state: "done", subject: undefined } : n,
        ),
        nodesDone: (data.nodesDone as number) ?? prev.nodesDone,
        nodesTotal: (data.nodesTotal as number) ?? prev.nodesTotal,
        callsDone: (data.callsDone as number) ?? prev.callsDone,
      };

    case "node:failed":
    case "node:blocked":
    case "node:skipped": {
      // Each says something different and the person reads the difference:
      // failed is broken, blocked is waiting on something unmet, skipped is
      // "not run yet" — most often because the run was paused.
      const state: NodeState =
        event === "node:failed" ? "failed"
          : event === "node:blocked" ? "blocked"
          : "skipped";
      return {
        ...prev,
        nodes: prev.nodes.map((n) =>
          n.key === data.node ? { ...n, state, subject: undefined } : n,
        ),
      };
    }

    case "forecast":
      return { ...prev, forecast: data as RunForecast };

    case "usage":
      return { ...prev, usage: data as RunUsage };

    case "done": {
      const rep = (data.report ?? {}) as Record<string, unknown>;
      const awaiting = Boolean(data.awaitingApproval);
      return {
        ...prev,
        status: "complete",
        awaitingApproval: awaiting,
        unbuilt: (rep.unbuilt as BlueprintRun["unbuilt"]) ?? [],
        // A completed run (not a pause at the approval gate) has no node still
        // running. Mark any lingering one done so the panel never freezes on
        // the last node — `preview` — if its `node:done` was missed on a stream
        // that blinked just before the terminal event.
        nodes: awaiting
          ? prev.nodes
          : prev.nodes.map((n) =>
              n.state === "running" ? { ...n, state: "done", subject: undefined } : n,
            ),
        // The turn ended; a review still mid-phase never got its own terminal
        // event — settle it so its window stops spinning.
        review: awaiting ? prev.review : finalizeReview(prev.review),
      };
    }

    case "error":
      return {
        ...prev,
        status: "error",
        error: (data.message as string) ?? "The run failed.",
      };

    default:
      return prev;
  }
}


/** One line a person can read, per event. */
/** The structured moment an event is, or null when the map has no use for it. */
export function momentOf(event: string, data: Record<string, unknown>): RunMoment | null {
  const node = String(data.node ?? "");
  const subject = String(data.subject ?? "");
  const reason = data.reason != null ? String(data.reason) : undefined;
  switch (event) {
    case "node:subject":
      return { kind: "subject", node, subject, ok: Boolean(data.ok),
               ...(data.summary ? { summary: String(data.summary) } : {}) };
    case "page:look":
      return { kind: "look", node, subject, ok: data.verdict === "pass",
               look: { route: String(data.route ?? ""), attempt: Number(data.attempt ?? 1),
                       score: Number(data.score ?? 0), verdict: data.verdict === "pass" ? "pass" : "revise",
                       issues: Array.isArray(data.issues) ? (data.issues as unknown[]).map(String) : [],
                       broken: Number(data.broken ?? 0),
                       shots: Array.isArray(data.shots) ? (data.shots as unknown[]).map(String) : [] } };
    case "observer:verdict":
      return { kind: "verdict", node, subject, ok: Boolean(data.ok), findings: Number(data.findings ?? 0) };
    case "observer:repair":
      return { kind: "repair", node, subject, attempt: Number(data.round ?? 1), of: Number(data.of ?? 0), reason };
    case "observer:unrepaired":
      return { kind: "unrepaired", node, subject, reason };
    case "node:retry":
      return { kind: "retry", node, subject, attempt: Number(data.attempt ?? 0), of: Number(data.of ?? 0), reason };
    case "node:stalled":
      return { kind: "stalled", node, subject, reason };
    case "run:paused":
      return { kind: "paused", node: "", subject: "", reason };
    default:
      return null;
  }
}

function describe(event: string, data: Record<string, unknown>): string {
  switch (event) {
    case "started":
      return "Run started";
    case "plan": {
      const n = (data.nodes as string[])?.length ?? 0;
      const skipped = (data.alreadyComplete as string[])?.length ?? 0;
      return `Planned ${n} stage${n === 1 ? "" : "s"}` +
        (skipped ? ` · ${skipped} already complete` : "");
    }
    case "node:start":
      return `${data.node}${data.subject ? ` · ${data.subject}` : ""} started`;
    case "node:done":
      return `${data.node}${data.subject ? ` · ${data.subject}` : ""} done` +
        ` (${data.nodesDone}/${data.nodesTotal})`;
    case "forecast":
      return "Forecast received";
    case "page:look":
      return `Looked at ${data.route}: ${data.score}/10 — ${data.verdict === "pass" ? "passed" : "sent back"}`;
    case "usage": {
      const cost = data.cost_usd as number | undefined;
      const secs = data.elapsed_s as number | undefined;
      return `Usage: ${cost !== undefined ? `$${cost.toFixed(2)}` : "?"}` +
        (secs !== undefined ? ` · ${Math.round(secs)}s` : "");
    }
    case "done": {
      const missed =
        ((data.report as { unbuilt?: unknown[] })?.unbuilt ?? []).length;
      if (data.awaitingApproval) return "Definition ready";
      return missed
        ? `Run complete · ${missed} page${missed === 1 ? "" : "s"} not built`
        : "Run complete";
    }
    case "error":
      return `Error: ${data.message ?? "unknown"}`;
    default:
      // An event this file does not model still gets a line.
      return `${event}: ${JSON.stringify(data).slice(0, 120)}`;
  }
}
