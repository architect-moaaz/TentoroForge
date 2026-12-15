"use client";

/**
 * Smith — the architect's pane (§112).
 *
 * The PRD puts Smith in a permanent right-hand column beside the Blueprint and
 * the live application, not behind a tab and not as a step in a wizard. This is
 * that column: a conversation above, the run the conversation started below.
 *
 * IT DRIVES THE BLUEPRINT ENGINE, WHICH IS THE POINT. The product UI has been
 * wired to `routers/generate.py`, which does not import `services.blueprint` at
 * all — so the 20-node DAG, its verification edges and its projections were
 * unreachable from anything a user touches, and the Blueprint was written after
 * the fact from generation output. That inverts §115: the Blueprint is supposed
 * to be what the implementation comes from, not a record of what it turned out
 * to be. `useBlueprintRun` posts to the engine directly.
 *
 * §116 — the lifecycle is deterministic. Smith does not decide the steps; the
 * orchestrator's DAG does, and Smith narrates it. That is why the stage list
 * below renders from the `plan` event rather than from anything a model says.
 *
 * §111 — "Do not expose hidden model reasoning." Each stage shows its name and
 * its state. Nothing streams a model's intermediate thinking into this pane.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

/**
 * The engine's origin. The greeting fetch below was relative, so it resolved
 * against the Next dev server on :6501 rather than the API on :6500, which
 * has no such route and answers 401. Smith therefore opened on the fixed
 * fallback sentence for everyone, and the greeting that knows the project
 * — the whole point of §107 step 1 — was never once seen.
 */
const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:6500";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Circle,
  Image as ImageIcon,
  ListChecks,
  Loader2,
  Mic,
  Paperclip,
  Send,
  SkipForward,
  XCircle,
  Check,
  FileCode2,
  FileText,
  MessageSquare,
  X,
} from "lucide-react";
import { toast } from "sonner";
import {
  defaultPicturePurpose,
  documentChipLabel,
  isDocumentFile,
  nextDesignation,
  purposeLabel,
  type AttachedDocument,
  type AttachedPicture,
} from "./attachedDocuments";
import ReactMarkdown from "react-markdown";
import { ASK_SMITH_EVENT, type AskSmithDetail } from "@/lib/ask-smith";
import { MarkdownLink } from "@/components/chat/MarkdownLink";
import { SelfHealCard, type SelfHealMetadata } from "@/components/chat/SelfHealCard";
import remarkGfm from "remark-gfm";
import { cn } from "@/lib/utils";
import { ReviewWindow } from "@/components/smith/ReviewWindow";
import { STAGE_VERB, labelFor } from "./stages";
import { QuestMap } from "./QuestMap";
import { progressMark, slowStepNote } from "./slowStep";
import {
  AppTile,
  BlueprintSummary,
  blueprintCountsLine,
  blueprintName,
  type BlueprintStatus,
} from "./BlueprintSummary";
import {
  ProductModelReview,
  RequirementsReview,
  WaitingModules,
  gateCardLine,
  useGates,
} from "./GateReview";
import {
  useBlueprintRun,
  type RunNode,
  type RunEvent as RunEventT,
  type RunThought,
  type BlueprintRun,
  type SecretField,
} from "@/hooks/useBlueprintRun";
import { authFetch } from "@/lib/api";
import { useSmithDraftStore } from "@/stores/smithDraft";
import { SecretCard } from "./SecretCard";
import { PaymentChoiceDialog, paymentsApi, PAYMENT_CHIP } from "@/components/payments/PaymentChoiceDialog";
import { VerifyPickerDialog, VERIFY_PICK_CHIP } from "@/components/smith/VerifyPickerDialog";
import { FixPickerDialog, FIX_PICK_CHIP } from "@/components/smith/FixPickerDialog";

/** §107 step 1 — what Smith says before the user says anything. */
type Greeting = {
  state: string;
  headline: string;
  detail: string;
  nextAct: string;
  openers: { kind: string; example: string }[];
  /** A question with its answers as buttons — a project started from a
   *  template is asked "the exact same app, or something like it?". */
  choices?: string[];
  facts: Record<string, unknown>;
};

/** DAG node keys → the stage names §111 shows a person. */
/**
 * What Smith is doing, as an action rather than a noun.
 *
 * A build runs for ten minutes behind a row of stage names that do not move.
 * A present participle says the machine is working on something specific,
 * which is the difference between waiting and wondering whether it hung.
 */
/** Messages sent with each turn — Smith reads the last six; a little slack. */
const SENT_HISTORY = 10;


/** `4m 12s`, or `48s` — a duration a person reads at a glance. */
function human(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  return s >= 60 ? `${Math.floor(s / 60)}m ${String(s % 60).padStart(2, "0")}s`
                 : `${s}s`;
}



const _BASE_TITLE =
  typeof document !== "undefined" ? document.title : "Tentoro Forge";

/**
 * Say the run has finished, to someone who is probably elsewhere.
 *
 * Permission is never requested unprompted — a permission prompt on page load
 * is the thing everyone denies, and a denial is permanent. Asked only after a
 * run has actually completed, which is the moment the value is obvious.
 */
function notifyDone(awaitingApproval: boolean, ranAnything: boolean): void {
  if (typeof window === "undefined") return;

  // NOTHING RAN, SO THERE IS NOTHING TO ANNOUNCE. A turn that plans zero
  // nodes still completes, and this told everyone their application had been
  // built — after a question that was answered without touching it. The tab
  // title said "✓ Your application is built" for a run that did nothing at
  // all, which is the one claim a completion notice must never make falsely:
  // its whole purpose is to be believed by someone who was not watching.
  //
  // A definition already waiting is different and still worth saying: the
  // work was done earlier, and the thing being announced is that it is ready
  // to look at.
  if (!ranAnything && !awaitingApproval) return;

  const text = awaitingApproval
    ? "Your definition is ready to review."
    : "Your application is built.";

  // The tab title works with no permission at all and is what most people
  // will actually see.
  if (document.hidden) document.title = `✓ ${text} — ${_BASE_TITLE}`;

  if (!("Notification" in window)) return;
  const show = () => new Notification("Smith", { body: text });
  if (Notification.permission === "granted") show();
  else if (Notification.permission === "default") {
    void Notification.requestPermission().then(
      (p) => p === "granted" && show(),
    );
  }
}

interface Message {
  role: "user" | "smith";
  text: string;
  /** The server's word for the message: "progress" is said while a turn
   *  runs and is drawn quieter than an answer. */
  status?: string;
  /** When the turn arrived, so the transcript reads as a conversation.
   *  Client-side: the server persists no turn, so there is no other clock. */
  at?: number;
  /**
   * A finished run's plan, kept where it happened.
   *
   * `start()` resets the run to EMPTY, so the next message erased the last
   * run's stages — and the approval gate with them. The run is a live thing
   * and the transcript is the durable one, so a completed plan is folded in
   * here rather than left in state that the following turn clears.
   */
  plan?: BlueprintRun;
  /** §16 — the architect asks rather than assumes; these are its choices. */
  options?: string[];
  /** What the turn changed in the Blueprint, if anything. */
  diffSummary?: string;
  /** The transcript row's id: a row the server rewrites (a self-heal that
   *  started and then finished) replaces what is shown, never sits beside it. */
  id?: string;
  /** A self-heal of an error the running app hit — drawn as its own card. */
  selfHeal?: SelfHealMetadata;
  /** A field to fill in the chat (an API key): shown as a masked box, never sent as a message. */
  secret?: SecretField;
  /** The build waits for the owner to choose how the app takes payments. */
  paymentChoice?: boolean;
}

/** A transcript row as the panel shows it. */
function messageOf(r: Record<string, unknown>): Message {
  const meta = (r.metadata ?? {}) as Record<string, unknown>;
  const heal = meta.self_heal === true && typeof meta.status === "string"
    ? (meta as unknown as SelfHealMetadata) : undefined;
  return {
    id: r.id != null ? String(r.id) : undefined,
    role: r.role === "user" ? ("user" as const) : ("smith" as const),
    text: String(r.content ?? ""),
    options: (meta.options as string[]) ?? undefined,
    diffSummary: (meta.diffSummary as string) || undefined,
    // A heal's status is its own (in_progress, resolved…), not the
    // transcript's "progress"; it lives on `selfHeal`.
    status: heal ? undefined : (meta.status as string) || undefined,
    at: r.created_at ? Date.parse(String(r.created_at)) : Date.now(),
    selfHeal: heal,
    // A field to fill in the chat (an API key): never part of the text, only its description.
    secret: (meta.secret as SecretField) ?? undefined,
    paymentChoice: meta.paymentChoice === true || undefined,
  };
}

interface ArchitectTurn {
  status: string;
  answer: string;
  options: string[];
  diffSummary: string;
  touchedPaths: string[];
  intent: string | null;
}

export interface SmithPanelProps {
  projectId: string | null;
  /** What Discovery already collected — sent as the opening turn, once. */
  initialBrief?: string;
  /** Text of any requirements documents attached during Discovery (§14). */
  evidence?: string[];
  /** The Blueprint as it stands — §109's Application Definition reads it. */
  blueprint?: Record<string, unknown> | null;
  /** Told when a run finishes, so the preview pane can refresh itself. */
  onRunComplete?: () => void;
  className?: string;
  /** False where the page names Smith itself (the project workspace). */
  showHeader?: boolean;
}

/**
 * Smith's side of the conversation, rendered as light markdown.
 *
 * Smith answers about an application by naming its screens, routes, fields
 * and requirements, and a paragraph that names six of them in a row is a
 * wall. The backend now writes a one-line lead and a list where there is a
 * list, with the names in bold; this is where that structure becomes
 * visible. Compact on purpose — the bubble is a chat message, not a
 * document — so headings are flattened to bold and lists sit tight.
 */
function clock(at: number): string {
  return new Date(at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

/** How a message is drawn: the person's, a line said while a turn runs, a
 *  change with the files it touched, or Smith's words. */
/** A receipt line — "Changed `src/app/globals.css`: …", "Removed **Tax**…" —
 *  is a change even when no file list came with it. */
const RECEIPT = /^(Changed|Added|Removed|Rewrote|Renamed|Restyled|Laid out|Edited)\b/;

export function kindOf(m: Message): "user" | "progress" | "update" | "heal" | "smith" {
  if (m.role === "user") return "user";
  if (m.selfHeal) return "heal";
  if (m.status === "progress" || /^Still (at it|working on it|checking)/.test(m.text)) return "progress";
  if (m.diffSummary || RECEIPT.test(m.text)) return "update";
  return "smith";
}

/** The files a receipt names in code spans: `src/app/globals.css`. */
function filesNamed(text: string): string[] {
  const out: string[] = [];
  for (const m of text.matchAll(/`([^`\s]+\/[^`\s]+\.[a-z0-9]+)`/gi)) if (!out.includes(m[1])) out.push(m[1]);
  return out;
}

/** A change as a card: a tick, its first line as the title, the rest as
 *  prose, and the files it touched in their own box (§71). */
function UpdateCard({ text, files }: { text: string; files: string }) {
  const [first, ...rest] = text.split("\n");
  // "Changed `globals.css`: make the background dark blue." → title "Changed
  // globals.css", body "Make the background dark blue."
  const m = /^((?:Changed|Added|Removed|Rewrote|Renamed|Restyled|Laid out|Edited)\b[^:]{0,80}):\s*([\s\S]*)$/.exec(first);
  const title = (m ? m[1] : first).replace(/\*\*/g, "").replace(/`/g, "").replace(/[.:]\s*$/, "");
  const lead = m ? m[2].charAt(0).toUpperCase() + m[2].slice(1) : "";
  const body = [lead, ...rest].join("\n").trim();
  const list = files.split(/,\s*|\n/).map((f) => f.trim()).filter(Boolean);
  return (
    <div>
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-white">
          <Check className="h-3.5 w-3.5" />
        </span>
        <div className="min-w-0">
          <div className="text-[15px] font-semibold leading-tight">{title}</div>
        </div>
      </div>
      {body && (
        <div className="mt-3">
          <SmithProse text={body} />
        </div>
      )}
      {list.length > 0 && (
        <div className="mt-3 flex gap-3 rounded-lg bg-blue-50 px-3 py-2.5 dark:bg-blue-950/40">
          <span className="mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-200">
            <FileCode2 className="h-3.5 w-3.5" />
          </span>
          <div className="min-w-0 text-xs">
            <div className="font-semibold text-foreground">Files changed</div>
            <ul className="mt-0.5 space-y-0.5 text-muted-foreground">
              {list.map((f) => <li key={f} className="truncate font-mono">{f}</li>)}
            </ul>
          </div>
        </div>
      )}
    </div>
  );
}

function SmithProse({ text }: { text: string }) {
  return (
    <div
      className={cn(
        "prose prose-sm max-w-none text-sm leading-relaxed text-foreground",
        "[&_p]:my-1.5 [&_p:first-child]:mt-0 [&_p:last-child]:mb-0",
        "[&_ul]:my-1.5 [&_ul]:list-disc [&_ul]:pl-4 [&_ol]:my-1.5 [&_ol]:list-decimal [&_ol]:pl-4",
        "[&_li]:my-0.5 [&_li]:pl-0.5 [&_li>p]:my-0",
        "[&_strong]:font-semibold [&_strong]:text-foreground",
        "[&_code]:rounded [&_code]:bg-background/70 [&_code]:px-1 [&_code]:py-0 [&_code]:text-[0.85em] [&_code]:font-normal",
        "[&_code]:before:content-none [&_code]:after:content-none",
        "[&_h1]:text-sm [&_h2]:text-sm [&_h3]:text-sm [&_h1]:font-semibold [&_h2]:font-semibold [&_h3]:font-semibold",
        "[&_h1]:my-1.5 [&_h2]:my-1.5 [&_h3]:my-1.5",
        "[&_a]:underline [&_blockquote]:my-1.5 [&_blockquote]:border-l-2 [&_blockquote]:pl-2 [&_blockquote]:not-italic",
        "[&_table]:my-1.5 [&_table]:text-xs [&_th]:py-0.5 [&_td]:py-0.5",
      )}
    >
      {/* `a` is overridden so an export link downloads with the platform's
          Bearer token — a plain href comes back 401. Every other link is
          untouched. See MarkdownLink. */}
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: MarkdownLink }}>
        {text}
      </ReactMarkdown>
    </div>
  );
}

export function SmithPanel({
  projectId,
  initialBrief,
  evidence,
  blueprint,
  onRunComplete,
  className,
  showHeader = true,
}: SmithPanelProps) {
  const { run, start, stop } = useBlueprintRun(projectId);
  // THE TWO REVIEWS — requirements, then the product model. Re-read whenever
  // the Blueprint does, which is after every turn and every run.
  const gates = useGates(projectId, blueprint);
  const [wideModel, setWideModel] = useState(false);
  const [messages, setMessages] = useState<Message[]>([]);
  const [greeting, setGreeting] = useState<Greeting | null>(null);
  const [draft, setDraft] = useState("");
  const transcriptRef = useRef<HTMLDivElement>(null);
  const completedRef = useRef(false);

  // WHAT WAS SAID WHILE NOBODY WAS LISTENING. The transcript is the durable
  // record; the stream is not. Read it after a run ends, and while the
  // checks after a hand-over are speaking into it from the background.
  const syncTranscript = useCallback(async () => {
    if (!projectId) return;
    try {
      const token =
        typeof window !== "undefined" ? localStorage.getItem("token") : null;
      const res = await fetch(
        `${API_BASE}/api/projects/${projectId}/conversations`,
        {
          credentials: "include",
          headers: token ? { Authorization: `Bearer ${token}` } : {},
        },
      );
      if (!res.ok) return;
      const rows = (await res.json()) as Array<Record<string, unknown>>;
      if (!Array.isArray(rows)) return;
      setMessages((cur) => {
        const fresh = rows.filter((r) => String(r.content ?? "").trim()).map(messageOf);
        const byId = new Map(fresh.filter((m) => m.id).map((m) => [m.id!, m]));
        // A row shown already is replaced by what the server says now: the
        // "Fixing…" heal card becomes its outcome in place.
        let changed = false;
        const next = cur.map((m) => {
          const now = m.id ? byId.get(m.id) : undefined;
          if (!now || (now.text === m.text && now.selfHeal?.status === m.selfHeal?.status)) return m;
          changed = true;
          return { ...m, ...now };
        });
        const shown = new Set(next.map((m) => m.id).filter(Boolean));
        const seen = new Set(next.map((m) => `${m.role}\u0000${m.text}`));
        const add = fresh.filter((m) => !(m.id && shown.has(m.id)) && !seen.has(`${m.role}\u0000${m.text}`));
        return add.length ? [...next, ...add] : changed ? next : cur;
      });
    } catch {
      /* a missed sync is not an error — a reload still recovers it */
    }
  }, [projectId]);

  // THE CHECKS SPEAK INTO THE TRANSCRIPT, NOT THE STREAM. While they run,
  // read it every few seconds so each "fixed" line arrives as it is said;
  // once more when they end, for the closing line.
  const checksActive = Boolean(run.checks?.active);
  // A SELF-HEAL STARTS ON ITS OWN — the running app hit an error — so the
  // transcript is read now and then even when nothing here is running, and
  // every few seconds while a heal is under way, so its card turns into the
  // outcome without a reload.
  const healing = messages.some((m) => m.selfHeal?.status === "in_progress");
  useEffect(() => {
    if (!projectId) return;
    if (!checksActive && !healing) {
      void syncTranscript();
      const idle = setInterval(() => void syncTranscript(), 45000);
      return () => clearInterval(idle);
    }
    const timer = setInterval(() => void syncTranscript(), 10000);
    return () => clearInterval(timer);
  }, [projectId, checksActive, healing, syncTranscript]);

  // Fire `onRunComplete` once per run, not on every render that follows it.
  useEffect(() => {
    if (run.status === "complete" && !completedRef.current) {
      completedRef.current = true;
      // Snapshotted before anything can start another run and reset it.
      if (run.nodes.length > 0 || run.awaitingApproval) {
        setMessages((m) => [...m, { role: "smith", text: "", at: Date.now(),
                                    plan: run }]);
        // AND KEEP IT OPEN. Without this the panel empties the moment a run
        // finishes, so the definition and its Approve button disappear until
        // somebody thinks to click the marker — the same vanishing gate this
        // work set out to fix, reintroduced by moving it. The marker stays
        // clickable for older runs; this only decides what is showing now.
        setOpenPlan(run);
      }
      onRunComplete?.();
      void gates.reload();
      // A build runs for ten minutes or more, so nobody watches it finish.
      // Told where they actually are rather than only in a pane they have
      // left: the tab title carries it back, and a notification reaches them
      // outside the browser when they have already allowed one.
      notifyDone(run.awaitingApproval, run.nodesTotal > 0);
      // PULL THE TRAILING MESSAGES THE STREAM COULD NOT DELIVER. A long build
      // drops its SSE and the panel polls the run registry, which carries node
      // states but not messages — so the "your application is built" line and
      // the "verify & fix" offer, emitted after the drop, are persisted to the
      // transcript but never streamed here. Without this they appear only on a
      // manual reload; the user saw the build finish and no offer. Fetch the
      // transcript and append whatever is not already shown (deduped by
      // role+text, so a message that WAS streamed is not doubled).
      void syncTranscript();
    }
    if (run.status === "running") {
      completedRef.current = false;
      // AND HAND THE PANEL BACK TO THE LIVE RUN. A finished run is pinned
      // open so its approval gate does not vanish, but pinning it also meant
      // the next build had nowhere to appear: approving showed the definition
      // that had just been approved, while twenty stages ran unseen behind it.
      setOpenPlan(null);
    }
  }, [run.status, run.awaitingApproval, onRunComplete, projectId, syncTranscript]);

  /**
   * §107 step 1 — Smith speaks first.
   *
   * The pane used to open on a fixed "What would you like to build?", which is
   * the right question exactly once. §118 calls Smith the persistent architect,
   * and a user returning to an application with eighteen pages parked at the
   * build gate was being asked what they would like to build. The endpoint is
   * deterministic and reads only the document and §94's state, so this is a
   * cheap call on mount rather than a model turn.
   */
  useEffect(() => {
    if (!projectId) return;
    let live = true;
    const token =
      typeof window !== "undefined" ? localStorage.getItem("token") : null;
    const headers: Record<string, string> = token
      ? { Authorization: `Bearer ${token}` }
      : {};
    authFetch(`${API_BASE}/api/projects/${projectId}/smith/greeting`, {
      credentials: "include",
      headers,
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((g) => live && setGreeting(g))
      // The fixed sentence below is the fallback, so a failure here costs the
      // returning user their bearings and nobody else anything.
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [projectId]);

  // Clear the title marker as soon as they look.
  useEffect(() => {
    const restore = () => {
      if (!document.hidden) document.title = _BASE_TITLE;
    };
    document.addEventListener("visibilitychange", restore);
    return () => document.removeEventListener("visibilitychange", restore);
  }, []);

  // Follows the thinking as well as the messages: the reasoning block grows
  // at the bottom of the transcript while a turn runs, and a block the
  // transcript does not scroll to is a block nobody sees.
  useEffect(() => {
    transcriptRef.current?.scrollTo({
      top: transcriptRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [messages.length, run.nodesDone, run.thoughts.length]);

  const busy = run.status === "running";
  // WHAT IS RUNNING, SAID AS IT IS. A build streams its plan of steps; a
  // reply does not. The input read "Building…" under every turn — a "Not now"
  // included — so a slow answer looked like a build nobody had asked for.
  const building = busy && (run.nodesTotal > 0 || run.nodes.some((n) => n.state === "running"));

  // Discovery already asked "what would you like to build?", so the workspace
  // does not ask again — it carries that answer in as the first turn. Guarded
  // by a ref rather than a dependency list: React 18 mounts effects twice in
  // development, and without it the brief is sent to the architect twice.
  const briefSent = useRef(false);
  useEffect(() => {
    if (!initialBrief || !projectId || briefSent.current) return;
    briefSent.current = true;
    setDraft(initialBrief);
  }, [initialBrief, projectId]);

  /**
   * A turn goes to the architect first (§6, §114).
   *
   * Smith decides what the message means — a question to answer, a change to
   * make, or a new application to define — and only the last of those starts
   * the DAG. Sending every message straight to `generate` would make the
   * conversation a build button with a text field, and §114's Prompt-to-Change
   * unreachable: "Add approval for expenses above ₹50,000" is a modification
   * of an existing Blueprint, not a request to build a new app.
   */
  /**
   * Hand the message to Smith. That is the whole of it.
   *
   * This function used to decide: is there a Blueprint, should the architect
   * be consulted, does a `handoff` mean run the graph. §6 makes Smith the
   * Engineering Manager and that routing belongs to it — here it meant a
   * second client would have to reimplement the rules, and they would drift.
   * Smith now streams `message` for what it is doing and the graph's own
   * events when it runs one; this sends and renders.
   */
  /**
   * ONE TRANSCRIPT, IN ARRIVAL ORDER.
   *
   * Smith's turns arrived over SSE in `run.messages` and were rendered by
   * concatenating the two lists — `[...messages, ...run.messages]` — which
   * groups every user turn above every Smith turn rather than interleaving
   * them. With one exchange that is indistinguishable from correct; from the
   * second turn on it is not. Asking a follow-up put the question above the
   * reply to the previous message, so the conversation read as though Smith
   * had answered something nobody asked.
   *
   * Neither list could be sorted against the other: local turns have no
   * sequence and `run.messages` restarts at zero every run. So they are not
   * merged at render time at all — Smith's turns are copied into the same
   * list the user's turns go into, as they arrive, and order is simply the
   * order things happened.
   */
  /**
   * §8 layer 1 — the conversation, from where it is kept.
   *
   * The transcript lived only in this component, so opening a project showed
   * a blank pane however long its history was, and leaving the page threw the
   * exchange away. Smith now writes each turn to the project's conversation;
   * this reads it back so the panel opens where it left off.
   *
   * Once, on mount, and only into an empty transcript: a run in progress is
   * already streaming turns in, and merging a fetch into that would duplicate
   * whatever arrived while it was in flight.
   */
  const loadedRef = useRef(false);
  useEffect(() => {
    if (!projectId || loadedRef.current) return;
    loadedRef.current = true;
    let live = true;
    const token =
      typeof window !== "undefined" ? localStorage.getItem("token") : null;
    const headers: Record<string, string> = token
      ? { Authorization: `Bearer ${token}` }
      : {};
    authFetch(`${API_BASE}/api/projects/${projectId}/conversations`, {
      credentials: "include",
      headers,
    })
      .then((r) => (r.ok ? r.json() : []))
      .then((rows: Array<Record<string, unknown>>) => {
        if (!live || !Array.isArray(rows) || rows.length === 0) return;
        const past: Message[] = rows
          .filter((r) => String(r.content ?? "").trim())
          .map(messageOf);
        setMessages((m) => (m.length ? m : past));
      })
      .catch(() => undefined);
  }, [projectId]);

  /**
   * §5 — an application can be described by SHOWING as well as by telling.
   *
   * The whole path already existed and had no door: an upload becomes an
   * attachment, `PUT /design-references` designates it as direction rather
   * than a bug report, `_adopt_design_references` copies it into
   * `.forge/references/`, and the requirements and application-model agents
   * read it as an image. Nothing in the product let anyone attach one, so an
   * application described by screenshot was, to every agent, an application
   * described by silence.
   */
  /**
   * Which plan the side panel is showing.
   *
   * Smith's work belongs beside the conversation, not inside it: a
   * twenty-stage plan rendered as a chat bubble pushes the exchange off the
   * screen, and the run you care about is rarely the last thing said. The
   * transcript keeps a one-line marker per plan and this decides which one is
   * open. `null` follows the live run, so a build in progress is what you see
   * without having to ask for it.
   */
  const [openPlan, setOpenPlan] = useState<BlueprintRun | null>(null);
  // "Edit blueprint" on the right means "tell Smith": the definition is
  // changed by talking, so the button brings the cursor here.
  const composerRef = useRef<HTMLTextAreaElement>(null);

  // PICTURES — screenshots, reference designs — sent with the next message.
  // Each says whether it is a design to follow or a picture of a problem.
  const [pictures, setPictures] = useState<AttachedPicture[]>([]);
  // REQUIREMENTS DOCUMENTS — a BRD, a PRD — read on upload and sent with the
  // next message, where their text joins what the definition reads.
  const [docs, setDocs] = useState<AttachedDocument[]>([]);

  // "Ask Smith" from the phone preview: the request is put in the composer for the person to finish and send.
  const askedAt = useSmithDraftStore((s) => s.requested);
  const askedText = useSmithDraftStore((s) => s.text);
  useEffect(() => {
    if (!askedAt || !askedText) return;
    setDraft(askedText);
    composerRef.current?.focus();
  }, [askedAt, askedText]);
  const [listening, setListening] = useState(false);

  const authHeaders = (): Record<string, string> => {
    const token = typeof window !== "undefined" ? localStorage.getItem("token") : null;
    return token ? { Authorization: `Bearer ${token}` } : {};
  };

  // DESIGNATED, not merely uploaded. Designation is how someone says a file
  // is direction rather than a bug report, and it is what the build's design
  // agents read. Merged into what the project already holds, so a reload or a
  // second message does not drop the references chosen before.
  const syncDesignation = async (changed: { id: string; purpose?: string }[]) => {
    if (!projectId || changed.length === 0) return;
    const url = `${API_BASE}/api/projects/${projectId}/design-references`;
    try {
      const now = await authFetch(url, { headers: authHeaders(), credentials: "include" })
        .then((r) => (r.ok ? r.json() : { attachment_ids: [] }))
        .catch(() => ({ attachment_ids: [] }));
      await authFetch(url, {
        method: "PUT",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ attachment_ids: nextDesignation(now.attachment_ids ?? [], changed) }),
      });
    } catch {
      /* the upload survived; changing the chip's purpose tries again */
    }
  };

  const attach = async (files: File[]) => {
    if (!projectId || files.length === 0) return;
    const headers = authHeaders();
    const appBuilt = Boolean(
      ((blueprint ?? {}) as { runtime?: { build?: unknown } }).runtime?.build,
    );
    const added: AttachedPicture[] = [];
    const read: AttachedDocument[] = [];
    for (const f of files) {
      const body = new FormData();
      body.append("file", f);
      // A document is read before the upload answers; a scanned PDF is
      // transcribed, which can take a minute, so the wait is said.
      const reading = isDocumentFile(f.name) ? toast.loading(`Reading ${f.name}…`) : undefined;
      try {
        const r = await fetch(
          `${API_BASE}/api/projects/${projectId}/attachments`,
          { method: "POST", headers, credentials: "include", body },
        );
        // A REFUSAL IS SAID. It used to be skipped in silence, so a file the
        // server would not take looked, from the composer, like one it had.
        if (!r.ok) {
          const why = await r.json().catch(() => null);
          toast.error(typeof why?.detail === "string" ? why.detail : `${f.name} could not be attached.`);
          continue;
        }
        const rec = await r.json();
        if (!rec?.id) continue;
        if (rec.document) {
          const pdf = rec.kind === "pdf";
          if (rec.unreadable) toast.warning(String(rec.unreadable));
          if (rec.unreadable && !pdf) continue;
          read.push({ id: String(rec.id), name: f.name, pages: rec.pages ?? null, truncated: !!rec.truncated,
                      transcribed: !!rec.transcribed, canBeDesign: pdf, unreadable: !!rec.unreadable,
                      purpose: rec.looks_like_design ? "design" : "requirements" });
          continue;
        }
        if (rec.kind === "image") {
          added.push({ id: String(rec.id), name: f.name, purpose: defaultPicturePurpose(appBuilt) });
        }
      } catch {
        toast.error(`${f.name} could not be attached.`);
      } finally {
        if (reading !== undefined) toast.dismiss(reading);
      }
    }
    if (read.length) setDocs((d) => [...d, ...read]);
    if (added.length) setPictures((p) => [...p, ...added]);
    await syncDesignation([...added, ...read]);
  };

  const setPicturePurpose = (id: string, purpose: AttachedPicture["purpose"]) => {
    setPictures((all) => all.map((p) => (p.id === id ? { ...p, purpose } : p)));
    void syncDesignation([{ id, purpose }]);
  };
  const setDocumentPurpose = (id: string, purpose: "requirements" | "design") => {
    setDocs((all) => all.map((d) => (d.id === id ? { ...d, purpose } : d)));
    void syncDesignation([{ id, purpose }]);
  };

  /**
   * §5 again — speaking is a way of telling.
   *
   * Browser-native recognition rather than a service: it needs no key, no
   * audio leaves the machine on Firefox-class engines, and a mic that works
   * offline beats one that needs a round trip to say "hello". Absent support
   * hides the button rather than offering one that does nothing.
   */
  const dictate = () => {
    const w = window as unknown as {
      SpeechRecognition?: new () => any;
      webkitSpeechRecognition?: new () => any;
    };
    const Ctor = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (!Ctor) return;
    const rec = new Ctor();
    rec.lang = navigator.language || "en-US";
    rec.interimResults = true;
    rec.continuous = false;
    // Appended to whatever is already typed, so dictation adds a sentence to
    // a draft rather than replacing it.
    const base = draft;
    rec.onresult = (e: any) => {
      let heard = "";
      for (let i = 0; i < e.results.length; i++) heard += e.results[i][0].transcript;
      setDraft((base ? base.replace(/\s*$/, " ") : "") + heard);
    };
    rec.onerror = () => setListening(false);
    rec.onend = () => setListening(false);
    setListening(true);
    rec.start();
  };

  const canDictate =
    typeof window !== "undefined" &&
    Boolean(
      (window as unknown as Record<string, unknown>).SpeechRecognition ??
        (window as unknown as Record<string, unknown>).webkitSpeechRecognition,
    );

  const copiedRef = useRef(0);
  useEffect(() => {
    // A new run empties `run.messages`; what was already copied stays in the
    // transcript, so the counter restarts alongside it.
    if (run.messages.length < copiedRef.current) copiedRef.current = 0;
    if (run.messages.length === copiedRef.current) return;
    const fresh = run.messages.slice(copiedRef.current);
    copiedRef.current = run.messages.length;
    setMessages((m) => [
      ...m,
      ...fresh.map((x) => ({
        role: "smith" as const,
        text: x.text,
        options: x.options,
        secret: x.secret,
        diffSummary: x.diffSummary,
        status: x.status,
        paymentChoice: x.paymentChoice,
        at: Date.now(),
      })),
    ]);
    // THE BUILD WAITS FOR THE PAYMENT CHOICE: the dialog opens on Smith's word.
    // The modules the person asked to build come back with the server's question (they were lost: the whole app was built).
    if (fresh.some((x) => x.paymentChoice)) setPaymentDialog((d) => d ?? { modules: lastModules.current, mode: "build" });
  }, [run.messages]);

  // Split out so a turn can be sent by something other than the composer —
  // the Figma import hands one in below, and it must go through exactly the
  // same path a typed message does or it is a second way to talk to Smith.
  // THE OPEN QUESTIONS: Smith's trailing messages that carry options, after
  // the last thing the user said. Answered ones are remembered until the set
  // is sent; a new user message closes the set.
  const [questionAnswers, setQuestionAnswers] = useState<Record<number, string>>({});
  const openQuestions = useMemo(() => {
    const out: number[] = [];
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.role === "user") break;
      if (m.options && m.options.length > 0) out.unshift(i);
    }
    return out;
  }, [messages]);
  const firstUnanswered = openQuestions.findIndex((i) => !questionAnswers[i]);
  const answerQuestion = (index: number, answer: string) => {
    const next = { ...questionAnswers, [index]: answer };
    setQuestionAnswers(next);
    if (openQuestions.every((i) => next[i])) {
      const reply = openQuestions
        .map((i) => `${messages[i].text.trim()} ${next[i]}`)
        .join("\n");
      setQuestionAnswers({});
      sendText(openQuestions.length === 1 ? next[openQuestions[0]] : reply);
    }
  };

  const sendText = useCallback(
    (text: string) => {
      if (!text || !projectId) return;
      // Taken BEFORE the new turn is appended: the history is what came before
      // this message, and including the message in its own history would have
      // Smith read the question as its own answer.
      // Only the recent exchange travels: Smith reads the last few turns (a
      // question and its answer are adjacent), and an ask it could not act on
      // is carried on the server (`pending_ask`). The whole transcript went
      // with every message and was dropped there.
      const prior = messages.slice(-SENT_HISTORY).map((m) => ({ role: m.role, text: m.text }));
      setMessages((m) => [...m, { role: "user", text, at: Date.now() }]);
      const attachmentIds = [...docs.map((d) => d.id), ...pictures.map((p) => p.id)];
      void start({ description: text, evidence, history: prior, attachmentIds });
      // Sent: the server keeps the documents beside the app, and the designs
      // among the references, from here on.
      if (docs.length) setDocs([]);
      if (pictures.length) setPictures([]);
    },
    [projectId, messages, evidence, start, docs, pictures],
  );

  const send = () => {
    const text = draft.trim();
    if (!text || busy || !projectId) return;
    setDraft("");
    sendText(text);
  };

  // Another tab hands Smith a request (lib/ask-smith): it lands in the
  // composer for the person to read and send.
  useEffect(() => {
    const onAsk = (e: Event) => {
      const d = (e as CustomEvent<AskSmithDetail>).detail;
      if (!d || d.projectId !== projectId || !d.text) return;
      setDraft(d.text);
    };
    window.addEventListener(ASK_SMITH_EVENT, onAsk);
    return () => window.removeEventListener(ASK_SMITH_EVENT, onAsk);
  }, [projectId]);

  // THE FIGMA IMPORT LANDS HERE.
  //
  // `NewAppDialog` writes `figma_connect_<projectId>` and navigates. The
  // brief and the design go to Smith as ONE opening message: the router finds
  // the link in the brief, asks its clarifying questions knowing a design is
  // attached, runs the definition, and attaches the design in the same turn.
  //
  // A held trigger used to send the connect when "the run completed" — and a
  // clarifying question completes a turn, so on 2026-09-05 the connect went
  // out before the definition, Smith answered "let me define that first",
  // and the design was never fetched. There is nothing to time any more.
  useEffect(() => {
    if (!projectId) return;
    // `design_connect_` carries either provider; `figma_connect_` is the
    // older key a tab may still hold.
    const key = `design_connect_${projectId}`;
    const legacyKey = `figma_connect_${projectId}`;
    const raw = sessionStorage.getItem(key) ?? sessionStorage.getItem(legacyKey);
    if (!raw) return;
    sessionStorage.removeItem(key);
    sessionStorage.removeItem(legacyKey);
    try {
      const parsed = JSON.parse(raw);
      const provider: string = parsed.provider === "uxpilot" ? "uxpilot" : "figma";
      const ref: string = String(parsed.ref || parsed.figma_url || "").trim();
      const scope = parsed.treat_as === "specification" ? "the specification" : "a reference";
      // The credential is named, never pasted (§42): the message tells Smith
      // which environment variable holds it, and the server resolves the
      // value from the organisation's integrations at the moment of the call.
      const connect = !ref
        ? ""
        : provider === "uxpilot"
          ? `Connect this UX Pilot page as ${scope}: ${ref} — the API key ` +
            `is in the environment variable UXPILOT_API_KEY.`
          : `Connect this Figma design as ${scope}: ${ref} — the access token ` +
            `is in the environment variable FIGMA_TOKEN.`;
      const opening = [String(parsed.brief || "").trim(), connect]
        .filter(Boolean).join("\n\n");
      if (opening) sendText(opening);
    } catch {
      // A malformed trigger is not worth a broken panel.
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [projectId]);

  const approve = () => {
    // THE BRIEF MAY NOT BE IN MEMORY. After a reload — or after any later turn
    // — the last user message can be a clarification answer or nothing at all,
    // and this returned silently, so the button did nothing. The Blueprint's
    // own description is the brief the definition was built from.
    const spoken = [...messages].reverse().find((m) => m.role === "user");
    const described = String(
      ((blueprint as { application?: { description?: unknown } } | null | undefined)
        ?.application?.description) ?? "",
    ).trim();
    const brief = spoken ?? (described ? { text: described } : null);
    if (!brief) return;
    setMessages((m) => [
      ...m,
      { role: "smith", text: "Approved — building the rest of the application.",
        at: Date.now() },
    ]);
    void start({ description: brief.text, evidence, approved: true });
  };

  // THE REQUIREMENTS' YES. Said in the conversation, so the transcript shows
  // who agreed to what; the server locks them and works out the product model.
  const approveRequirements = () => {
    const prior = messages.slice(-SENT_HISTORY).map((m) => ({ role: m.role, text: m.text }));
    setMessages((m) => [...m, { role: "user", text: "Approve requirements", at: Date.now() }]);
    void start({ description: "Approve requirements", evidence, history: prior,
                 approved: true, gate: "requirements" });
  };

  // HOW IT TAKES MONEY, ASKED AS THE BUILD STARTS. Forge decides once per
  // definition whether the app takes payments; when it does and nobody has
  // chosen the gateways, the dialog opens and the build waits for it.
  // "edit": opened from Smith's chip after a change — saving does not start a build.
  const [paymentDialog, setPaymentDialog] = useState<{ modules: string[] | null; mode: "build" | "edit" } | null>(null);
  const [verifyPicker, setVerifyPicker] = useState(false);
  const [fixPicker, setFixPicker] = useState(false);
  const [checkingPayments, setCheckingPayments] = useState(false);
  const lastModules = useRef<string[] | null>(null);
  const buildApp = async (modules: string[] | null) => {
    if (!projectId) return;
    lastModules.current = modules;
    setCheckingPayments(true);
    try {
      const v = await paymentsApi.decide(projectId);
      if (v.payments.needed && !v.payments.decided) {
        setPaymentDialog({ modules, mode: "build" });
        return;
      }
    } catch {
      // The server asks again when the build starts; a check that failed never blocks the click.
    } finally {
      setCheckingPayments(false);
    }
    buildModules(modules);
  };

  // THE PRODUCT MODEL'S YES: build all of it, or the modules ticked.
  const buildModules = (modules: string[] | null) => {
    const all = gates.data?.product_model.items.modules ?? [];
    const names = modules
      ? all.filter((m) => modules.includes(m.id)).map((m) => m.name)
      : [];
    const text = modules ? `Build ${names.join(", ") || "the selected modules"}` : "Build app";
    const prior = messages.slice(-SENT_HISTORY).map((m) => ({ role: m.role, text: m.text }));
    setMessages((m) => [...m, { role: "user", text, at: Date.now() }]);
    void start({ description: text, evidence, history: prior, approved: true,
                 gate: "product_model", modules });
  };
  const openGate = busy ? null : gates.data?.gate ?? null;

  // A definition exists and nothing has been built from it. Read off the
  // Blueprint so it survives reloads and later turns, unlike `awaitingApproval`.
  // "Not built" means FEWER LAYOUTS THAN PAGES, not zero layouts. A run that
  // failed partway leaves some pages composed and the rest not — 4 of 15 on a
  // real project — and demanding zero hid the gate on exactly the project
  // that most needed a way to finish. A fresh definition has no pages yet, so
  // the floor of one keeps it showing there too.
  const bp = (blueprint ?? {}) as Record<string, unknown>;
  const pageCount = (bp.pages as unknown[] | undefined)?.length ?? 0;
  const layoutCount = (bp.pageLayouts as unknown[] | undefined)?.length ?? 0;
  // THE GATE CLEARS ONCE THE APP HAS BEEN BUILT. A preview build that ran
  // (`runtime.build`) means the application exists — a handful of pages the
  // composer never managed are missing routes that 404, not a reason to force
  // the "Finish the missing pages" screen forever. Left as `layoutCount <
  // pageCount` alone, any page that deterministically fails to compose kept
  // that true for good: the gate reappeared after every run, and each click
  // fired another full (Opus) page_layouts fan-out — which is how one app ran
  // up ~$40 chasing eleven pages that were never going to compose. A
  // never-built definition (no `runtime.build`) still shows the gate, so a
  // first build is still offered.
  const alreadyBuilt = Boolean(
    (bp.runtime as { build?: unknown } | undefined)?.build,
  );
  const definedNotBuilt =
    !busy &&
    Array.isArray(bp.requirements) &&
    (bp.requirements as unknown[]).length > 0 &&
    layoutCount < Math.max(pageCount, 1) &&
    !alreadyBuilt;

  // Whether there is a definition to show at all, and where it stands. The
  // summary reads the document; this decides which of its footers it gets.
  const hasDefinition =
    (Array.isArray(bp.requirements) && (bp.requirements as unknown[]).length > 0) ||
    pageCount > 0;
  const summaryStatus: BlueprintStatus = busy
    ? { kind: "building" }
    : definedNotBuilt
      ? layoutCount === 0
        ? { kind: "ready" }
        : { kind: "partial", missing: pageCount - layoutCount, total: pageCount }
      : { kind: "built" };

  // What the side panel is showing: the run you picked, or the live one.
  const sidePlan =
    openPlan ??
    (run.status === "running" ||
    (run.status === "complete" && !completedRef.current)
      ? run
      : null);

  return (
    <div className={cn("flex h-full min-w-0", className)}>
    {/* Smith's live render review — a fixed bottom-right window while it looks
        at what it built; renders nothing until a review starts. */}
    <ReviewWindow review={run.review} />
    <div className="flex h-full min-w-0 flex-1 flex-col border-l bg-background">
      {/* THE PANEL'S OWN HEADER is for the pages that mount Smith as a side
          column. The project workspace names Smith on every turn instead
          (`showHeader={false}`) and keeps only the Stop control. */}
      <header className={cn("flex items-center justify-between px-4", showHeader ? "border-b py-3" : "py-0")}>
        {showHeader ? (
          <div>
            <h2 className="text-sm font-semibold">Smith</h2>
            <p className="text-xs text-muted-foreground">Application architect</p>
          </div>
        ) : <span />}
        {(busy || run.checks?.active) && (
          <button
            onClick={stop}
            className={cn("text-xs text-muted-foreground hover:text-foreground", !showHeader && "mt-2 rounded-md border px-2 py-1")}
          >
            Stop
          </button>
        )}
      </header>
      {run.checks?.active && (
        <div
          data-testid="checks-strip"
          className="flex items-center gap-3 border-b bg-muted/40 px-4 py-1.5 text-xs text-muted-foreground"
        >
          <span className="font-medium text-foreground">
            {run.checks.phase === "fixing" ? "Fixing" : "Checking"}
          </span>
          {Object.entries(run.checks.scorecard ?? {})
            .filter(([, v]) => v.total > 0)
            .map(([k, v]) => (
              <span key={k}>
                {k} {v.green}/{v.total}
                {v.untried ? ` (${v.untried} untried)` : ""}
              </span>
            ))}
          <span className="ml-auto">The app is yours to use meanwhile.</span>
        </div>
      )}

      <div ref={transcriptRef} className="flex-1 space-y-4 overflow-y-auto p-4">
        {messages.length === 0 && !busy && (
          <div className="pt-8 text-center">
            <p className="text-sm font-medium">
              {greeting?.headline ?? "What would you like to build?"}
            </p>
            <p className="mt-1 text-xs text-muted-foreground">
              {greeting?.detail ??
                "Describe the application. I'll define it first, then build it once you approve."}
            </p>
            {greeting?.nextAct && (
              <p className="mt-2 text-xs font-medium">{greeting.nextAct}</p>
            )}
            {/* Only when there is nothing yet: a user with an application
                does not need to be told what kinds of application exist. */}
            {!!greeting?.openers?.length && (
              <ul className="mx-auto mt-4 max-w-sm space-y-1 text-left">
                {greeting.openers.map((o) => (
                  <li key={o.kind} className="text-xs text-muted-foreground">
                    <span className="font-medium text-foreground">{o.kind}</span>
                    {" — "}
                    {o.example}
                  </li>
                ))}
              </ul>
            )}
            {!!greeting?.choices?.length && (
              <div className="mt-4 flex flex-wrap justify-center gap-2">
                {greeting.choices.map((c) => (
                  <button
                    key={c}
                    type="button"
                    onClick={() => sendText(c)}
                    className="rounded-full border px-3 py-1.5 text-xs font-medium hover:bg-muted"
                  >
                    {c}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {messages.map((m, i) => (
          <div
            key={i}
            className={cn("max-w-[90%]", m.role === "user" && "ml-auto w-fit")}
          >
            {/*
              WHO SAID IT AND WHEN. The transcript was bare bubbles, so a
              returning reader could not tell Smith's turns from their own
              except by which side they sat on, and had no idea whether an
              exchange happened a minute or a day ago. Repeated speakers are
              not relabelled — a run of Smith's turns reads as one voice.
            */}
            {!m.plan && (i === 0 || messages[i - 1].role !== m.role) && (
              m.role === "user" ? (
                <div className="mb-1 flex items-baseline justify-end gap-2 text-xs">
                  <span className="font-medium">You</span>
                  {m.at && <span className="tabular-nums text-muted-foreground">{clock(m.at)}</span>}
                </div>
              ) : (
                // SMITH, AS A COLLEAGUE: a mark, a name, what it is, and when.
                <div className="mb-1.5 flex items-center gap-3">
                  <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-brand-900 text-white shadow-sm dark:bg-white dark:text-slate-900">
                    <MessageSquare className="h-4 w-4" />
                  </span>
                  <span className="leading-tight">
                    <span className="block text-sm font-semibold">Smith</span>
                    <span className="block text-xs text-muted-foreground">
                      Application architect{m.at ? ` · ${clock(m.at)}` : ""}
                    </span>
                  </span>
                </div>
              )
            )}
            {m.plan?.awaitingApproval ? (
              // THE BLUEPRINT'S CARD. A definition is the one plan whose
              // outcome is a thing rather than a run, so its marker names the
              // application and what it holds, and opens the Blueprint on the
              // right rather than a stage list.
              <button
                type="button"
                onClick={() => setOpenPlan(m.plan ?? null)}
                className={cn(
                  "flex w-full items-center gap-3 rounded-xl border bg-card px-3 py-2.5 text-left hover:bg-muted/60",
                  openPlan === m.plan && "border-primary",
                )}
              >
                <AppTile doc={blueprint} className="h-11 w-11 text-lg" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-semibold">
                    {blueprintName(blueprint)}
                  </span>
                  <span className="block text-xs text-muted-foreground">
                    {gateCardLine(gates.data)?.label ?? "App Blueprint"}
                  </span>
                  <span className="mt-0.5 block truncate text-[11px] text-muted-foreground">
                    {gateCardLine(gates.data)?.line ?? blueprintCountsLine(blueprint)}
                  </span>
                </span>
                <span className="flex shrink-0 items-center gap-1 rounded-md bg-primary/10 px-2.5 py-1 text-xs font-medium text-primary">
                  View on right
                  <ArrowRight className="h-3.5 w-3.5" />
                </span>
              </button>
            ) : m.plan ? (
              // A MARKER, NOT THE PLAN ITSELF. Clicking it opens that run on
              // the right, where there is room for it.
              <button
                type="button"
                onClick={() => setOpenPlan(m.plan ?? null)}
                className={cn(
                  "flex w-full items-center gap-2 rounded-lg border px-3 py-2 text-left text-xs hover:bg-muted",
                  openPlan === m.plan && "border-primary bg-muted",
                )}
              >
                <ListChecks className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="font-medium">
                  {m.plan.nodesTotal > 0
                    ? `Built in ${m.plan.nodesTotal} stages`
                    : "Nothing needed doing"}
                </span>
                <span className="ml-auto text-muted-foreground">
                  {m.at &&
                    new Date(m.at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                </span>
              </button>
            ) : (
            <div
              className={cn(
                "text-sm",
                kindOf(m) === "user" && "rounded-xl bg-blue-600 px-4 py-2.5 text-white shadow-sm",
                kindOf(m) === "progress" && "ml-[52px] rounded-lg bg-muted/60 px-3 py-2 text-[13px] text-muted-foreground",
                (kindOf(m) === "update" || kindOf(m) === "heal") && "ml-[52px] rounded-xl border bg-card p-4 shadow-sm",
                kindOf(m) === "smith" && "ml-[52px] rounded-xl bg-muted/60 px-4 py-3",
              )}
            >
            {kindOf(m) === "user" ? (
              <p className="whitespace-pre-wrap">{m.text}</p>
            ) : kindOf(m) === "heal" && m.selfHeal ? (
              <SelfHealCard metadata={m.selfHeal} createdAt={m.at} />
            ) : kindOf(m) === "update" ? (
              // A CHANGE, AS A CARD: what it did, then the files it touched.
              <UpdateCard text={m.text} files={m.diffSummary || filesNamed(m.text).join(", ")} />
            ) : (
              <SmithProse text={m.text} />
            )}

            {m.paymentChoice && i === messages.length - 1 && (
              <button type="button" disabled={busy} data-open-payment-choice=""
                      onClick={() => setPaymentDialog({ modules: lastModules.current, mode: "build" })}
                      className="mt-2 rounded border border-current/25 px-2.5 py-1 text-xs font-medium hover:bg-current/10">
                Choose payment gateways
              </button>
            )}

            {m.secret && i === messages.length - 1 && (
              // A key typed here goes to the organisation's integrations, not into the transcript;
              // only the last message offers it, so a reloaded history never shows a stale box.
              <SecretCard field={m.secret} disabled={busy} onSaved={sendText} />
            )}

            {m.options && m.options.length > 0 && (
              // §16 — the architect asks rather than assumes. Answering is
              // just another turn, so these SEND their own label.
              //
              // ONE QUESTION AT A TIME. Smith may ask three at once, each its
              // own message. When every question showed its chips, the first
              // chip clicked sent that answer alone, the turn ended, and the
              // other two questions were never answered — the answer to the
              // last one overrode the rest. Only the first unanswered question
              // of the open set offers its chips; an answer is kept here and
              // the next question opens; the last answer sends them all in
              // one reply, which is what the clarifier expects.
              (() => {
                const idx = openQuestions.indexOf(i);
                if (idx < 0) return null; // an old question, already answered
                const answered = questionAnswers[i];
                if (answered) {
                  return (
                    <p className="mt-2 text-xs text-muted-foreground">
                      <span className="rounded border border-current/25 bg-current/10 px-2 py-0.5">{answered}</span>
                    </p>
                  );
                }
                if (idx !== firstUnanswered) return null; // its turn comes next
                return (
                  <div className="mt-2 flex flex-wrap gap-1">
                    {m.options.map((opt) => (
                      <button
                        key={opt}
                        disabled={busy}
                        // Smith's "Choose payment gateways" OPENS the dialog: sent as
                        // words it was a turn that asked the same question again.
                        onClick={() => (opt === PAYMENT_CHIP ? setPaymentDialog({ modules: null, mode: "edit" })
                          : opt === VERIFY_PICK_CHIP ? setVerifyPicker(true)
                          : opt === FIX_PICK_CHIP ? setFixPicker(true) : answerQuestion(i, opt))}
                        className="rounded border border-current/25 px-2 py-0.5 text-xs hover:bg-current/10"
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                );
              })()
            )}
            </div>
            )}
          </div>
        ))}

        <ThinkingTrail thoughts={run.thoughts} nodes={run.nodes} busy={busy} />

        {verifyPicker && projectId && (
          <VerifyPickerDialog projectId={projectId} onClose={() => setVerifyPicker(false)} onPick={(msg) => sendText(msg)} />
        )}

        {fixPicker && projectId && (
          <FixPickerDialog projectId={projectId} onClose={() => setFixPicker(false)} onPick={(msg) => sendText(msg)} />
        )}

        {paymentDialog && projectId && (
          <PaymentChoiceDialog
            projectId={projectId}
            appName={String(((blueprint as { application?: { name?: unknown } } | null | undefined)?.application?.name) ?? "") || undefined}
            mode={paymentDialog.mode}
            onClose={() => setPaymentDialog(null)}
            onDone={(v) => {
              const pending = paymentDialog;
              setPaymentDialog(null);
              if (pending.mode === "edit") {
                toast.success(v.payments.needed ? "Payments saved. The app's preview uses them now." : "Payments turned off.");
                return;
              }
              toast.success(v.payments.needed
                ? `Payments set: ${v.payments.gateways.map((g) => g.label).join(" and ") || "a test checkout until a gateway is chosen"}. Building now.`
                : "No payments for now. Building now.");
              buildModules(pending?.modules ?? null);
            }}
          />
        )}

        {run.status === "error" && (
          <div className="flex items-start gap-2 rounded-lg bg-destructive/10 px-3 py-2 text-sm text-destructive">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0" />
            <span>{run.error}</span>
          </div>
        )}
      </div>

      <div className="border-t p-3">
        {docs.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1" data-attached-documents="">
            {docs.map((d) => (
              <span
                key={d.id}
                className="flex items-center gap-1 rounded bg-muted px-2 py-0.5 text-xs"
                title={d.purpose === "design" ? "A design — its pages are shown to Smith and the design agents"
                                              : "Read — goes with your next message"}
              >
                {d.purpose === "design" ? <ImageIcon className="h-3 w-3" /> : <FileText className="h-3 w-3" />}
                {documentChipLabel(d)}
                {d.canBeDesign && (
                  <button type="button" data-purpose={d.purpose}
                          className="rounded border px-1 text-[10px] text-muted-foreground hover:bg-background"
                          title="Is this PDF requirements to read, or a design to follow? Click to change."
                          onClick={() => setDocumentPurpose(d.id, d.purpose === "design" ? "requirements" : "design")}>
                    {purposeLabel(d.purpose ?? "requirements")}
                  </button>
                )}
                <button type="button" aria-label={`Remove ${d.name}`} className="ml-0.5 opacity-60 hover:opacity-100"
                        onClick={() => {
                          setDocs((all) => all.filter((x) => x.id !== d.id));
                          void syncDesignation([{ id: d.id }]);
                        }}>
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        )}
        {pictures.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-1" data-attached-pictures="">
            {pictures.map((a) => (
              <span
                key={a.id}
                className="flex items-center gap-1 rounded bg-muted px-2 py-0.5 text-xs"
                title="Shown to Smith with your next message"
              >
                <ImageIcon className="h-3 w-3" />
                {a.name}
                <button type="button" data-purpose={a.purpose}
                        className="rounded border px-1 text-[10px] text-muted-foreground hover:bg-background"
                        title="A design to follow (the app is built to look like it), or a picture of a problem? Click to change."
                        onClick={() => setPicturePurpose(a.id, a.purpose === "design" ? "problem" : "design")}>
                  {purposeLabel(a.purpose)}
                </button>
                <button type="button" aria-label={`Remove ${a.name}`} className="ml-0.5 opacity-60 hover:opacity-100"
                        onClick={() => {
                          setPictures((all) => all.filter((x) => x.id !== a.id));
                          void syncDesignation([{ id: a.id }]);
                        }}>
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
        )}
        <div className="flex items-center gap-2">
          <label
            className="flex h-11 w-11 shrink-0 cursor-pointer items-center justify-center rounded-xl border text-muted-foreground hover:bg-muted"
            title="Attach a requirements document (Word, PDF), a screenshot, a design, or a spreadsheet to load in"
          >
            <Paperclip className="h-[18px] w-[18px]" />
            {/* A SPREADSHEET IS THE POINT OF THE PAPERCLIP for an owner who
                already has a business: they attach customers.xlsx and say
                "load it in" (services/smith/data_import.py). Leaving the sheet
                formats out of this list made the import unreachable from the
                panel it is driven from. */}
            <input
              type="file"
              multiple
              accept="image/png,image/jpeg,image/webp,image/gif,.txt,.md,.markdown,.csv,.tsv,.xlsx,.docx,.pdf,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
              className="hidden"
              disabled={busy}
              onChange={(e) => {
                void attach(Array.from(e.target.files ?? []));
                e.target.value = "";
              }}
            />
          </label>
          {canDictate && (
            <button
              type="button"
              onClick={dictate}
              disabled={busy || listening}
              aria-label="Dictate"
              title="Speak instead of typing"
              className={cn(
                "flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border hover:bg-muted",
                listening
                  ? "animate-pulse border-primary text-primary"
                  : "text-muted-foreground",
              )}
            >
              <Mic className="h-[18px] w-[18px]" />
            </button>
          )}
          {alreadyBuilt && (
            // Always there once the app is built: the list of paths and screens to verify, so a person never has to type a name.
            <button
              type="button"
              onClick={() => setVerifyPicker(true)}
              disabled={busy}
              aria-label="Pick what to verify"
              title="Pick what to verify: one path or one screen"
              data-open-verify-picker=""
              className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border text-muted-foreground hover:bg-muted disabled:opacity-50"
            >
              <ListChecks className="h-[18px] w-[18px]" />
            </button>
          )}
          <textarea
            ref={composerRef}
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void send();
              }
            }}
            rows={1}
            disabled={busy}
            placeholder={
              building
                ? "Building…"
                : busy
                  ? "Smith is working on your last message…"
                  : "Describe the application, or a change to it…"
            }
            className="min-h-11 flex-1 resize-none rounded-xl border bg-background px-4 py-[11px] text-sm leading-5 outline-none focus:ring-1 focus:ring-ring disabled:opacity-50"
          />
          <button
            onClick={() => void send()}
            disabled={busy || !draft.trim()}
            className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl bg-blue-600 text-white shadow-sm hover:bg-blue-700 disabled:opacity-40"
            aria-label="Send"
          >
            <Send className="h-[18px] w-[18px]" />
          </button>
        </div>
      </div>
    </div>

    {/*
      SMITH'S WORK, BESIDE THE CONVERSATION.

      A twenty-stage plan rendered as a chat bubble pushed the exchange off
      the screen, and the run somebody cares about is rarely the last thing
      said. So the transcript keeps a marker per plan and the plan itself
      lives here, where there is room for its stages, its definition and its
      approval gate.

      Hidden below `lg` rather than made narrower: this panel also renders as
      a 380px sidebar on the Blueprint page, and two columns in that is two
      unreadable ones. There the plan opens in place, as it did before.
    */}
    {/*
      A SHARE OF THE WIDTH, NOT A FIXED ONE. At 460px the column took more
      than a third of a 1280px workspace and squeezed the conversation into
      less than the Blueprint; below 360px the card's two-column rows broke.
      So it takes just over a third of what is available, between those bounds.
    */}
    <aside
      className={cn(
        "hidden shrink-0 flex-col border-l bg-muted/30 lg:flex",
        openGate === "product_model" && wideModel
          ? "w-[clamp(420px,60%,920px)]"
          : "w-[clamp(360px,36%,440px)]",
      )}
    >
      {sidePlan &&
      !(sidePlan.awaitingApproval && sidePlan.status === "complete") ? (
        // A RUN IN PROGRESS, OR ONE PICKED FROM THE TRANSCRIPT: its stages.
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {openPlan && (
            <button
              type="button"
              onClick={() => setOpenPlan(null)}
              className="mb-2 text-xs text-muted-foreground hover:text-foreground"
            >
              ← Back to the current run
            </button>
          )}
          <StageList run={sidePlan} projectId={projectId ?? undefined} />
        </div>
      ) : openGate === "requirements" && gates.data ? (
        // THE FIRST REVIEW: what the app must do.
        <RequirementsReview
          doc={bp}
          data={gates.data.requirements}
          busy={busy}
          onApprove={approveRequirements}
          onEdit={() => composerRef.current?.focus()}
          className="min-h-0 flex-1"
        />
      ) : openGate === "product_model" && gates.data ? (
        // THE SECOND: what it is made of, module by module.
        <ProductModelReview
          doc={bp}
          gates={gates.data}
          busy={busy || checkingPayments}
          wide={wideModel}
          onToggleWide={() => setWideModel((w) => !w)}
          onBuild={(m) => void buildApp(m)}
          onEdit={() => composerRef.current?.focus()}
          className="min-h-0 flex-1"
        />
      ) : hasDefinition ? (
        // THE BLUEPRINT. Read off the document rather than the run, so a
        // reload or a later turn — connecting a design, answering a question
        // — does not hide the definition or the way to say yes to it. That
        // is what used to leave the panel with no plan and no approval
        // control: the definition was finished and nothing could start.
        <>
          {openPlan && run.status === "running" && (
            <button
              type="button"
              onClick={() => setOpenPlan(null)}
              className="px-4 pt-3 text-left text-xs text-muted-foreground hover:text-foreground"
            >
              ← Back to the current run
            </button>
          )}
          {gates.data && (
            <WaitingModules gates={gates.data} busy={busy || checkingPayments} onBuild={(m) => void buildApp(m)} />
          )}
          <BlueprintSummary
            doc={bp}
            status={summaryStatus}
            onBuild={approve}
            onEdit={() => composerRef.current?.focus()}
            onAddPage={() => {
              setDraft((d) => d || "Add a page that ");
              composerRef.current?.focus();
            }}
            className="min-h-0 flex-1"
          />
        </>
      ) : sidePlan?.awaitingApproval ? (
        // The define run has finished and the document is on its way.
        <p className="mt-8 flex items-center justify-center gap-2 px-2 text-xs text-muted-foreground">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          Loading the definition…
        </p>
      ) : (
        <p className="mt-8 px-2 text-center text-xs text-muted-foreground">
          What Smith does appears here — the plan it follows, the stages as
          they run, and the Blueprint it asks you to approve.
        </p>
      )}
    </aside>
    </div>
  );
}

/**
 * The run, as §111 describes it: observable status per stage, and nothing else.
 *
 * Two counts, deliberately separate. `nodesDone/nodesTotal` is progress through
 * the graph; `callsDone` counts executor calls, which a fan-out node multiplies
 * — `page_layouts` makes one per page. Showing calls as nodes is what made an
 * earlier progress display read "44 of 22" and keep climbing.
 */
export function StageList({
  run,
  projectId,
}: {
  run: ReturnType<typeof useBlueprintRun>["run"];
  projectId?: string;
}) {
  // WHEN THIS RUN BEGAN, and a clock that moves. Elapsed time read from a
  // static render would freeze at whatever it was when a node last landed —
  // which is exactly the moment a watcher starts wondering if it hung.
  const startedAt = useRef<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  if (run.status === "running" && startedAt.current === null) {
    // A reattached run did not begin when this component mounted. Seeding the
    // clock from the server's elapsed keeps "21m 06s" from restarting at zero
    // on every reload, which would read as a run that keeps starting over.
    startedAt.current =
      Date.now() - (run.reattachedElapsedMs ?? 0);
  }
  useEffect(() => {
    if (run.status !== "running") return;
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [run.status]);
  const started = startedAt.current;
  // WHEN THE BUILD LAST MOVED. A slow call that is still alive changes
  // nothing but the clock; after a while the panel says it is still working.
  const lastMark = useRef<string | null>(null);
  const lastMovedAt = useRef<number>(Date.now());
  const mark = progressMark(run);
  if (mark !== lastMark.current) {
    lastMark.current = mark;
    lastMovedAt.current = Date.now();
  }
  const slowNote = run.status === "running" ? slowStepNote(now - lastMovedAt.current) : null;

  return (
    <div className="rounded-lg border bg-card p-3">
      <div className="mb-2 flex items-baseline justify-between">
        <span className="text-xs font-medium">
          {/*
            A define-only run stops after understanding (§25), and calling that
            "Application built" over six zeros told three different stories in
            one card. What happened is that Smith read the request; say so.
          */}
          {run.awaitingApproval
            ? "Here's what I understood"
            : run.status === "complete"
              ? // A turn can complete having planned nothing — a question
                // answered from the Blueprint, or a §72 resume with nothing
                // left to do. The body below already says nothing needed
                // redoing; the heading used to contradict it.
                run.nodesTotal > 0
                ? "Application built"
                : "Nothing needed doing"
              : run.status === "running"
                ? "Working on it"
                : "Ready"}
        </span>
        <span className="text-xs tabular-nums text-muted-foreground">
          {run.nodesTotal > 0 && `${run.nodesDone}/${run.nodesTotal}`}
          {run.callsDone > run.nodesDone && ` · ${run.callsDone} calls`}
        </span>
      </div>

      {/*
        HOW FAR, HOW LONG, AND WHAT IT IS DOING. A ten-minute build showed a
        static list of stage names, so there was no way to tell progress from
        a hang.

        The estimate comes from THIS run's own pace — elapsed divided by
        stages finished, times stages left — rather than from a stored average.
        Nothing persists a previous run's timing yet, and a remaining-time
        figure derived from the run you are watching cannot be wrong about
        which application it is describing. It settles quickly and is honest
        about being an estimate.
      */}
      {run.status === "running" && run.nodesTotal > 0 && (
        <div className="mb-2">
          <div className="h-1 overflow-hidden rounded bg-muted">
            <div
              className="h-full bg-primary transition-all duration-500"
              style={{
                width: `${Math.round((run.nodesDone / run.nodesTotal) * 100)}%`,
              }}
            />
          </div>
          <div className="mt-1 flex items-baseline justify-between text-xs text-muted-foreground">
            <span>
              {(() => {
                const busyNode = run.nodes.find((n) => n.state === "running");
                // A REATTACHED run has no node list — this client never saw
                // the stream that built one — so the stage name comes from the
                // server instead of falling back to "Thinking it through",
                // which is what an idle panel says.
                const verb = busyNode
                  ? STAGE_VERB[busyNode.key] ?? labelFor(busyNode.key)
                  : run.reattachedStage
                    ? STAGE_VERB[run.reattachedStage] ??
                      labelFor(run.reattachedStage)
                    : "Thinking it through";
                return busyNode?.subject
                  ? `${verb} · ${busyNode.subject}`
                  : verb;
              })()}
            </span>
            <span className="tabular-nums">
              {Math.round((run.nodesDone / run.nodesTotal) * 100)}%
              {started && ` · ${human(now - started)}`}
              {started && run.nodesDone > 0 &&
                run.nodesDone < run.nodesTotal &&
                ` · ~${human(
                  ((now - started) / run.nodesDone) *
                    (run.nodesTotal - run.nodesDone),
                )} left`}
            </span>
          </div>
        </div>
      )}
      {slowNote && (
        <p role="status" className="mb-2 text-xs text-muted-foreground">
          {slowNote}
        </p>
      )}

      {/*
        ROUTES THAT WILL 404, SAID OUT LOUD. A page whose composition failed
        leaves no layout, so nothing is projected for it and the route falls
        through to the catch-all — while every node completed and the run
        reported success. /tickets was missing from a generated app for a day
        before anyone opened it.
      */}
      {run.unbuilt.length > 0 && (
        <div className="mb-2 rounded-md border border-amber-500/40 bg-amber-500/10 p-2 text-xs">
          <p className="font-medium">
            {run.unbuilt.length} page
            {run.unbuilt.length === 1 ? "" : "s"} did not build
          </p>
          <ul className="mt-1 space-y-0.5 text-muted-foreground">
            {run.unbuilt.map((u, i) => (
              <li key={u.page ?? i}>{u.detail ?? u.page}</li>
            ))}
          </ul>
        </div>
      )}

      {run.nodes.length === 0 && run.status === "complete" ? (
        // A RESUMED RUN WITH NOTHING TO DO. §72 continues rather than redoes,
        // so a definition that already exists produces an empty plan and a
        // run that finishes in milliseconds. The card was gated on there
        // being stages, so this rendered as silence — indistinguishable from
        // a request that never left the browser, and the approval gate below
        // never appeared for a definition sitting right there.
        <p className="text-xs text-muted-foreground">
          I had already worked this out — nothing needed redoing.
        </p>
      ) : (
        // THE BUILD AS A LEVEL MAP, not a list. A list of stages ticking
        // off said how far and nothing about what a build is: steps running
        // side by side, a step that is twelve calls at once, the reviewer
        // sending one back. See `questModel`.
        <QuestMap run={run} projectId={projectId} />
      )}

      {run.alreadyComplete.length > 0 && (
        // §72 — a resumed run continues rather than redoing. Saying which
        // stages were kept is the difference between "fast" and "skipped".
        <p className="mt-2 flex items-center gap-1 text-xs text-muted-foreground">
          <SkipForward className="h-3 w-3" />
          {run.alreadyComplete.length} stage
          {run.alreadyComplete.length === 1 ? "" : "s"} already complete
        </p>
      )}

      {run.forecast && Object.values(run.forecast).some((v) => (v ?? 0) > 0) && (
        <dl className="mt-3 grid grid-cols-3 gap-2 border-t pt-3 text-xs">
          {(
            [
              ["pages", "Pages"],
              ["entities", "Entities"],
              ["workflows", "Workflows"],
              ["apis", "APIs"],
              ["businessRules", "Rules"],
            ] as const
          ).map(([key, label]) =>
            // Zero here means "not planned yet", not "none" — during the
            // definition nothing downstream has run. Showing 0 reads as a
            // failed build to anyone who did not write the pipeline.
            !run.forecast?.[key] ? null : (
              <div key={key}>
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="font-medium tabular-nums">
                  {run.forecast[key]}
                </dd>
              </div>
            ),
          )}
        </dl>
      )}

      {/*
        No cost line. It was here because the number was captured and unshown,
        and a build reading "$0.23" invites the reader to price their own
        request rather than judge the application — §111 asks for observable
        status, and money is not status. The figure is still in `usage` for
        anyone who wants it in the Activity log.
      */}
      {run.events.length > 0 && <EventLog events={run.events} />}
    </div>
  );
}

/**
 * What Smith is working through, while it works through it.
 *
 * A turn that composes a screen runs for around a minute behind one `message`
 * event. Until that lands the panel shows a spinner, so a long turn and a
 * stuck one are indistinguishable — which is the same complaint as the empty
 * editor panels and the unreported runs: doing something and doing nothing
 * look identical from outside.
 *
 * SECONDARY BY CONSTRUCTION. Small, muted, and gone the moment Smith speaks —
 * the answer says it better than the reasoning that reached it. §111 asks that
 * BUILD PROGRESS show observable status rather than model reasoning, and the
 * stage list still does exactly that; this is the conversation, where the
 * reasoning is shown while it happens, labelled as thinking, never as a reply.
 */
export function ThinkingTrail({
  thoughts,
  nodes = [],
  busy,
}: {
  thoughts: RunThought[];
  nodes?: RunNode[];
  busy: boolean;
}) {
  // A live elapsed clock, so a turn that runs for minutes reads as working
  // rather than hung — the reassurance the stage list gives, in the chat. Runs
  // only while busy; resets the moment the turn ends.
  const [elapsed, setElapsed] = useState(0);
  const startRef = useRef<number | null>(null);
  useEffect(() => {
    if (!busy) {
      startRef.current = null;
      setElapsed(0);
      return;
    }
    startRef.current = Date.now();
    setElapsed(0);
    const id = setInterval(() => {
      if (startRef.current) setElapsed(Date.now() - startRef.current);
    }, 1000);
    return () => clearInterval(id);
  }, [busy]);

  // Deterministic `step` events are observable status — the compose stages,
  // labelled from the same table the build stage list uses.
  const steps = thoughts.filter((t) => t.kind === "step");
  const last = thoughts[thoughts.length - 1];
  const SHOWN_STEPS = 6;

  // THE THINKING, SHOWN AS THINKING. The model's reasoning streams in as
  // fragments; joined, it is what Smith is weighing right now. It was hidden
  // after DEFECT-THINKING-LEAK, when a raw "Let me analyze this: 1. This is a
  // change request…" was painted into the chat AS IF IT WERE THE ANSWER. The
  // defect was the framing, not the content: rendered under its own
  // "Thinking" heading, muted and italic, scrolling, and gone the moment the
  // answer lands, it reads as what it is — the work in progress — and tells
  // the person what a twenty-second silence is about.
  // Each fragment is a whole thought — the server's ReasoningSink flushes at
  // sentence boundaries and trims what it flushes — so they go on their own
  // lines; joined flush, "…any visit." ran straight into "- REQ-004".
  const reasoning = thoughts
    .filter((t) => t.kind === "reasoning")
    .map((t) => t.text.trim())
    .filter(Boolean)
    .join("\n");
  const reasoningRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const el = reasoningRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [reasoning]);

  // Nothing happening and nothing to leave behind — render nothing.
  if (!busy && !steps.length) return null;

  // WHAT SMITH IS DOING, AS AN ACTION — a present participle, never a noun. The
  // running stage names it best ("Composing the screens"); failing that, the
  // last deterministic step; and when Smith is only reasoning, the honest word
  // is "Thinking". A "Thinking" header over "Generating the frontend" would
  // describe the wrong half of the turn.
  const running = nodes.find((n) => n.state === "running");
  const stepNode = last?.kind === "step" ? last.node : undefined;
  // A narrated step ("Opening /orders as Manager…", "Checking the pages this
  // change reaches…") is already the action, in the present tense; the header
  // says it rather than "Thinking" over it.
  const stepText = last?.kind === "step" && !last.node ? last.text.replace(/[.…]+$/, "").trim() : "";
  const activity =
    (running && (STAGE_VERB[running.key] ?? labelFor(running.key))) ||
    (stepNode && (STAGE_VERB[stepNode] ?? labelFor(stepNode))) ||
    stepText ||
    "Thinking";

  return (
    <div className="max-w-[90%] space-y-1 border-l-2 border-muted pl-3">
      {busy && (
        <div className="flex items-center gap-2 whitespace-nowrap text-xs leading-none text-muted-foreground">
          {/* The Tentoro Forge loader — an anvil being struck. Its own
              animation is the working signal, so no spinner is needed; rendered
              only while busy, it stops the moment the turn ends. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src="/tentoro-forge-loader.gif"
            alt=""
            aria-hidden="true"
            className="h-9 w-9 shrink-0"
          />
          <span className="font-medium text-foreground">{activity}</span>
          <span aria-hidden="true">…</span>
          {elapsed >= 1000 && (
            <span className="tabular-nums text-muted-foreground/70">
              · {human(elapsed)}
            </span>
          )}
        </div>
      )}
      {/* A long turn narrates every step; the trail keeps the last few in
          view so the compose bar is never pushed off-screen, and says how
          many came before. */}
      {steps.length > SHOWN_STEPS + 2 && (
        <p className="text-xs text-muted-foreground/70">
          … {steps.length - SHOWN_STEPS} earlier steps
        </p>
      )}
      {steps.slice(steps.length > SHOWN_STEPS + 2 ? -SHOWN_STEPS : 0).map((t, i) => (
        // Deterministic work, so it reads as status rather than thought —
        // upright, and labelled from the same table the stage list uses.
        <p key={i} className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <Circle className="h-2 w-2 shrink-0 fill-current" />
          {t.node ? labelFor(t.node) : t.text}
        </p>
      ))}
      {busy && reasoning.trim() && (
        <div
          ref={reasoningRef}
          data-testid="smith-thinking"
          aria-label="Smith's thinking"
          className="max-h-40 overflow-y-auto whitespace-pre-wrap rounded-md bg-muted/60 px-2.5 py-1.5 text-xs italic leading-relaxed text-muted-foreground"
        >
          {reasoning}
        </div>
      )}
    </div>
  );
}

/**
 * Every event the engine sent, in order.
 *
 * The stage list is a summary and summaries drop things: an event this build
 * does not model would otherwise be indistinguishable from one that never
 * arrived. Collapsed by default — §111 wants observable status, not a firehose
 * — and it carries no model reasoning, only what the orchestrator announced.
 */
function EventLog({ events }: { events: RunEventT[] }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="mt-3 border-t pt-2">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
      >
        {open ? (
          <ChevronDown className="h-3 w-3" />
        ) : (
          <ChevronRight className="h-3 w-3" />
        )}
        Activity ({events.length})
      </button>
      {open && (
        <ol className="mt-1 max-h-48 space-y-0.5 overflow-y-auto font-mono text-[11px] leading-relaxed">
          {events.map((e) => (
            <li key={e.seq} className="flex gap-2">
              <span className="shrink-0 text-muted-foreground/60">
                {String(e.seq).padStart(2, "0")}
              </span>
              <span className="text-muted-foreground">{e.detail}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

/** "1m 33s", not "93s" — seconds past a minute stop being readable. */
function _duration(secs: number): string {
  const s = Math.round(secs);
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}


export default SmithPanel;
