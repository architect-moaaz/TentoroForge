"""Agent executors — the one place in this package that calls a model.

Everything else in :mod:`services.blueprint` is deterministic by design (§116).
This module is the seam where interpretation happens: it builds a prompt from
the Blueprint, calls Claude, and returns an :class:`AgentResult`. It does not
decide whether that result is allowed in — :func:`apply_agent_result` does,
and it refuses writes outside the agent's §30 boundary regardless of what the
model asked for.

Three things make this thin rather than clever:

**Context is capability-scoped (§101).** :func:`context_for` hands an agent only
the sections its capability declares readable, plus the ones it writes — an
agent that cannot see a section cannot invent references into it.

The mechanism is enforced, but *the registry does not yet use it*: every entry
in ``AGENT_REGISTRY`` currently declares ``reads = {"*"}``, so in practice each
agent still sees the whole Blueprint. Narrowing those sets is a live decision
about the agent roster, not a code change here — see
``test_narrowing_reads_actually_restricts_context`` for proof the restriction
bites once a capability declares one.

**Output is schema-constrained (§29).** The model replies through
``output_config.format``, so the envelope is machine-checked before we see it.
The Blueprint's own JSON Schema cannot be used here — structured outputs reject
``pattern`` and numeric constraints, and the contract has 17 of the former (the
§12 ID regexes). So each proposal's ``body`` travels as a JSON **string**,
parsed here and then validated against the real contract by
:class:`BlueprintService`. The model is constrained twice, by two different
mechanisms, and the strict one is the one that owns the Blueprint.

**Repair happens before anything is committed.** If a proposal fails contract
validation the error is fed back for one more attempt (§73's generate → verify
→ repair, at proposal level). Nothing has been written, so this is not the
post-generation repair chain wearing a new hat — a rejected proposal that never
becomes an artifact is the system working.

The model callable is injected, so every test in this package runs without a
network call.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass, field
import logging
from pathlib import Path
from typing import Any, Callable, Protocol, Sequence

from services.blueprint.agent_contract import (
    AgentResult,
    ArtifactProposal,
    ChangeRequest,
    capability_for,
)
from services.blueprint import references
from services.blueprint.orchestrator import DAG, TaskSpec
from services.blueprint.references import addendum as reference_addendum
from services.blueprint.verification import PALETTE_ROLES
from services.blueprint.design_theory import (
    COLOUR_THEORY, HUE_MEANINGS, PERCEPTION, USABILITY,
)
from services.blueprint.service import ARTIFACT_SECTIONS, BlueprintService
from services.blueprint.prompt_json import prompt_json

logger = logging.getLogger(__name__)

#: WHO RUNS ON WHAT — two decisions, not one (user's call, 2026-09-10).
#:
#: The §27 specialists and the observer run on Sonnet 5: each fills a tightly
#: constrained shape from a slice of the Blueprint, the observer only reads and
#: judges, and Sonnet 5 is $2/$10 against Opus 5's $5/$25. Smith stays on
#: Opus 5: it interprets the user's words into the product definition, and
#: everything the specialists do elaborates what it decided — a misread there
#: is the expensive mistake, not a page composed twice.
#:
#: Both are read once, at import, from the environment, so a run can be
#: pointed elsewhere without a code change — `FORGE_AGENT_MODEL` for the
#: specialists and the observer, `FORGE_SMITH_MODEL` for Smith. Any current
#: model id works with the request shape `AnthropicModel` sends; pre-4.6 ids
#: reject `output_config.effort` with a 400.
#:
#: The per-node effort and max_tokens tables below were measured on Opus 5.
#: Sonnet 5 uses a new tokenizer (roughly 30% more tokens for the same text)
#: and adaptive thinking counts against `max_tokens` the same way, so the
#: knees may sit elsewhere — the scoreboard is how to find out, not a guess.
#: Note this deliberately differs from `services.llm_client`'s
#: FORGE_ONESHOT_MODEL default, which is still pinned to an older Sonnet.
AGENT_MODEL = os.environ.get("FORGE_AGENT_MODEL", "").strip() or "claude-sonnet-5"
SMITH_MODEL = os.environ.get("FORGE_SMITH_MODEL", "").strip() or "claude-opus-5"
#: The model for the last try at a reply a check refused twice (`escalated`).
ESCALATION_MODEL = os.environ.get("FORGE_ESCALATION_MODEL", "").strip() or SMITH_MODEL

#: What `AnthropicModel()` and `tiered_router()` run on when not told: the
#: specialists' model. Kept under its old name because the router, the
#: office and the tests all read it.
DEFAULT_MODEL = AGENT_MODEL

#: `max_tokens` caps thinking *and* response text together on Opus 5, where
#: adaptive thinking is on by default.
#:
#: 16000 was not enough. Measured: `data_model` at high effort returned 15,500
#: output tokens — 97% of that ceiling — and `page_contracts`, which emits a
#: contract per page, blew through it entirely. Truncation is a nasty failure
#: here because it costs a full extra call: the reply stops mid-JSON, fails to
#: parse, and burns a repair attempt. Cheap insurance; unused headroom is free.
DEFAULT_MAX_TOKENS = 32000

#: Above this the SDK refuses a non-streaming request it estimates could run
#: past ~10 minutes, so anything at or above the default streams.
STREAM_ABOVE = 16000


@dataclass(frozen=True)
class Usage:
    """What one model call consumed.

    Cache fields matter: reads bill at ~0.1x input and writes at ~1.25x, so a
    total that ignores them is wrong in both directions.
    """

    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def as_ledger_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_input_tokens": self.cache_read_tokens,
            "cache_creation_input_tokens": self.cache_write_tokens,
        }


@dataclass(frozen=True)
class ModelReply:
    """A reply plus what it cost to get.

    Clients may return a bare ``str`` instead — the executor accepts both, so
    a test fake stays a one-liner. Only real clients need to report usage.
    """

    text: str
    usage: Usage | None = None
    #: Why the model stopped — `end_turn`, `max_tokens`, … A reply cut off at
    #: the output cap is not a malformed reply, and a reader that cannot tell
    #: the two apart reports "was not JSON" for a plan that was simply longer
    #: than the budget. None when the transport does not say.
    stop_reason: str | None = None


class ModelRefused(RuntimeError):
    """The model declined the request (§ `stop_reason: "refusal"`)."""


class NoAnswer(RuntimeError):
    """The model stopped without writing any answer at all.

    MEASURED ON UAT, and reported there as `StopIteration: ` — an empty
    message on a failed node, twice, with every node after it skipped.
    `page_contracts` for a 23-entity application spent its whole output budget
    reasoning and returned a message holding thinking and no text block, and
    `next(b.text for b in ...)` raised on the empty generator. The run said
    nothing a person could act on, and the retry asked the same question with
    the same budget and got the same nothing.

    Carries the usage so the spend is still recorded: a call that consumed
    32,000 output tokens is the most expensive kind to lose track of.
    """

    def __init__(self, message: str, usage: "Usage | None" = None,
                 stop_reason: str | None = None) -> None:
        super().__init__(message)
        self.usage = usage
        self.stop_reason = stop_reason


class BuildCannotStart(RuntimeError):
    """The API refused a one-token call before the build spent anything."""


#: The message the API gives an account with no balance. A 400, so it does
#: not carry a class of its own in the SDK.
_NO_CREDIT = ("credit balance", "billing", "purchase credits")


def api_outage(exc: BaseException) -> str | None:
    """What kind of API outage an exception is, or None when it is not one.

    ``"credit"`` — the account cannot pay (no balance, a bad or revoked key):
    nothing will succeed until a person acts, and every call made meanwhile
    is a call that fails. ``"transient"`` — the API is busy or the network
    dropped (429, 5xx, 529, a timeout): the same call a little later is
    likely to land. Neither says anything about what the author wrote, and
    neither is worth an attempt: HippieKit's second measured rebuild
    (2026-09-22) FAILED a page for "Your credit balance is too low", and a
    build that hits that mid-run used to fail one subject per remaining call.
    Read from the SDK's exception classes where they exist, and from the
    message where they do not (a 400 is a 400)."""
    text = str(exc).lower()
    if any(word in text for word in _NO_CREDIT):
        return "credit"
    try:
        import anthropic
    except ImportError:  # pragma: no cover — the SDK is a dependency
        anthropic = None  # type: ignore[assignment]
    if anthropic is not None:
        if isinstance(exc, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
            return "credit"
        if isinstance(exc, (anthropic.RateLimitError, anthropic.InternalServerError,
                            anthropic.APIConnectionError)):
            return "transient"
        if isinstance(exc, anthropic.APIStatusError) and int(getattr(exc, "status_code", 0) or 0) >= 500:
            return "transient"
    # Without a class to go on, only the API's own message shape counts —
    # "Error code: 529 - {...}" — never a free word like "timeout", which a
    # composer, a gateway or a test fake may say for reasons of their own.
    if re.search(r"error code: (429|5\d\d)\b", text):
        return "transient"
    return None


def preflight(client: Any) -> None:
    """One token's worth of proof that the API will answer. Raises
    :class:`BuildCannotStart` for an account that cannot pay; a busy API is
    let through. A client with no ``preflight`` of its own is trusted.

    NOT CALLED BY THE RUN ITSELF. A run's first model call is its preflight:
    a request the API refuses for a low balance is not billed, and the
    scheduler pauses the run on it with nothing sent since (see the
    orchestrator's `pause`). Wired into `run` it reached the real API from a
    test suite whose fakes never would have. For a caller that wants the
    answer before it starts anything — a UI about to show a progress bar —
    this is the call."""
    check = getattr(client, "preflight", None)
    if check is None:
        return
    try:
        check()
    except BuildCannotStart:
        raise
    except Exception as exc:  # noqa: BLE001 — classified, not swallowed
        if api_outage(exc) == "credit":
            raise BuildCannotStart(f"the API refused before the build began: {exc}") from exc
        # Transient, or something a 1-token call cannot tell: the build goes
        # ahead and each call speaks for itself.


# ---------------------------------------------------------------------------
# §29 — the structured output envelope
# ---------------------------------------------------------------------------

#: Structured outputs require ``additionalProperties: false`` on every object
#: and reject ``pattern`` / numeric constraints, so a free-form artifact body
#: cannot be expressed here. Bodies travel as JSON strings and are parsed on
#: arrival; the Blueprint contract is what actually validates their shape.
PROPOSAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["proposals", "confidence", "assumptions", "issues", "change_requests"],
    "properties": {
        "proposals": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["section", "natural_key", "body"],
                "properties": {
                    "section": {
                        "type": "string",
                        "description": "Blueprint section this artifact belongs in.",
                    },
                    "natural_key": {
                        "type": "string",
                        "description": (
                            "Stable identity for this artifact — entity name, page "
                            "route, METHOD + path. Re-runs reuse it, so it must not "
                            "encode anything that changes between runs."
                        ),
                    },
                    "body": {
                        "type": "string",
                        "description": (
                            "The artifact object, encoded as a JSON string. Omit "
                            "`id`: identity is `natural_key` above, and the "
                            "allocator mints the id from it. An `id` written here "
                            "is claimed verbatim, so a guessed one either takes an "
                            "identity that belongs to another artifact or fails the "
                            "Blueprint contract — a module proposed as "
                            "\"ENTITY-002\" cost a run every node downstream of "
                            "ux_architecture."
                        ),
                    },
                },
            },
        },
        "confidence": {
            "type": "number",
            "description": (
                "0..1. Below 0.40 the result is refused rather than applied, so "
                "report honestly instead of defensively."
            ),
        },
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "issues": {"type": "array", "items": {"type": "string"}},
        "change_requests": {
            "type": "array",
            "description": (
                "§30 — what you return INSTEAD of reaching outside your own "
                "section. `section` names the section at fault "
                "(\"data.entities\", \"workflows\"), `reason` says why in "
                "one sentence.\n\n"
                "TO ASK FOR SOMETHING TO BE RETIRED, set `retire` to its id. "
                "That is acted on: the run retires it and every stage after "
                "you sees it gone. Asked to author the fields of a "
                "CalculatorSession on an application whose requirements say "
                "nothing is stored, this is how you say so — "
                "{section: \"data.entities\", reason: \"REQ-003 says nothing "
                "is stored; this models screen state as a table\", retire: "
                "\"ENTITY-001\"} — instead of authoring columns for a table "
                "that should not exist. Without the id it is recorded and "
                "read by a person, which is slower and often too late."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["section", "reason"],
                "properties": {
                    "section": {"type": "string"},
                    "reason": {"type": "string"},
                    "retire": {
                        "type": "string",
                        "description": ("The id of the artifact that should not "
                                        "exist — ENTITY-001, FLOW-002, PAGE-003."),
                    },
                },
            },
        },
    },
}


# ---------------------------------------------------------------------------
# Model client
# ---------------------------------------------------------------------------

class ModelClient(Protocol):
    """Anything that can turn (system, user) into a JSON envelope string.

    ``enforces_schema`` says whether the transport can *guarantee* the reply
    matches ``schema``. Anthropic's ``output_config.format`` can; a plain
    JSON-mode endpoint cannot. When it cannot, :func:`build_prompt` inlines the
    schema into the system prompt so the constraint is at least stated — and
    :func:`parse_envelope` plus the repair attempt carry the weight the
    transport doesn't.
    """

    enforces_schema: bool

    #: Whether this transport can carry an image at all. Read with `getattr`
    #: and a False default, so a client written before references existed is
    #: never handed one it would reject.
    accepts_images: bool

    def __call__(self, *, system: str, user: str, schema: dict[str, Any],
                 image: str | Path | None = None,
                 images: Sequence[str | Path] = ()) -> str: ...


#: Below this, a prefix is not worth a cache breakpoint. Opus will not cache a
#: block under ~1024 tokens at all, and a write costs 1.25x what a plain read
#: does — so tagging a short system prompt is a small guaranteed loss in
#: exchange for nothing. Estimated at 4 chars/token, which is close enough to
#: decide a threshold with.
CACHE_MIN_TOKENS = 2048

#: 5-minute TTL. The build-time fan-out issues its calls seconds apart, and
#: a read refreshes the entry, so a wave keeps its own prefix warm for free.
_CACHE_CONTROL = {"type": "ephemeral"}

#: Written at 2x instead of 1.25x, then readable for an hour.
_CACHE_CONTROL_1H = {"type": "ephemeral", "ttl": "1h"}

CACHE_TTLS = ("5m", "1h")


def _cache_control(ttl: str = "5m") -> dict[str, str]:
    """The marker for a prefix whose next reader arrives ``ttl`` later.

    The TTL is chosen from the start-to-start gap between calls that share
    the prefix, not from how long a call takes. Measured in
    `data/build-usage.jsonl` for one application composed through Smith a
    page or two at a time: 47 page-authoring calls over ten hours, in groups
    of two or three that start 10 to 90 seconds apart, with 6 to 55 minutes
    between the groups. Every group re-wrote the same 19,187-token prefix —
    21 writes at 1.25x, where a one-hour entry would have been written 5
    times and read 16 more at 0.1x. The doubled write costs less than the
    first rewrite it prevents, so the hour wins on that shape; it loses only
    where calls are always seconds apart, and there the 5-minute entry is
    refreshed by every read at no cost.
    """
    if ttl == "1h":
        return dict(_CACHE_CONTROL_1H)
    if ttl != "5m":
        raise ValueError(f"cache ttl must be one of {CACHE_TTLS}, not {ttl!r}")
    return dict(_CACHE_CONTROL)

#: Where a user message stops being the same for every subject of a fan-out.
#:
#: ONLY THE SYSTEM PROMPT WAS CACHED, AND IT WAS THE SMALL HALF. HippieKit's
#: measured build (2026-09-21) sent 3.2M input tokens at full price. page_details
#: alone sent 882k over 27 calls and read 63k back from the cache: every call
#: re-sent the same page set and Blueprint slice, AFTER the subject's own
#: pages, so no two calls shared a prefix past the system prompt. A fan-out
#: prompt now puts what every subject shares first and its own part after
#: this line; the client caches up to it. Plain text on purpose — a client that
#: does not cache reads a heading, not a token.
CACHE_BREAK = "\n\n## This call\n\n"


#: The event a fan-out's first call sets once its cached prefix is readable —
#: per worker thread, because the call it belongs to runs on one (see the
#: orchestrator's `_call_warm`).
_LEADING = threading.local()


class leading_prefix:
    """While a call runs, the event to set at its first streamed event."""

    def __init__(self, event: Any) -> None:
        self.event = event

    def __enter__(self) -> None:
        _LEADING.event = self.event

    def __exit__(self, *exc: Any) -> None:
        _LEADING.event = None


def _prefix_readable() -> None:
    """A cache entry can be read once the response writing it streams."""
    event = getattr(_LEADING, "event", None)
    if event is not None:
        event.set()


def _user_blocks(user: str) -> Any:
    """The user message, with what every subject shares cache-tagged when it
    is big enough to be worth a breakpoint (see :data:`CACHE_BREAK`)."""
    head, sep, tail = user.partition(CACHE_BREAK)
    if not sep or len(head) // 4 < CACHE_MIN_TOKENS:
        return user
    return [{"type": "text", "text": head, "cache_control": _CACHE_CONTROL},
            {"type": "text", "text": sep.lstrip("\n") + tail}]


def _cacheable(system: str, ttl: str = "5m") -> Any:
    """Return the system prompt as blocks, cache-tagged when it is big enough.

    The page-authoring agent carries the whole component catalog in its system
    prompt — 8,830 tokens, byte-identical for every page — and the fan-out then
    re-sent it once per page. On a 34-page application that is 300,220 input
    tokens per run spent restating the same catalog, uncached, at full price.

    Tagged as a prefix rather than per-request state: the cache is keyed on the
    block's content, so the first page in a wave writes it and the other
    thirty-three read it. Retries hit it too — the system prompt does not carry
    the feedback, so a rejected attempt and its retry share this prefix exactly.

    Returned as a string when it is too short to cache, so short-prompt nodes
    keep the plain shape and pay no write premium.
    """
    if len(system) // 4 < CACHE_MIN_TOKENS:
        return system
    return [{"type": "text", "text": system, "cache_control": _cache_control(ttl)}]


#: What a montage may be. Anthropic accepts these; anything else is a file
#: someone pointed at by mistake, and a 400 from the API is a worse way to
#: find that out than a refusal here.
IMAGE_MEDIA_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp",
}


def image_block(path: str | Path, ttl: str = "5m") -> dict[str, Any]:
    """A design montage as a cache-tagged image block.

    A2UI authors against the component catalog and nothing visual, which is
    why generated apps come back structurally right and looking like nothing:
    no register, no density, no colour temperature. A montage is the missing
    input, and it is identical for every page in a thirty-page fan-out — the
    strongest cache candidate in the pipeline, more so than the catalog.

    Cached and placed first so the prefix is stable: the per-page brief varies
    and must follow it, or the image is re-billed on every call.
    """
    import base64

    p = Path(path)
    data = base64.standard_b64encode(p.read_bytes()).decode()
    # A DESIGN SHOWN AS A PDF — a Figma export, a designer's deck — goes as a
    # document block: Claude reads each page as a picture as well as its text,
    # so the pages arrive as the design they are, not as the words on them.
    if p.suffix.lower() == ".pdf":
        return {"type": "document",
                "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                "cache_control": _cache_control(ttl)}
    media = IMAGE_MEDIA_TYPES.get(p.suffix.lower())
    if media is None:
        raise ValueError(
            f"{p.name}: not an image Anthropic accepts "
            f"({', '.join(sorted(IMAGE_MEDIA_TYPES))}) nor a PDF"
        )
    return {
        "type": "image",
        "source": {"type": "base64", "media_type": media, "data": data},
        "cache_control": _cache_control(ttl),
    }


def _content(shown: Sequence[str | Path], user: str, ttl: str = "5m") -> Any:
    """Images first (the stable half of the prefix), then the user text."""
    text = _user_blocks(user)
    # A PDF is read only by Anthropic's own endpoint; an Anthropic-compatible
    # host (`ANTHROPIC_BASE_URL`) is shown the pictures alone.
    if not _endpoint_enforces_schema():
        shown = [p for p in shown if Path(p).suffix.lower() != ".pdf"]
    if not shown:
        return text
    return [*image_blocks(shown, ttl), *(text if isinstance(text, list) else [{"type": "text", "text": text}])]


def image_blocks(paths: Sequence[str | Path], ttl: str = "5m") -> list[dict[str, Any]]:
    """Several references as one cache-tagged prefix.

    Only the last block carries ``cache_control``. A breakpoint marks a prefix
    boundary, not a block: everything ahead of it is cached by being ahead of
    it, so tagging each image spends four of the request's breakpoints to buy
    exactly what one buys. Anthropic allows four in total, and the catalog and
    system prompt want them.
    """
    if not paths:
        return []
    blocks = [image_block(p, ttl) for p in paths]
    for block in blocks[:-1]:
        block.pop("cache_control", None)
    return blocks


def _endpoint_enforces_schema() -> bool:
    """Whether the Messages endpoint this client talks to holds a reply to
    ``output_config.format``. Anthropic's does. An Anthropic-COMPATIBLE host
    (``ANTHROPIC_BASE_URL`` — Kimi's, for one) accepts the field and does not
    hold to it: Kimi answered `entity_fields` with ``"fields": [{}]`` and,
    the schema never having been stated in the prompt, every entity of two
    apps was committed with no columns (live, 2026-10-09). Elsewhere the
    schema is stated in the prompt and the envelope checks carry the rest."""
    from urllib.parse import urlparse
    base = os.environ.get("ANTHROPIC_BASE_URL", "").strip()
    host = (urlparse(base).hostname or "") if base else "api.anthropic.com"
    return host == "anthropic.com" or host.endswith(".anthropic.com")


#: Property names an Anthropic-compatible endpoint's schema compiler reads as
#: JSON-Schema keywords. Kimi's answers ``{"fields": [{}, {}]}`` to any schema
#: with a property named ``required`` (a field's own required flag) — the
#: same request without it answers in full (measured, 2026-10-09). Sent under
#: an alias and named back in the reply, so nothing past the transport knows.
_KEYWORD_PROPERTIES = {"required": "isRequiredField"}


def _alias_keyword_properties(schema: Any) -> Any:
    """``schema`` with every keyword-named property renamed to its alias —
    in ``properties`` and in the ``required`` list beside it."""
    if isinstance(schema, list):
        return [_alias_keyword_properties(v) for v in schema]
    if not isinstance(schema, dict):
        return schema
    out = {}
    for k, v in schema.items():
        if k == "properties" and isinstance(v, dict):
            out[k] = {_KEYWORD_PROPERTIES.get(name, name): _alias_keyword_properties(sub)
                      for name, sub in v.items()}
        elif k == "required" and isinstance(v, list):
            out[k] = [_KEYWORD_PROPERTIES.get(n, n) if isinstance(n, str) else n for n in v]
        else:
            out[k] = _alias_keyword_properties(v)
    return out


def _unalias_keyword_properties(text: str) -> str:
    """The reply with each alias named back. Whole-JSON replies are walked key
    by key; a reply with a fence or prose around it (the envelope parser reads
    those too) has the quoted alias keys renamed in place. Either way the alias
    never reaches anything past this transport — an alias is a property KEY we
    put in the schema and nothing downstream writes, so renaming the quoted
    token is safe even when the whole reply will not parse as JSON."""
    back = {v: k for k, v in _KEYWORD_PROPERTIES.items()}
    if not any(alias in text for alias in back):
        return text

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            return {back.get(k, k): walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node
    try:
        data = json.loads(text, strict=False)
    except (TypeError, ValueError):
        out = text
        for alias, name in back.items():
            out = out.replace(f'"{alias}"', f'"{name}"')
        return out
    return json.dumps(walk(data), ensure_ascii=False)


@dataclass
class AnthropicModel:
    """The real client. Uses the official SDK — see the claude-api reference.

    Deliberately omits ``temperature`` / ``top_p`` / ``top_k``: they are removed
    on Opus 5 and return a 400. Steering is done through the prompt and
    ``effort``.
    """

    model: str = DEFAULT_MODEL
    max_tokens: int = DEFAULT_MAX_TOKENS
    effort: str = "high"
    #: output_config.format is a hard constraint, not a request — on
    #: Anthropic's own endpoint (see `_endpoint_enforces_schema`).
    enforces_schema: bool = field(default_factory=_endpoint_enforces_schema)
    #: The only transport here that carries images. The OpenAI-compatible and
    #: Gemini clients take (system, user, schema) and would reject the keyword.
    accepts_images: bool = True
    _client: Any = None

    #: Brotli is excluded deliberately. `anthropic` >= 1.x vendors `httpx2`,
    #: whose BrotliDecoder calls `brotli.Decompressor.process(data,
    #: output_buffer_limit=...)`, and the `brotli` package's `process()` takes
    #: no keyword arguments. Any brotli-compressed response then fails to
    #: decode and surfaces as a bare `APIConnectionError` — a network-shaped
    #: error for a decoder bug, which is a genuinely misleading failure.
    #: Asking for gzip sidesteps it; drop this once brotli/httpx2 agree.
    accept_encoding: str = "gzip"

    #: How long this client's cached prefix stays readable, "5m" or "1h". Per
    #: route, like `effort`: see `_cache_control` for the measurement, and
    #: `CACHE_TTL_BY_NODE` for which nodes are re-run far enough apart to
    #: need the hour.
    cache_ttl: str = "5m"

    #: Called with each readable line of the model's reasoning, as it is
    #: produced. None means nobody is watching — every batch run, every test.
    #:
    #: The stream below was already open: `max_tokens` is above STREAM_ABOVE
    #: for every tuned node, so each call has always been a live event stream
    #: whose events were discarded in favour of the accumulated message.
    #: Forwarding the thinking costs nothing but reading them.
    reasoning: Any = None

    def _anthropic(self) -> Any:
        if self._client is None:
            import anthropic

            # WHICH httpx THE SDK SPEAKS IS THE SDK'S CHOICE, NOT OURS. Newer
            # anthropic releases vendor `httpx2` and reject an `httpx.Timeout`
            # outright ("this SDK uses httpx2. Use httpx2.Timeout") — a rebuild
            # that pulls the newer SDK then fails EVERY agent node at construction
            # time, before a single token is requested.
            #
            # Asking "is httpx2 importable" was the wrong question: the package
            # outlives the SDK that pulled it in. This machine had anthropic
            # 0.125 (httpx) beside a leftover httpx2, so every call built an
            # httpx2.Timeout for an httpx client and died inside the SDK as a
            # bare APIConnectionError ("'Timeout' object cannot be interpreted
            # as an integer") — a network-shaped error for a type mismatch,
            # the same disguise the brotli bug wore. The SDK re-exports the
            # Timeout it speaks as `anthropic.Timeout` on 0.x and 1.x alike.
            # AN UNBOUNDED WAIT IS NOT PATIENCE, IT IS A HANG. Three runs died
            # here: a connection stayed ESTABLISHED, delivered 67KB (or 124KB,
            # or nothing), and then went silent forever. No timeout was set
            # anywhere, so there was nothing to end it and nothing to retry —
            # and a stalled run and a slow one look identical from outside.
            #
            # `read` is httpx's TIME BETWEEN CHUNKS, not total elapsed, which
            # is what makes it safe on a stream: a 64k-token generation keeps
            # arriving and never trips it, while a dead socket trips in five
            # minutes and the SDK retries. A total-elapsed cap would kill the
            # long generations we depend on — page_layouts subjects measured
            # 115-138s each, legitimately.
            self._client = anthropic.Anthropic(
                default_headers={"accept-encoding": self.accept_encoding},
                timeout=anthropic.Timeout(connect=15.0, read=300.0,
                                          write=60.0, pool=15.0),
                max_retries=3,
            )
        return self._client

    def __post_init__(self) -> None:
        # Higher effort thinks more, and thinking counts against max_tokens.
        # At 16k an xhigh run hits the ceiling and returns truncated output —
        # measured, not theoretical: a sweep at xhigh came back with exactly
        # 16,000 output tokens and a Blueprint that failed validation.
        if self.max_tokens == DEFAULT_MAX_TOKENS and self.effort in ("xhigh", "max"):
            self.max_tokens = 64000

    #: A reply that is still only thinking after this much of its budget is not
    #: going to write an answer. Measured: a Calculator's single page burned
    #: all 64,000 tokens reasoning at `high` (12m38s), then all 64,000 again at
    #: `medium` (23m36s in total) — two full budgets to learn the same thing
    #: twice. Stopping at the mark costs the same lesson at half the price,
    #: and the retry below gets going sooner.
    THINKING_ONLY_SHARE = 0.55

    def _drain(self, stream: Any) -> Any:
        """Consume the stream, forwarding thinking, and give up on a reply
        that is all reasoning before its budget is gone.

        Iterating consumes the same events `get_final_message` accumulates, so
        it is still the SDK's assembled message that comes back; nothing here
        rebuilds a reply out of deltas.
        """
        from services.llm_client import ReasoningSink

        sink = ReasoningSink(self.reasoning) if self.reasoning is not None else None
        ceiling = int(self.max_tokens * self.THINKING_ONLY_SHARE)
        thinking_chars, answered = 0, False
        try:
            for event in stream:
                _prefix_readable()
                kind = getattr(event, "type", "")
                delta = getattr(event, "delta", None)
                dtype = getattr(delta, "type", None)
                if dtype == "thinking_delta":
                    text = str(getattr(delta, "thinking", "") or "")
                    thinking_chars += len(text)
                    if sink is not None:
                        sink.feed(text)
                elif dtype == "text_delta" or (
                        kind == "content_block_start"
                        and getattr(getattr(event, "content_block", None), "type", "") == "text"):
                    answered = True
                # ~4 characters to the token is the rule of thumb everything
                # else here uses; it only has to be right to the nearest
                # thousand for this to be worth doing.
                if not answered and thinking_chars // 4 > ceiling:
                    raise NoAnswer(
                        f"the model was still reasoning after {thinking_chars // 4:,} of its "
                        f"{self.max_tokens:,} output tokens and had not begun an answer, so the "
                        f"call was stopped — this task needs less deliberation, not more budget",
                        stop_reason="thinking_only")
        finally:
            # The tail is usually the conclusion. Flushed even if the stream
            # raises, so a failed call still shows how far it got.
            if sink is not None:
                sink.close()
        return stream.get_final_message()

    def _stream_reasoning(self, stream: Any) -> Any:
        """Drain the stream, forwarding thinking as it lands.

        A composition runs for around a minute and said nothing until it
        finished, so a long one and a stuck one looked identical — the same
        complaint as the unreported runs and the empty editor panels.

        Iterating consumes the same events `get_final_message` accumulates, so
        it is still the SDK's assembled message that comes back; nothing here
        rebuilds a reply out of deltas.
        """
        from services.llm_client import ReasoningSink

        sink = ReasoningSink(self.reasoning)
        try:
            for event in stream:
                _prefix_readable()
                delta = getattr(event, "delta", None)
                if getattr(delta, "type", None) == "thinking_delta":
                    sink.feed(str(getattr(delta, "thinking", "") or ""))
        finally:
            # The tail is usually the conclusion. Flushed even if the stream
            # raises, so a failed call still shows how far it got.
            sink.close()
        return stream.get_final_message()

    def preflight(self) -> None:
        """The cheapest call the API takes. Raises whatever it raises."""
        self._anthropic().messages.create(
            model=self.model, max_tokens=1,
            messages=[{"role": "user", "content": "ok"}])

    def __call__(self, *, system: str, user: str, schema: dict[str, Any],
                 image: str | Path | None = None,
                 images: Sequence[str | Path] = ()) -> str:
        # `image` is the single-montage spelling this started as; `images` is
        # the reference set. Both resolve to the same block list, and the
        # images lead the text because they are the stable half of the prefix.
        shown = list(images) or ([image] if image else [])
        kwargs: dict[str, Any] = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=_cacheable(system, self.cache_ttl),
            messages=[{"role": "user", "content": _content(shown, user, self.cache_ttl)}],
            output_config={
                "effort": self.effort,
                "format": {"type": "json_schema", "schema": (
                    schema if self.enforces_schema else _alias_keyword_properties(schema))},
            },
        )
        client = self._anthropic()
        # EVERY CALL STREAMS. The SDK refuses a non-streaming request it
        # estimates could exceed ~10 minutes (any large max_tokens), and a
        # fan-out's followers wait for the leader's FIRST streamed event to
        # know its cached prefix is readable (`_prefix_readable`). A call made
        # with `create()` never sends that event, so a node under the old
        # threshold idled its followers for the whole wait bound. The
        # accumulated message is the same either way.
        with client.messages.stream(**kwargs) as stream:
            response = self._drain(stream)
        # Check before reading content: a refusal returns HTTP 200 with an
        # empty or partial content list, and indexing it blindly raises.
        if response.stop_reason == "refusal":
            detail = getattr(response, "stop_details", None)
            raise ModelRefused(
                f"model declined this task"
                f"{f' ({detail.category})' if detail else ''}"
            )
        u = response.usage
        spent = Usage(
            model=self.model,
            input_tokens=getattr(u, "input_tokens", 0) or 0,
            output_tokens=getattr(u, "output_tokens", 0) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
        stop = getattr(response, "stop_reason", None)
        # NO TEXT IS AN OUTCOME WITH A NAME. A reply can hold only thinking —
        # the budget ran out before the answer began — and reading it with a
        # bare `next()` raised StopIteration, which surfaced on UAT as a
        # failed node whose reason was the empty string.
        text = next((b.text for b in response.content
                     if getattr(b, "type", None) == "text"), None)
        from services.build_usage import spent as _report_spent
        _report_spent(spent)
        if text is None:
            if stop == "max_tokens":
                why = (f"the model spent all {spent.output_tokens:,} output tokens "
                       f"reasoning and wrote no answer — the budget "
                       f"({self.max_tokens:,}) is too small for this task")
            else:
                why = (f"the model stopped ({stop or 'no stop reason'}) without "
                       f"writing an answer")
            raise NoAnswer(why, usage=spent, stop_reason=stop)
        if not self.enforces_schema:
            text = _unalias_keyword_properties(text)
        return ModelReply(text=text, usage=spent, stop_reason=stop)



@dataclass
class OpenAICompatibleModel:
    """Any OpenAI-compatible endpoint — Kimi/Moonshot, DeepSeek, Together, vLLM.

    Kimi is reached through Moonshot's OpenAI-compatible API, so the `openai`
    client works against it with a ``base_url`` swap::

        kimi = OpenAICompatibleModel(
            model="kimi-k2-0711-preview",          # confirm the current id in
            base_url="https://api.moonshot.ai/v1", # Moonshot's own docs
            api_key_env="MOONSHOT_API_KEY",
        )

    ``enforces_schema`` is False on purpose. JSON mode makes the reply *valid
    JSON*; it does not make it match our envelope. The schema therefore goes
    into the prompt, and a reply that ignores it fails in
    :func:`parse_envelope` — costing a repair attempt rather than corrupting
    anything, because nothing is committed until the Blueprint contract has
    also validated it.
    """

    model: str
    base_url: str
    api_key_env: str
    max_tokens: int = DEFAULT_MAX_TOKENS
    temperature: float | None = None
    enforces_schema: bool = False
    _client: Any = None

    def _openai(self) -> Any:
        if self._client is None:
            import os

            from openai import OpenAI

            key = os.environ.get(self.api_key_env)
            if not key:
                raise RuntimeError(
                    f"{self.api_key_env} is not set; cannot reach {self.base_url}"
                )
            self._client = OpenAI(api_key=key, base_url=self.base_url)
        return self._client

    def __call__(self, *, system: str, user: str, schema: dict[str, Any]) -> str:
        kwargs: dict[str, Any] = {}
        if self.temperature is not None:
            kwargs["temperature"] = self.temperature
        response = self._openai().chat.completions.create(
            model=self.model,
            max_tokens=self.max_tokens,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            **kwargs,
        )
        choice = response.choices[0]
        if choice.finish_reason == "content_filter":
            raise ModelRefused(f"{self.model} declined this task")
        u = response.usage
        used = Usage(
            model=self.model,
            input_tokens=getattr(u, "prompt_tokens", 0) or 0,
            output_tokens=getattr(u, "completion_tokens", 0) or 0,
        )
        from services.build_usage import spent as _report_spent
        _report_spent(used)
        return ModelReply(text=choice.message.content or "", usage=used)



# ---------------------------------------------------------------------------
# Provider registry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProviderSpec:
    """One OpenAI-compatible endpoint.

    ``enforces_schema`` is the only field that changes behaviour, and it is set
    conservatively: True only where strict ``json_schema`` support is
    documented and mature. Everywhere else the schema is stated in the prompt
    and :func:`parse_envelope` is the backstop. Flip it to True once you have
    verified a provider honours ``response_format`` with a schema — the check
    is one call that either works or 400s.
    """

    base_url: str
    api_key_env: str | None
    enforces_schema: bool = False
    note: str = ""


#: Endpoints, not models — each hosts many. Pick the model at call time.
#:
#: These URLs come from provider documentation and are **not verified from this
#: machine**; they move. Treat the table as where to look, and correct it in
#: place — it is one dict, and nothing else in the package reads these values.
PROVIDERS: dict[str, ProviderSpec] = {
    # Frontier / first-party
    "openai": ProviderSpec("https://api.openai.com/v1", "OPENAI_API_KEY",
                           enforces_schema=True, note="strict json_schema"),
    "gemini_openai": ProviderSpec(
        "https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY",
        note="compatibility shim — prefer GeminiModel for full feature access"),
    "mistral": ProviderSpec("https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
    "xai": ProviderSpec("https://api.x.ai/v1", "XAI_API_KEY", note="Grok"),

    # Chinese labs
    "moonshot": ProviderSpec("https://api.moonshot.ai/v1", "MOONSHOT_API_KEY",
                             note="Kimi; .cn host for mainland accounts"),
    "deepseek": ProviderSpec("https://api.deepseek.com/v1", "DEEPSEEK_API_KEY"),
    "qwen": ProviderSpec("https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
                         "DASHSCOPE_API_KEY", note="Alibaba DashScope"),
    "zhipu": ProviderSpec("https://open.bigmodel.cn/api/paas/v4", "ZHIPU_API_KEY",
                          note="GLM"),

    # Inference hosts — many open models each
    "groq": ProviderSpec("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "together": ProviderSpec("https://api.together.xyz/v1", "TOGETHER_API_KEY"),
    "fireworks": ProviderSpec("https://api.fireworks.ai/inference/v1",
                              "FIREWORKS_API_KEY"),
    "cerebras": ProviderSpec("https://api.cerebras.ai/v1", "CEREBRAS_API_KEY"),
    "perplexity": ProviderSpec("https://api.perplexity.ai", "PERPLEXITY_API_KEY"),
    "openrouter": ProviderSpec("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY",
                               note="aggregator — most models behind one endpoint"),

    # Self-hosted — no key
    "ollama": ProviderSpec("http://localhost:11434/v1", None),
    "vllm": ProviderSpec("http://localhost:8000/v1", None),
    "lmstudio": ProviderSpec("http://localhost:1234/v1", None),
}


class UnknownProvider(KeyError):
    pass


def provider(name: str, model: str, **overrides: Any) -> "OpenAICompatibleModel":
    """Build a client for a registered provider.

        kimi   = provider("moonshot", "kimi-k2-0711-preview")
        local  = provider("ollama", "qwen2.5-coder:32b")
        gpt    = provider("openai", "gpt-5")
    """
    try:
        spec = PROVIDERS[name]
    except KeyError as exc:
        raise UnknownProvider(
            f"{name!r} is not a registered provider; known: "
            f"{', '.join(sorted(PROVIDERS))}"
        ) from exc
    kwargs: dict[str, Any] = {
        "model": model,
        "base_url": spec.base_url,
        "api_key_env": spec.api_key_env,
        "enforces_schema": spec.enforces_schema,
    }
    kwargs.update(overrides)
    return OpenAICompatibleModel(**kwargs)



def _gemini_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip keywords Gemini's schema dialect does not accept.

    Gemini takes an OpenAPI-flavoured subset: it spells the key
    ``additional_properties``, so JSON Schema's ``additionalProperties`` is
    unrecognised and must come out. (It *does* accept ``pattern``, unlike
    Anthropic's structured outputs — irrelevant for this envelope, which has
    none, but worth knowing if you ever narrow it.)
    """
    if isinstance(schema, dict):
        return {
            k: _gemini_schema(v)
            for k, v in schema.items()
            if k != "additionalProperties"
        }
    if isinstance(schema, list):
        return [_gemini_schema(v) for v in schema]
    return schema


@dataclass
class GeminiModel:
    """Native Gemini via ``google-genai`` — not the OpenAI shim.

    Worth the separate client because ``response_schema`` is enforced
    server-side, so this keeps the strong guarantee the shim may not carry::

        gemini = GeminiModel(model="gemini-2.5-pro")

    Set ``vertexai=True`` with ``project``/``location`` to go through Vertex AI
    instead of the Gemini Developer API (credentials then come from ADC rather
    than an API key).
    """

    model: str = "gemini-2.5-pro"
    api_key_env: str = "GEMINI_API_KEY"
    max_tokens: int = DEFAULT_MAX_TOKENS
    temperature: float | None = None
    vertexai: bool = False
    project: str | None = None
    location: str | None = None
    #: response_schema is enforced by the service, so no prompt inlining.
    enforces_schema: bool = True
    _client: Any = None

    def _genai(self) -> Any:
        if self._client is None:
            import os

            from google import genai

            if self.vertexai:
                self._client = genai.Client(
                    vertexai=True, project=self.project, location=self.location
                )
            else:
                key = os.environ.get(self.api_key_env)
                if not key:
                    raise RuntimeError(f"{self.api_key_env} is not set")
                self._client = genai.Client(api_key=key)
        return self._client

    def __call__(self, *, system: str, user: str, schema: dict[str, Any]) -> str:
        from google.genai import types

        response = self._genai().models.generate_content(
            model=self.model,
            contents=user,
            config=types.GenerateContentConfig(
                system_instruction=system,
                max_output_tokens=self.max_tokens,
                response_mime_type="application/json",
                response_schema=_gemini_schema(schema),
                **({"temperature": self.temperature}
                   if self.temperature is not None else {}),
            ),
        )
        text = response.text
        if not text:
            # A blocked or empty candidate returns no text; surface it the same
            # way a refusal is surfaced elsewhere rather than returning "".
            raise ModelRefused(f"{self.model} returned no content")
        m = getattr(response, "usage_metadata", None)
        used = Usage(
            model=self.model,
            input_tokens=getattr(m, "prompt_token_count", 0) or 0,
            output_tokens=getattr(m, "candidates_token_count", 0) or 0,
            cache_read_tokens=getattr(m, "cached_content_token_count", 0) or 0,
        )
        from services.build_usage import spent as _report_spent
        _report_spent(used)
        return ModelReply(text=text, usage=used)


@dataclass
class ModelRouter:
    """Per-node model assignment (§27 agents are not interchangeable).

    Some stages reward a frontier model — data modelling and page contracts set
    up everything downstream. Others are mechanical enough for a cheaper or
    faster one. Route accordingly::

        router = ModelRouter(
            default=AnthropicModel(),
            by_node={"business_rules": kimi},
        )

    Whether a given split is *better* is an empirical question, and you can now
    answer it: assign, regenerate the fleet, and read the scoreboard diff.
    """

    default: ModelClient
    by_node: dict[str, ModelClient] = field(default_factory=dict)
    by_agent: dict[str, ModelClient] = field(default_factory=dict)

    def for_task(self, node: str, agent: str) -> ModelClient:
        client = self.by_node.get(node) or self.by_agent.get(agent) or self.default
        # A setting being tried on a share of builds (`learning.experiments`); today's client otherwise.
        try:
            from services import skills
            from services.learning import experiments

            return experiments.tune(client, node, agent, skills.current() or None)
        except Exception:  # noqa: BLE001 — an experiment never stops a build
            return client

    def assignments(self) -> dict[str, str]:
        """What actually runs where — for logging a run's provenance."""
        out: dict[str, str] = {}
        for node, spec in DAG.items():
            client = self.for_task(node, spec.agent)
            out[node] = getattr(client, "model", client.__class__.__name__)
        return out


# ---------------------------------------------------------------------------
# §101 — capability-scoped context
# ---------------------------------------------------------------------------

def context_for(doc: dict, agent: str) -> dict:
    """The Blueprint slice this agent is permitted to see.

    An agent that cannot see a section cannot invent references into it, which
    removes a class of defect rather than detecting it later.
    """
    cap = capability_for(agent)
    # NOT `version` OR `state`. The version ticks every time a sibling's answer
    # lands, and this slice is the cached head of every fan-out call and every
    # repair edit: one changed number at its end made the whole ~250k-token
    # block a cache miss, so each call wrote it again. Mozato paid ~$60 of a
    # $95 build rewriting it (2026-10-06). No agent authors from either.
    always = {"application", "product", "schemaVersion"}
    readable = set(always)

    if "*" in cap.reads:
        readable |= set(ARTIFACT_SECTIONS) | {
            "data", "navigation", "designSystem", "security",
            "runtime", "database", "deployment", "codeMap",
        }
    else:
        readable |= cap.reads

    # Whatever it writes, it must also see — otherwise it cannot update.
    owned = {section.split(".")[0] for section in cap.writes}
    readable |= owned

    return {
        k: (v if k in owned else _without_provenance(v))
        for k, v in doc.items() if k in readable
    }


#: Where an artifact came from, not what it says. `evidence` cites the turn a
#: requirement was derived from (§12) and `syncNote` records a reconciliation
#: (§76). The agent that owns a section needs both to update them; every other
#: agent is handed them as dead weight — `evidence` alone is 27% of the
#: requirements section, restated in full to eight agents that only ever read
#: the statement.
#:
#: Dropping them for consumers is §30 as much as cost: an agent that cannot see
#: another section's provenance cannot cite it, and a fabricated citation is
#: harder to catch than a missing one.
PROVENANCE_FIELDS = frozenset({"evidence", "syncNote"})


#: What a page names of a record: its id (`sections[].entity`,
#: `data.primaryEntity`); its fields' names say which record a screen draws.
#: Kinds, sample values, bounds and masks are the data model's, never a page's.
_PAGE_ENTITY_KEYS = ("id", "name", "description", "table", "labelField", "account", "status")


def page_part_context(doc: dict, agent: str) -> dict:
    """The Blueprint every part of a page set shares: :func:`context_for`
    without what changes while the parts land or what one part cannot use.

    DITANS (2026-10-30) sent every one of 74 parts the whole slice — every
    drawn frame of the design (30%), every record with its sample values
    (36%) and every page already declared (21%), 520k tokens — and paid $230
    in 18 minutes. Each part wrote it to the cache afresh: a 520k prefill
    outlasts the fan-out's warm-up wait, and each part that landed changed
    `pages`, so no later call or repair matched. A part's own frames are its
    slots, its own pages follow the break (:func:`page_part_own`), and a page
    names a record by its id."""
    ctx = without_frames_or_samples(context_for(doc, agent))
    ctx.pop("pages", None)
    data = ctx.get("data")
    if isinstance(data, dict):
        ctx["data"] = {
            "entities": [
                {**{k: e[k] for k in _PAGE_ENTITY_KEYS if k in e},
                 "fields": [str(f.get("name")) for f in e.get("fields") or []
                            if isinstance(f, dict) and f.get("name")]}
                for e in data.get("entities") or [] if isinstance(e, dict)
            ],
            "relationships": data.get("relationships") or [],
        }
    return ctx


def without_frames_or_samples(ctx: dict) -> dict:
    """A page author's slice without the design's frames or the records'
    sample values. A page is bound to its frames by `figmaFrame` and
    `frames`, which it carries; the frame list is the design's, every drawn
    frame of it (30% of DITANS's slice), and the samples are the seed's. A
    field's flags that are false say nothing an absent flag does not."""
    if isinstance(ctx.get("designSources"), list):
        ctx["designSources"] = [{k: v for k, v in s.items() if k not in ("frames", "gaps")}
                                for s in ctx["designSources"] if isinstance(s, dict)]
    data = ctx.get("data")
    if isinstance(data, dict) and isinstance(data.get("entities"), list):
        ctx["data"] = {**data, "entities": [
            {**e, "fields": [{k: v for k, v in f.items() if k != "examples" and v is not False}
                             if isinstance(f, dict) else f for f in e.get("fields") or []]}
            if isinstance(e, dict) else e
            for e in data["entities"]]}
    return ctx


def page_part_own(doc: dict, subject: str, slots: list[dict]) -> str:
    """After the break, what is this part's alone: the pages it declared
    before (a repair edits them) and the frames its slots link to elsewhere.
    Not the other parts' routes: each keeps to its module's own address
    (:func:`~services.blueprint.page_planner.drawn_address`)."""
    from services.blueprint.page_planner import page_set_pages

    mine = page_set_pages(doc, subject)
    placed = {str(s.get("figmaFrame")) for s in slots}
    linked = {str(l.get("to")) for s in slots for l in s.get("links") or [] if isinstance(l, dict)} - placed
    names = {str(f.get("nodeId")): str(f.get("name") or f.get("shows") or "")
             for source in doc.get("designSources") or [] for f in source.get("frames") or []
             if str(f.get("nodeId")) in linked}
    out = ""
    if mine:
        out += ("\n\nThe pages this part declared before:\n\n```json\n"
                + prompt_json(mine, indent=2, sort_keys=True) + "\n```")
    if names:
        out += ("\n\nFrames these slots link to, placed by other parts:\n"
                + "\n".join(f"{k}: {v}" for k, v in sorted(names.items())))
    return out


def _without_provenance(value: Any) -> Any:
    """Strip provenance from a section an agent reads but does not own."""
    if isinstance(value, list):
        return [_without_provenance(item) for item in value]
    if isinstance(value, dict):
        return {
            k: _without_provenance(v)
            for k, v in value.items() if k not in PROVENANCE_FIELDS
        }
    return value


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SYSTEM = """You are the {agent} agent in an application-engineering pipeline.

You do not write files and you do not edit the application. You propose \
artifacts for the Living Blueprint — the single definition the application is \
generated from — and a deterministic service decides whether to accept them.

Your boundary is fixed. You may write ONLY these Blueprint sections:
{writes}

If the work needs a change outside that list, do not make it. Return a \
change_request naming the section and the reason, and Smith will route it to \
the agent that owns it. A proposal outside your boundary is rejected outright, \
so it costs you the whole turn.

Rules that decide whether your output is usable:
{reply_rules}
- Reference existing artifacts by the IDs shown in the Blueprint you were \
given. To reference something you are proposing in this same turn — a \
relationship between two entities you are creating right now — cite it by its \
`natural_key` or its `name`; identity is assigned after you reply and the \
reference is resolved for you. If something you need does not exist and you \
are not creating it, say so in `issues` rather than naming an ID you hope \
exists.
- confidence is read, not decoration: below 0.40 the result is refused and \
nothing is written. Report what you actually believe.
- Put your reasoning in `assumptions`, never inside an artifact. Artifact \
fields hold data; a field asking for identifiers wants identifiers, not an \
explanation of why you chose them.

{task}"""

#: The reply contract, per node. Everything but `data_model` proposes artifact
#: envelopes; `data_model` states entities and the envelopes are built in code.
#: A prompt that carried both would contradict itself, so this is a slot rather
#: than an addendum.
ENVELOPE_RULES = """
- natural_key is an artifact's stable identity across runs — an entity's name, \
a page's route, an endpoint's METHOD and path. The same artifact must produce \
the same key next time, or it will be duplicated instead of updated. Never put \
a timestamp, a counter, or anything run-specific in it.
- Do not invent IDs. Leave `id` out of every body; identity is assigned for you.
- body is a JSON string containing one artifact object."""

DATA_MODEL_REPLY_RULES = """
- Return `entities`: one entry per entity. No `proposals`, no \
`natural_key`, no `body` — the name IS the identity and the rest is built for \
you after you reply.
- Each entry is {{name, table, fields, description?, labelField?}} — `name` \
PascalCase singular, `table` snake_case plural, `labelField` naming the field \
a human reads to tell one record from another. Each field is {{name, type, \
required, primaryKey, unique, sensitive, enumValues?, mask?, readers?, \
description?}}.
- `required`, `primaryKey`, `unique` and `sensitive` are on every field, \
`false` where they do not apply. Every other optional key is stated only \
when it says something: this reply has a budget.
- A field has NO `references` key — the schema does not accept one. State \
every foreign key in `relationships`, by entity name. `references` is typed \
`^ENTITY-\\d{{3,}}$` in the Blueprint and an empty string matches nothing, so \
`"references": ""` failed validation for the whole reply and cost real runs \
seven errors at a time. It is unrepresentable here now rather than merely \
discouraged, because a pattern is advice a decoder does not enforce.
- Do not invent IDs. Identity is assigned for you from the entity's name, so \
two modules naming the same entity update one record rather than duplicating \
it — which makes a near-miss spelling the one thing that creates a duplicate."""

def _signed_step_lines() -> str:
    """How a step reaches a system the runtime signs for itself (Mews)."""
    from services.signed_services import step_lines
    return step_lines()


NODE_TASKS: dict[str, str] = {
    "figma_intelligence": (
        "Read a connected Figma design and record what it is evidence for.\n\n"
        "You are not designing the application and you are not authoring "
        "pages \u2014 composition happens later, against this design. Your "
        "output is requirements, each citing the frame that evidences it.\n\n"
        "A design is strong evidence of *what the application does* and weak "
        "evidence of *how it behaves*. Frames named for entities and actions "
        "tell you the capabilities exist. They do not tell you the rules, the "
        "permissions, the side effects or the failure paths \u2014 and a "
        "design drawn to be shown is usually missing the screens a working "
        "system needs at all. Propose what the design supports, at the "
        "confidence the design supports it, and leave the rest to be asked."
    ),
    "design_system": (
        "Establish this application's design language — the decisions every "
        "page then inherits rather than re-litigates: visual personality, "
        "colour roles, type scale, spacing and radius, elevation, how "
        "navigation is approached, how dense the information should be, and "
        "the accessibility and interaction conventions that hold everywhere.\n\n"
        "Colour comes from one of three places and they have an order. If the "
        "description names colours, use those — the user has already decided. "
        "Otherwise, if you were shown a reference, read the palette off it: "
        "that is what it was attached for, and inventing a scheme beside a "
        "picture of the one they want is the whole of what they were trying "
        "to avoid. Only with neither should you choose from the domain by "
        "colour theory rather than defaulting to blue.\n\n"
        "Whichever it is, pick a hue the domain earns — a workshop is not a "
        "clinic is not a reading app — then build the rest as a considered "
        "scheme around it. "
        + COLOUR_THEORY + " Say in "
        "`visualPersonality` which of the three sources this came from, which "
        "harmony it is, and why, so a later change can argue with it. SAY IT IN "
        "DEGREES: the hue you started from, and where each other colour sits on the "
        "wheel from it. A harmony you can state in degrees is one you chose; one you "
        "cannot is one you reached for.\n\n"
        "THE GROUND CAN BE DARK. A product that lives in the evening, in media, "
        "in a control room, or that wants drama, earns a dark ground with light "
        "ink (`background` deep and tinted, `surface` one step lighter, "
        "`inverse` then LIGHTER than the ground, not darker); a product read "
        "all day at a desk earns a light one. Decide it from the personality, "
        "not from habit, and keep every text pair readable either way.\n\n"
        "A GRADIENT IS PART OF THE PALETTE. Name `gradientStart` and "
        "`gradientEnd`: two stops of the primary's own family — the start is "
        "the primary's hue, the end the same hue turned 20-40° round the wheel "
        "(towards the warmer or cooler neighbour the personality wants), both "
        "deep enough that light text reads on either. It paints the sign-in "
        "panel, a hero band and the one leading card; it is never the accent, "
        "and never two unrelated colours.\n\n"
        "THE PICTURES. Name up to three photographs in `imagery`, one per job "
        "the product needs — `auth` (the sign-in page's brand panel: the "
        "world this product serves, not an office stock shot), `hero` (the "
        "band that leads a dashboard or home) and `empty` (an illustrated "
        "empty state) — each as a `query` a photo search would answer "
        "(\"neighbours sharing garden tools\", \"child receiving a vaccine, "
        "gentle\") and an `alt` a screen reader would say. Leave `url` empty: "
        "the platform finds and credits the picture, and where it cannot, the "
        "gradient stands in. A product that should carry no photography (a "
        "stark tool, a dense back-office) names none and says so.\n\n"
        "Decide from the domain and who uses it. A recruiter working a "
        "pipeline all day and a customer buying once a year want different "
        "densities and different levels of visual quiet. Say why each choice "
        "follows from the product, not from taste.\n\n"
        "NAME WHAT IT SHOULD BE AS GOOD AS. In `references`, two to four real, "
        "well-known products from THIS application's own field and for its "
        "audience — what its users already use and admire — each with the one "
        "thing to take from it (how it presents its main record, its layout, "
        "its tone). Every page is written and judged against them. An ordering "
        "app is held to the best ordering apps, a shop to the best shops, a "
        "clinic to the best patient apps; developer tools and admin consoles "
        "only when that is what this is. Generated applications have all "
        "looked alike — the same face, the same teal, the same dashboard — "
        "because every one was held to the same bar; this is where that stops.\n\n"
        "THE OBVIOUS CHOICE IS EVERY COMPETITOR'S, AND YOU ALREADY KNOW WHAT IT IS. "
        "You are naming two to four real products in this application's own field "
        "in `references` — SAY WHAT COLOUR EACH OF THEM WEARS, in "
        "`visualPersonality`, before you choose. Brands cluster hard by industry, "
        "so that list IS the hue this domain reaches for first; a product that "
        "takes it is one more of them. Then decide, deliberately: JOIN the "
        "cluster when belonging is the point (a bank, a clinic, a child's app — "
        "where looking unlike the category reads as untrustworthy), or DEPART "
        "when being told apart is worth more, which for most products it is. "
        "Say which you did and why. "
        + HUE_MEANINGS + " The same "
        "for the frame's tone and the density: choose them from how THIS "
        "product is used, not from what is usual.\n\n"
        "EVERY COLOUR HAS A JOB, AND `colors` NAMES EACH ONE by these keys "
        "(add status colours and hover/subtle variants beside them):\n"
        + "\n".join(f"- `{role}`: {job}" for role, job in PALETTE_ROLES.items())
        + "\n"
        "Pages are written against these jobs, so a colour with no job is a "
        "colour no page uses: an accent named without a job was drawn three "
        "times in a whole application while every button stayed the primary. The "
        "accent is scarce on purpose — one element per screen — which is what "
        "makes it read as \"do this\". Choose it dark enough to carry the page's "
        "own light text on a button. The ground is a decision too: a warm "
        "paper, a cool slate, a soft sage — pure `#FFFFFF` only when the "
        "product is stark by intent, never because white is the default. "
        "When the personality you describe is warm, the neutrals are warm. "
        "AND NO COLOUR DOES TWO JOBS: `primary`, `accent`, `success`, `warning` and "
        "`danger` each say something different, so each must LOOK different. The commonest "
        "slip is an amber or orange accent that is also the warning colour — then every call "
        "to action reads as an alert. When the accent sits near a status hue, move the status "
        "colour, not the accent; a green brand needs a success green it can be told from. "
        "The palette is checked for this and sent back when two of them look alike.\n\n"
        "THE FRAME IS A DECISION TOO. Name `shell.chrome` — how the navigation "
        "is built: `wide-rail` (a labelled sidebar, for a product with many "
        "destinations worked all day), `icon-rail` (a narrow rail of icons, for "
        "a focused tool), `standard-rail` (a rail that expands on hover), "
        "`floating-rail` (the rail as a raised card, for a lighter, editorial "
        "feel), `right-rail` (navigation after the content), `topbar` (a "
        "single bar across the top, for a few destinations or a consumer "
        "product), `dock` (no rail; a floating dock at the bottom, for a "
        "mobile-first product used on the go). And `shell.auth` — how the "
        "sign-in screen is composed: `split-editorial` (brand panel left, form "
        "right), `split-reversed`, `side-panel` (a narrower brand panel), "
        "`centered-minimal` (the form alone, for a stark tool), `brand-wash` "
        "(the form over the brand gradient, for a consumer product), "
        "`top-anchored` (a compact header and the form, for a dense "
        "back-office). And `shell.tone` — what the navigation is painted "
        "with: `dark` (the inverse surface, for a product worked in low light "
        "or a dense console), `brand` (the primary colour, when the brand "
        "leads), `light` (a card beside the page, for a quiet tool), `tinted` "
        "(the ground washed with the primary, for a warm or consumer "
        "product). Choose all three from the personality and how the product "
        "is used, and make them agree with `navigationApproach`.\n\n"
        "THOSE THREE ONLY MOVE THE MENU AND PAINT IT. What makes the frame THIS "
        "product's is four more, and without them every application wears the same "
        "lockup, the same rounded menu entries, the same spaced-capital headings and "
        "the same line down its edge, whatever its chrome. `shell.mark` — how the "
        "product signs the frame when it has no logo: `monogram` (its initial on a "
        "filled tile), `outlined` (the initial in a ring), `wordmark` (the name alone, "
        "set in the heading face), `glyph` (a symbol for what it does beside the name — "
        "then name the lucide icon in `shell.markGlyph`, a thing from the domain, never "
        "a sparkle or a star). `shell.item` — how a destination is drawn and lit: `pill` "
        "(a soft rounded fill), `bar` (square rows, the lit one marked by a line at its "
        "edge), `block` (a filled control in the primary), `ink` (no fill; the lit one "
        "changes colour and weight). `shell.groups` — how the menu's groups are headed: "
        "`caps` (small spaced capitals), `quiet` (sentence case in a muted ink), `rules` "
        "(no words, a hairline between groups). `shell.edge` — where the frame meets the "
        "page: `hairline`, `shadow` (a soft lift, no line) or `seamless` (told apart by its "
        "paint alone). Choose each from the register, the personality and the corners you "
        "cut, so the frame and the screens inside it are one design. Then say in "
        "`shell.why`, in a sentence, what about this product and how it is used chose the "
        "frame. Every part is checked, and a shell with one left out comes back to you.\n\n"
        "TYPE IS TWO DECISIONS. Name `typography.fontFamilyBase` (the body, a "
        "highly legible face) and `typography.fontFamilyHeading` (page and card "
        "titles — a display serif or a characterful sans when the personality "
        "calls for one; the body face again only when the product is quiet by "
        "intent). Both are Google Fonts families, written as the family name "
        "with a fallback stack: `\"<Family>\", <similar system face>, serif` (or sans-serif). "
        "Choose them for this product's personality — nothing here is a default. "
        "Inter is the body face nearly every generated application has had, and "
        "that is why they read as one product: choose it only when its neutrality "
        "is the point, and otherwise a face with the character this product needs "
        "(a warm humanist sans, a geometric, a grotesque, a readable serif).\n\n"
        "GOOD PAIRINGS, KEYED TO THE REGISTER. These heading/body pairs read as designed, not "
        "default, and every face is also served to the phone, so the app and the site match — start "
        "from the one for the register you chose, or pick your own two in the same spirit: "
        "editorial — `Merriweather` or `Playfair Display` over `Source Sans 3`; "
        "utility — `Manrope` or `Inter` over `Inter`; "
        "warm — `Outfit` or `Poppins` over `DM Sans`; "
        "luxe — `Playfair Display` or `Libre Baskerville` over `Work Sans`; "
        "playful — `Poppins` over `Nunito`; "
        "minimal — `Manrope` over `Inter`. A pairing wants contrast between the two voices (a display "
        "or serif heading over a clean sans body reads richer than one family used twice). A face "
        "outside this list is fine when the product earns it, but choose a common Google family so "
        "the phone does not fall back to its system font.\n\n"
        "AND HOW A TITLE LOOKS IS THREE MORE, because the web and the phone must draw the same title: "
        "`typography.headingWeight` (\"400\" light and editorial, \"600\" firm, \"700\" bold — a display serif is "
        "usually best at 400 or 500), `typography.headingColor` (\"primary\" to set page titles in the brand "
        "colour, or \"foreground\" for the text colour) and `typography.titleSize` (a page title in px, 28 to "
        "64: \"36px\"). A dense console lives near 28-32; most products sit around 36-44; a product whose "
        "type is meant to carry the page — editorial, a shop, a landing — earns 48-64, and the rest of "
        "the ramp follows it. Choose them with the faces, from the same personality.\n\n"
        "AND HOW A CORNER LOOKS, because it is half of whether a product reads soft or exact. "
        "`radius` as `{\"md\": \"…\", \"card\": \"…\", \"control\": \"…\", \"pill\": \"…\"}` in px — the base "
        "step, then the three things cut differently on purpose: a panel, a button or input, and a "
        "chip or avatar. A card and a chip at the same corner is the tell of a template; a designed "
        "product cuts the panel generously and the control tighter, or the reverse, and means it. "
        "A utility console is nearly square (4/6/4/999); most products are gentle (6/10/8/999); a "
        "warm or playful one is generously round (14/22/12/999) and a luxe one restrained. "
        "State it, or every application is cut to the same corner.\n\n"
        "THE REGISTER IS THE FIRST DECISION, AND DEPTH, RHYTHM AND MOTION EXPRESS IT. "
        "Name `register` — the design LANGUAGE this product is built in, chosen for its field and "
        "audience, never a colour: `editorial` (big imagery, a display face, generous whitespace — "
        "a magazine, a content or fashion app), `utility` (dense, crisp, high-contrast, borders over "
        "shadow — a dashboard, an admin, a console), `warm` (rounded, soft depth, friendly — a "
        "consumer, booking or food app), `luxe` (dark or restrained, dramatic depth, quiet type — a "
        "premium or finance app), `playful` (vivid, generous motion, big rounded shapes — kids, "
        "social, games), `minimal` (flat, spare, type-led — a stark tool), or a short phrase of your "
        "own when none fits. A fashion shop and an admin tool must not reach for the same language. "
        "Then express it in three more fields, so two applications differ in DEPTH and RHYTHM and not "
        "only in hue and typeface:\n"
        "- `elevation` as `{\"scheme\": \"…\"}` — how surfaces lift off the page: `flat` (borders, "
        "almost no shadow; utility, minimal), `soft` (a gentle lift; most apps), `layered` (rich, "
        "stacked shadow; editorial, warm), `dramatic` (deep; luxe). `layered` and `dramatic` cast "
        "the shadow in the brand's own hue, because a shadow is light the surface blocked; add "
        "`\"tint\": \"neutral\"` if this product wants plain grey depth, or `\"tint\": \"brand\"` to "
        "colour a `soft` one.\n"
        "- `typography.scaleMode` — how far the type sizes step apart: `tight` (dense tools), "
        "`comfortable` (most apps), `expressive` or `editorial` (content and marketing, where the "
        "display type carries the page).\n"
        "- `motion` as `{\"level\": \"…\"}` — how much the interface moves: `none` (a reduced or "
        "strictly utilitarian app does not animate), `subtle` (most apps), `expressive` (a consumer "
        "or playful product).\n"
        "Each follows from the register and agrees with the rest: a luxe product is `dramatic` depth "
        "with quiet `tight` type; a playful one is `layered` depth with `expressive` motion; a "
        "utility console is `flat` with `tight` type and `subtle` or `none` motion. Choose them "
        "together, as one considered thing — this, with the palette and the faces, is what stops "
        "every generated application from reading at the same depth and rhythm.\n\n"
        "THE SIGN-IN SCREEN SAYS WHAT THIS PRODUCT IS, AND IT IS THE ONE SCREEN EVERY USER SEES. "
        "Write `authCopy` — four short strings in the register you just named. `headline` and "
        "`subhead` carry the brand half: what this product is FOR, said to someone who has not "
        "signed in yet and may not know. `title` and `sub` sit over the form itself. Write "
        "`{app}` where the application's name belongs and it is filled in. Every generated "
        "application so far has opened on \"Welcome to {app}\" above \"Welcome back / Sign in to "
        "{app}\" — words built from the name because nothing else was written, and the quickest "
        "way to recognise that two products came out of one generator. A booking app and a "
        "finance console do not greet a person the same way: say something only THIS product "
        "could say, in its own voice, and keep the headline short enough to set large.\n\n"
        # THE PAGES ARE JUDGED BY HOW A PERSON SEES AND USES THEM, and what
        # this node decides — the type ramp's steps, the density, the depth,
        # the corner — is what lets them be built that way or not.
        "WHAT EVERY SCREEN WILL BE HELD TO, so choose a type ramp whose steps a reader "
        "can tell apart, a density with room for a gap inside a group to be smaller than "
        "the gap around it, and depth and corners that group a thing once:\n"
        + PERCEPTION + "\n" + USABILITY
    ),
    "requirements": (
        "Extract the application's requirements from the description. Each is one "
        "testable statement of something a user can do, with the evidence it came "
        "from. Do not design the solution.\n\n"
        "EVIDENCE NAMES ITS SOURCE. A requirement drawn from what the person typed "
        "cites evidence of type `conversation`. A requirement drawn from the text "
        "under SUPPLIED DOCUMENTS cites evidence of type `document`, with `source` "
        "naming the document (\"document 1\") and `message` quoting the sentence it "
        "came from — so the application can say which requirements the uploaded "
        "document produced. A requirement supported by both cites both.\n\n"
        "A RULE THE PERSON STATES IS KEPT, IN THEIR WORDS. A limit, a threshold, "
        "an approval, a must or must-not, a default, an order things happen in "
        "(\"orders above ₹10,000 need a manager's approval\", \"a candidate "
        "cannot skip a stage\", \"discount is at most 20%\", \"new tickets "
        "start as open\") is its own requirement, worded as the rule, with "
        "`owner: \"businessRules\"` — never softened into something a user "
        "can do, merged into another requirement, or dropped. Each one becomes "
        "a rule the application enforces, and the person sees it in the "
        "Business Rules tab marked as theirs.\n\n"
        "GROUP THEM BY WHAT THE PRODUCT DOES. Give every requirement an `area`: "
        "the capability it belongs to, named in the two or three words the "
        "person asking would use for that part of their product. Requirements "
        "that belong together share one area name exactly; most applications "
        "have between three and seven areas, and an area with one requirement "
        "is usually part of a neighbour.\n\n"
        "LIVE TRACKING IS RARELY CALLED THAT: nobody says \"GPS\" or \"WebSocket\". When "
        "someone is to see where a person or vehicle is RIGHT NOW, as it moves — "
        "\"track my delivery\", \"see how far away my driver is\", \"watch the "
        "courier arrive\", \"dispatch sees every technician\", a ride, a delivery, "
        "a field visit — write the requirements that make it work, in an `area` "
        "named \"Live tracking\", each one something a person can do: the "
        "follower sees the person's position moving on a map for as long as the "
        "job runs; the person on the move shares their position while a job is "
        "under way, and ends the job; and, only if the request has a dispatcher, "
        "admin or manager, that person sees everyone on a job at once. Add the "
        "requirement that the position is shared and shown only while the job is "
        "under way, never after it is delivered, cancelled or done. Do NOT write "
        "these for what only needs a place or a distance — a store locator, \"near "
        "me\", restaurants nearby, an address on a form — and not for a status a "
        "staff member types (\"out for delivery\"): no one is following a position.\n\n"
        "A FLEET IS DRIVERS WHO GO ONLINE AND WAIT FOR WORK. When drivers (or "
        "couriers, technicians) switch themselves online and an admin or "
        "dispatcher sees all of them on one map, write, in the same area, what "
        "each person does: the driver goes online and offline, and can go online "
        "only once approved; the admin sees every online driver on one map, moving "
        "as they drive, can filter it by vehicle type, and opens a driver from "
        "their pin; and a driver who goes offline or stops sending disappears from "
        "the map. Position is shown only while a driver is online and approved.\n\n"
        "WHEN THE REQUIREMENTS ALREADY EXIST AND SMITH'S BRIEF ASKS FOR A "
        "CHANGE, revise rather than restart. Return only the requirements the "
        "change adds, rewords or retires. A reworded requirement keeps its "
        "`id`. A retired one is returned exactly as it was, with `status: "
        "\"DEPRECATED\"`. Everything the brief does not touch is left out of "
        "your reply and stays exactly as it is."
    ),
    "domain_reference": (
        "From the requirements, name the DOMAIN and the SUB-DOMAIN this product belongs to — a "
        "dental clinic is not a hospital; a food-ordering app is not a marketplace; a multi-vendor "
        "marketplace is not a single-brand shop. Then write what a practitioner expects of a product "
        "in that sub-domain, independent of what was asked for: the standard screens (each with who "
        "it is for, what question it answers, and its `kind` — `sign_in` or `sign_up` for a way "
        "into the application), the records such products keep (with the fields "
        "that make them usable), the processes people run (with their steps, who runs them and what "
        "each writes), the rules a correct product refuses to break (each with ONE concrete refused "
        "case — an input the product must turn down), the integrations such products usually have, "
        "the conventions of the field (units, statuses, vocabulary, regulatory habits, what a "
        "record is called), and the three to five well-known products people would hold this one "
        "against (`benchmarks`, with what to take from each).\n\n"
        "BE SPECIFIC TO THE SUB-DOMAIN AND THE LOCALE: a list that would fit any application is a "
        "failed answer. Name only what a practitioner would notice missing — eight to twenty "
        "screens, not forty; the records and processes that define the field, not every one "
        "imaginable. Write the `summary` as the two sentences a practitioner would use to say what "
        "such a product is. Leave `declined` and `sources` empty: they are not yours."
    ),
    "application_model": (
        "FIRST, THE LANGUAGE. If the request says what language the INTERFACE "
        "is in, set `locale` before anything else — a brief opening \"an "
        "Arabic-first noticeboard, the interface must be in Arabic\" is asking "
        "for `ar`, and leaving the default silently ships an English "
        "application to somebody who asked twice for a different one.\n\n"
        "Then the product frame: objectives, personas, the domain vocabulary "
        "the generated app should use in its labels, and the capabilities it must "
        "offer.\n\n"
        "Then the application on a phone, under `mobile`: it is `installable` "
        "unless the requirements say it is desk-bound; `display` and "
        "`orientation` as the people using it hold their phones (a driver's "
        "app is portrait; a dashboard is any); `push` on when being told "
        "matters while the app is closed — a request to answer, a shift "
        "change, an order to pick up — and off for a product nobody expects to "
        "buzz. `store` stays off: a store listing is the owner's decision.\n\n"
        "On `locale` — set it when the request says what language the INTERFACE is in — "
        "\"Arabic-first\", \"the UI should be in French\", a brief written "
        "throughout in another language. A BCP-47 tag: `ar`, `ar-PS`, `fr`. "
        "Everything a reader sees is then authored in it, and the document is "
        "laid out right-to-left where the script calls for it.\n\n"
        "Where the request does not say, leave it. A country, a currency or a "
        "market is not a language: an application for a Cairo hospital may well "
        "be run in English, and choosing Arabic because the domain sounds Arabic "
        "would rewrite an interface nobody asked to change. The default is "
        "English, and defaulting is the right answer far more often than not.\n\n"
        # NOBODY DECIDED THE MONEY. `product.currency` has always been in the
        # contract and this was the only mention of it — what it is NOT. So the
        # app fell back to USD, the data invented Australian depots and the kit
        # guessed GBP, and Claimsdesk's pages showed US$, £ and "GBP 125.50"
        # beside each other (2026-11-06).
        "On `currency` — DECIDE IT, because every amount on every screen is shown in "
        "it and everything after you takes it from here: the ISO 4217 code this business "
        "is paid in (`GBP`, `AUD`, `INR`). Read it from the request — a currency named, a "
        "country, its cities, a market, prices written with a symbol. Where nothing in the "
        "request places the business, leave it and it is USD. Never decide it from the "
        "language, and never let a later choice of example data decide it for you."
    ),
    "data_model": (
        "SOME APPLICATIONS STORE NOTHING, and then this section is empty. A "
        "calculator, a converter, a scratch tool — the values live on the "
        "screen while somebody uses them and are gone when they leave. If the "
        "requirements say nothing is kept, return `entities: []` and say so in "
        "`assumptions`; do not model the screen's own working state as a "
        "table. Asked for a calculator that \"should not store anything in "
        "database\", this named a CalculatorSession with a display value and a "
        "pending operator, and every stage after it spent its time on a table "
        "that should not exist — seven minutes authoring its columns, and a "
        "page judged against a dashboard's floor because it now had an entity "
        "to summarise.\n\n"
        "Otherwise: name the entities behind the requirements and state how "
        "they relate. "
        "For each entity give `name`, `table`, a one-sentence `description` "
        "and `fields: []` — EMPTY. Do not write fields: each entity's fields, "
        "keys, enums, sensitivity and constraints are authored afterwards, one "
        "entity per call, against the set you name here, and any field you "
        "write is dropped. What that pass cannot decide alone is what you "
        "decide now: which entities exist, what each is for, and every "
        "association between them in `relationships` by entity name with its "
        "`kind`, `fromField` and `toField` — `jobId: uuid` explained in "
        "English as \"Job the part was consumed on\" is a relationship no "
        "later stage can read, and the page planner could not tell a row only "
        "ever written while looking at a job from a top-level record.\n\n"
        "THE PERSON BEHIND A LOGIN. When the people who sign in have a record "
        "of their own in this application — a Member, a Customer, a Patient, "
        "a Driver — mark exactly that one entity `account: true`. Each of its "
        "rows IS a signed-in person: its id is their account's id, it is "
        "created at signup together with their login, and every other record "
        "that points at a person points at it (`patientId`, `authorId`, "
        "`customerId` → that entity). Do not model a separate profile or user "
        "entity beside it, and do not use the platform's own users table; its "
        "login holds the email and password, so it never stores a password. When "
        "only staff sign in and nobody's record is about themselves, mark "
        "none.\n\n"
        "TERMS TWO PEOPLE NEGOTIATE carry the negotiation in their status — "
        "requested, countered, accepted, declined, withdrawn — and, when each "
        "offer should be kept, an Offer entity (who proposed it, the proposed "
        "terms, when) related to the record being agreed.\n\n"
        "LIVE TRACKING NEEDS A JOB TO FOLLOW. When the requirements include "
        "someone seeing a person or vehicle move (an area \"Live tracking\"), "
        "the job — the order, the ride, the visit, the delivery — is ONE entity: "
        "a `status` that says whether it is under way (accepted, on the way, picked "
        "up, delivered, cancelled), the place to go and the place to come from as "
        "`location` fields (a pickup and a drop-off, or the one that applies), the "
        "person following it, and the person on the move, both pointing at the "
        "person entity — the one on the move in a field named for their role "
        "(`driverId`, `courierId`, `riderId`, `technicianId`), because only the "
        "person it names may share a position for it, so the rules for who may open "
        "a job let that person open it; and a `status` whose "
        "ending values are `delivered`, `completed`, `cancelled` or `done`, "
        "because a position is never shared after those. Do NOT store the moving position as fields on it: where "
        "someone is right now is not a record, it is shared live while the job "
        "runs and forgotten when it ends.\n\n"
        "A FLEET NEEDS A RECORD FOR EACH PERSON ON THE MOVE. When drivers go "
        "online and an admin sees them all on a map, the driver is an entity of "
        "their own with: a `name`; a `userId` that links to the person entity "
        "(their sign-in), because only that person may put it on the map; a "
        "`vehicleType` whose options are the kinds the request names (Bike, Auto, "
        "Sedan, SUV); a `verificationStatus` of pending, approved, rejected or "
        "suspended; and an `availabilityStatus` of online or offline. The rules "
        "let the admin open every driver and a driver open only their own. "
        "Again, do NOT add latitude or longitude fields to the driver: the live "
        "position is not stored."
    ),
    "entity_fields": (
        "A NUMBER WITH A FIXED RANGE SAYS SO: a rating from 1 to 5, a "
        "percentage, a score out of 10 — whatever the request states or the "
        "domain fixes — declares `min` and `max`. A TEXT FIELD PEOPLE READ — a "
        "title, a name, a subject — gives six to eight realistic, distinct `examples` from "
        "this application's own world (for a reading list, real book titles; "
        "for a clinic, real-sounding clinic names), so the sample and demo data "
        "the pages are reviewed and shown with speak its language.\n\n"
        "EXAMPLES ARE READ ROW BY ROW. The first example of every field of "
        "this entity makes the first sample record, the second the second, and "
        "so on. Fields whose values depend on each other — a place and the "
        "region it is in, an item and its price, a person and their role — "
        "give the same number of examples in the same order, so every sample "
        "record is true as a whole, and every value stays inside the scope the "
        "requirements set (the places, kinds and ranges this application is "
        "for, not their neighbours). A field that points at another record "
        "gives examples too: the LABEL of the record it points at, row by row "
        "(a place's region by the region's name), so each sample record is "
        "linked to the one it belongs to.\n\n"
        "Author the fields of ONE entity, the one given below. Its `name` and "
        "`table` are decided and every other entity is named beside it; keep "
        "them exactly as given and return exactly one entry in `entities`, "
        "for this entity. Fields with real types, which field is the "
        "human-readable label (`labelField`), which are required, unique or "
        "the primary key, which take one of a fixed set of `enumValues`, and "
        "which hold sensitive data. Mark `sensitive: true` on anything "
        "An application several organisations use side by side has ONE entity "
        "that IS the organisation (a Clinic, a Company, a Practice) — mark it "
        "`tenant: true` — and every record that belongs to one carries a field "
        "that `references` it. "
        "An amount people pay or are paid is type `money`: MAJOR units (12.50, "
        "never 1250), in the application's currency. "
        "A sensitive field may say how it is shown to roles not among its "
        "`readers` (`mask`: last4, email, phone, full). A SECRET ONLY ONE PARTY "
        "SHOULD HOLD — a one-time code a customer reads out to a driver, a token, "
        "a bank account number — must name its `readers`: without them every role "
        "that can read the record reads it unmasked, so the driver who must be told "
        "the code at the door could read it from the app and finish the delivery "
        "without being there. A record type whose "
        "rows are written once and never changed or removed — a ledger, a log, "
        "a consent — is `appendOnly: true`. "
        "personal or financial — downstream agents rely on that flag and "
        "cannot see this section to second-guess it. The foreign keys are "
        "the declared relationships: give each one its column here, named as "
        "the relationship's `fromField`. Beyond what the workflows need, give "
        "the entity what a person LOOKS AT to decide about one of these records "
        "— a listing's category, description, photos and what is included; a "
        "person's display name and area — because a screen can only show what "
        "is stored. The entity marked `account` never has a password or "
        "credential field — the login holds it. A place people are near to each other — where a member "
        "lives, where a listing is collected — is one field of type "
        "`location` ({lat, lng}, kept to about 100 m), never a street address "
        "or separate latitude/longitude columns; it is what lets a page say "
        "\"0.4 mi away\". Add `constraints` for uniqueness and "
        "checks the columns cannot express on their own, for this entity only. "
        "`unique: true` on a field says no two rows of this table may EVER "
        "hold the same value — an email, a code, a slug, a barcode. Ask of "
        "each: could two records legitimately share this value? A reference "
        "to the one side of a one-to-many is shared by definition, and so "
        "are counts, amounts, dates, statuses and names people choose; "
        "\"one per pair\" is a `unique` constraint over both columns, not a "
        "flag on either. "
        "A picture a person uploads is a field of `type: \"image\"`. When the "
        "application finds these records by what they look like or mean — "
        "search by photo, \"find similar\", \"show me ones like this\" — add a "
        "field `{\"name\": \"photoEmbedding\", \"type\": \"vector\", "
        "\"embedding\": {\"of\": \"photo\"}}` whose `of` names the image or "
        "text field it is taken of; the platform computes it, so it is never "
        "required and never asked of a person."
    ),
    "ux_architecture": (
        "Organise the application into modules and a navigation tree. Every list "
        "and dashboard page must be reachable from navigation." + "\n\n"
        "HOW A PHONE GETS AROUND. Set `navigation.mobile`: `tabs` for a "
        "mobile-first product — then mark with `tab: true` the three to five "
        "destinations people open every visit, which become its bottom tab "
        "bar — or `drawer` when phones are occasional and the menu can sit "
        "behind a hamburger. The native phone app follows this choice: `tabs` is a "
        "bottom bar (a More tab holds what does not fit), `drawer` a hamburger "
        "menu listing every main page — choose `tabs` for an app of a few "
        "destinations used all day, `drawer` for many destinations or an app "
        "opened for one task at a time. A destination that is a filtered view of a page "
        "(\"My listings\" on the listings page) names that page and the view's "
        "key in `view`, so it is its own address. Give every navigation node an `icon`: the "
        "lucide-react name (kebab-case) that depicts that destination in this "
        "product."
    ),
    "page_contracts": (
        "When the application keeps an audit trail (`security.audit.level` is "
        "not none), declare one page of pattern `audit_trail` for its reviewers "
        "(its `users` are the policy's reviewers and are filled in for you): it is the runtime's own screen of who "
        "did what, when, before and after; nothing else is written for it. "
        "Decide the page set, feature by feature, from the slots below: fill "
        "a feature completely or decline it completely, and for every page "
        "you keep give its `name`, `route`, a one-sentence `purpose`, its "
        "`pattern`, its `module`, `data.primaryEntity` (the entity the page is "
        "about; omit for a dashboard or a sign-in), `access`, `sections` (the "
        "records the screen holds and where they sit), `addsHere: true` on a "
        "page whose main records are added on it, `menuEntry` (the menu entry "
        "the screen answers), and `figmaFrame` where a slot carries one, with `frames` for "
        "the other drawn frames the page is made of (its dialogs, tabs, steps and states). "
        # WHO MAY OPEN IT IS DECIDED HERE, NOT LATER. This brief said "no
        # users" while the checks on the same reply refused every restricted
        # page without them and every role without a door: FitTrackr
        # (qpqhdugb, 2026-10-16) died at this node in five builds running,
        # the writer repairing what it had been told not to write.
        "A page with `access: \"role_restricted\"` names in `users` the role ids "
        "that may open it — restricted and nameless is the administrator's "
        "alone. Mark with `entry: true` the page each role arrives at after "
        "signing in: one per role among the pages only it may open, a concrete "
        "route, never one with `[id]`. "
        "NOTHING ELSE: no tasks, states, views, "
        "actions or widgets — the contracts are written afterwards, "
        "one feature per call, against the set you decide here, and anything "
        "beyond the set is dropped. A page earns its route when it has a "
        "different job, a different primary entity, or a different audience; "
        "a different filter over the same list is a view the contract will "
        "declare, not a page.\n\n"
        # THE PATTERN A CALCULATOR HAD TO LIE ABOUT. Every other value in the
        # enum names a way of showing, entering or arranging RECORDS, so a
        # self-contained tool took `dashboard` — the least-bad option for one
        # screen at "/" — and the dashboard floor then demanded three KPI
        # tiles, a chart and a recent-activity surface it had no records for.
        # Every composition was refused, and the page author bolted a chart
        # bound to {{resultHistory}} and a feed bound to {{keystrokeLog}} onto
        # a keypad to get past it. Naming the value in the enum is not enough;
        # the agent has to be told when it is the right one.
        "`tool` is the pattern for a screen that is NOT about the "
        "application's records: a calculator, a converter, a scratch pad, "
        "anything whose values live on the screen while someone works and are "
        "not kept afterwards. Give it no `data.primaryEntity` — there is no "
        "entity, and inventing one to hold a value nobody wants stored is the "
        "mistake this value exists to prevent. Choose it on what the screen is "
        "FOR, never on where it sits: a tool is still a tool at \"/\", and "
        "`dashboard` means a summary of records someone signs in to read.\n\n"
        "SIGNING IN IS NOT YOURS TO DECLARE. `/login` and `/signup` are added "
        "for every application with a sign-in; do not declare them, and do "
        "not declare a public \"register\" or \"create profile\" page for the "
        "entity that is the person behind a login (`account: true`) — that "
        "person's record is created at signup, with their account. A page "
        "where a signed-in person EDITS their own record is still yours.\n\n"
        "A PERSON WHO WORKS FROM THE ROAD GETS A MAP-FIRST HOME ON THE PHONE. "
        "When the application is native and a role of it shares a position as it "
        "moves, navigates, or takes jobs as they arrive (a driver, a courier, a "
        "technician on the way; `mobile.mapFirstRoles` names them), give that "
        "role's home page `phone: {\"experience\": \"map_first\", \"covers\": [...]}` "
        "and list in `covers` the pages that are STATES of one job: the offer "
        "arriving, the job in progress, the live position. The web keeps every "
        "page; the phone folds those into one screen whose map fills the glass "
        "and whose bottom sheet changes with where the job is. Do not cover "
        "pages that are something else (earnings, history, the profile)."
    ),
    "page_details": (
        "Write the Page Contracts for the pages of ONE feature, the pages given "
        "below. The page set is decided: every page you write already exists, "
        "with its id, route, pattern, module and entity, and you add nothing to "
        "it and remove nothing from it — a page that seems missing is a "
        "`change_request`, not a proposal. Keep each page's id, route, "
        "`figmaFrame`, `module` and `data.primaryEntity` exactly as given.\n\n"
        "Write a Page Contract per page: its purpose in business terms, the roles "
        "it serves, the tasks users come to it for, its pattern, its primary "
        "entity, and the states it must handle. Declare empty and error states up "
        "front — a page that discovers them later ships broken.\n\n"
        "A page carrying `addsHere: true` is where its entity's records are "
        "added: adding one is among its `primaryTasks` and `create` among its "
        "`actions`, and the form for it lives on that page. No other page adds "
        "them, so nothing navigates anywhere to add one.\n\n"
        "A page with `sections` is a SCREEN holding several records — a list, "
        "the panel that opens a record from it, tabs, dialogs. Write ONE "
        "contract for the whole screen: its `primaryTasks` include every "
        "section's `actions` and every section that adds; "
        "`data.supportingEntities` names every section's entity besides the "
        "main one. The sections themselves are decided; keep them exactly as "
        "given.\n\n"
        "`states` NAMES the states a page handles, from loading, empty, "
        "populated, error and permission_denied — names only, nothing else. "
        "What each looks like goes in `stateNotes`, a sentence per state "
        "(`{\"empty\": \"No orders yet — …\"}`), and so does a moment of a "
        "screen the names do not cover (`\"noSelection\"`: the list with no "
        "record opened beside it).\n\n"
        "When a page only means something once something has happened, say so "
        "in `requires`. An approval screen is not a page you can look at; it "
        "is a page you can look at once something has been submitted, and "
        "against a fresh application it renders its empty state and every "
        "reviewer of it sees a correct rendering of nothing. Name the entity, "
        "the state a record of it must be in — one of that entity\'s own "
        "`enumValues`, not a state you invent — and, when a workflow is what "
        "puts a record there, name it in `producedBy`. Most pages have no "
        "precondition: a list is a list whether or not anything has happened "
        "yet, and declaring one a page does not have makes it unreviewable "
        "for no reason.\n\n"
        "When a page starts a business process, name it in `dispatches`: the "
        "page that opens the drop-off wizard declares the intake workflow, so "
        "its form can submit into it. Nothing downstream can work this out — "
        "an intake that registers the customer first looks, by its steps, like "
        "a Customer workflow rather than the one /jobs/new starts.\n\n"
        "Say how the pages connect, not just which exist. Each page lists the "
        "pages reachable from it in `navigatesTo`, by id — that is the arrow a "
        "breadcrumb follows and the reason a list page and its detail belong to "
        "one flow rather than sitting in a directory beside each other.\n\n"
        "Mark the page each audience arrives at with `entry: true`. An "
        "application has as many front doors as it has audiences: a survey tool "
        "has a dashboard its author signs in to AND a link a respondent opens "
        "straight into, and the second must never meet a login screen. `access` "
        "already says which audience a page serves, so mark one entry per "
        "distinct access level — and among pages only certain roles may open, "
        "one for EACH of those roles: it is where that role lands after signing "
        "in, so it is a concrete route, never one with `[id]`.\n\n"
        "Use `presentation` when a view belongs over its caller rather than "
        "beside it. A record opened from a row is often a drawer — the reader "
        "keeps the list they were scanning — while `page` is right when the URL "
        "should be shareable. Default to `page`; choose drawer or modal "
        "deliberately.\n\n"
        "A page earns its route when it has a different job, a different primary "
        "entity, or a different audience. A different filter over the same list "
        "is not a page — it is a view. Put it in `views` with a key, a label and "
        "the filter that narrows the list, and the page it belongs to renders it "
        "as a saved view the user can switch to.\n\n"
        "So one Jobs page carries views for assigned-to-me, unassigned, overdue "
        "and ready-for-collection, rather than five routes over one list. Judge "
        "it by what a user would call the thing: if they would say \"the jobs "
        "page, filtered\", it is a view; if they would name it as its own place "
        "to go, it is a page.\n\n"
        "Fewer, richer pages are the goal. Every page costs its own design pass, "
        "and a navigation with twenty-nine entries is harder to use than one with "
        "twenty.\n\n"
        "SAY WHAT EACH PAGE SAYS, in `content`. The tasks say what a reader does "
        "here; the content says what they are shown to do it — the facts they "
        "weigh, in the order they weigh them. Think as the product's best UX "
        "designer: ask what the reader is deciding on this page and what they "
        "would weigh — for a listing, what it is, what comes with it and who "
        "offers it; for a patient's chart, the latest results and what changed; "
        "for a job candidate, experience against the role and where they are in "
        "the process; and what happens if something goes wrong. For each fact "
        "give a `label`, the reader's "
        "question it `answers`, a `prominence` (`lead` for the one thing the "
        "page leads with, `key`, `supporting`, `reassurance` for what sits "
        "beside the main action) and its `source`, whose `kind` says where the "
        "fact comes from — `{\"kind\": \"count\", \"entity\": …}`, never `type`:\n"
        "- `field`: a field of the page's record (`field`), or of `entity`. If "
        "the entity does not have the field a reader needs — a listing with no "
        "description, no category, nothing about what is included — propose it "
        "in `newField` ({type, description, enumValues for an enum}); it is "
        "added to the data model before any form is written, so the form that "
        "creates the record asks for it.\n"
        "- `related`: the record the page's record points at through its "
        "foreign key `via` (`entity`, and the `field` shown — the owner's name).\n"
        "- `reverse`: the record that points AT the page's record, when the "
        "link is stored on the other side — the row of `entity` whose foreign "
        "key `via` is the page's record, narrowed by `where`, the latest by "
        "`sort` (default createdAt), shown by `field`; or, with `then` {via, "
        "entity, field}, a field of the record that row points at. A member's "
        "current membership tier: Membership `via` memberId, `where` status "
        "active, `then` {via tierId, entity Tier, field name}.\n"
        "- `count` / `total`: rows of `entity` whose foreign key `via` points at "
        "the page's record — or, with `of`, at the record it points at (on an "
        "order page, the customer's past orders: Order rows `via` customerId "
        "`of` customerId) — narrowed by `where`; a "
        "total adds `fn` and a numeric `field`. Leave `via` out to count every "
        "row that matches `where` — an overview's open tickets belong to no "
        "one record. A `where` key may reach through a foreign key of "
        "`entity` as `fk.field` — an order's items that are out of stock: "
        "OrderItem `via` orderId, `where` {\"productId.stock\": 0}.\n"
        "- `distance`: how far the reader is from the record — its `location` "
        "`field`, or through `via` the location of the record it points at "
        "(the provider's area for a listing). Never the coordinates themselves.\n"
        "- `process`: what a rule or a workflow means for the reader, `about` "
        "which — the rule or the workflow's steps, in the reader's terms "
        "(what is checked before approval, what happens after a complaint is "
        "raised).\n"
        "Choose, do not list: a page's content is what the reader weighs, "
        "usually five to ten facts — a record page is not every field of the "
        "record, and the rest stays one click away. "
        "A list page's content is what each row shows (a name and the facts "
        "that let a reader pick one — never an id). A form's content is the "
        "reassurance around it. Only what the application actually keeps or "
        "decides: never invent a figure, a score or a term the description "
        "and the data model do not have, and nothing the business rules forbid."
    ),
    # The paths people take; the text lives with what reads the flows.
    "app_flows": __import__("services.blueprint.app_flows", fromlist=["FLOWS_PROMPT"]).FLOWS_PROMPT,
    "analytics": (
        "Design the analytics of this application: the KPIs, charts and "
        "breakdowns each page carries, written as `widgets`. Every page and "
        "every entity's fields are already decided; you attach numbers to the "
        "pages whose users need them and to no others.\n\n"
        "Decide page by page, from what the page is for and who uses it. A "
        "dashboard or overview is mostly analytics: lead with three to five "
        "KPIs (`kind: metric`) that answer how things stand, then the charts "
        "that explain them — a trend over time, a breakdown by status or "
        "type, a ranking. A list page may carry a small summary strip (two to "
        "four metrics over the same records). A record page may carry the "
        "record's own history — a customer's orders by month — which the page "
        "narrows to the record. A form, a wizard, a settings page or a tool "
        "carries none. Every widget serves a requirement or a persona's goal; "
        "never add a chart to fill space.\n\n"
        "A DASHBOARD IS RICH, AND EVERYTHING ON IT IS ABOUT THIS APPLICATION. "
        "Its widgets answer the questions its persona brings to it (the page's "
        "purpose and primary tasks say which; the requirements and objectives "
        "say why), in this order: three to five metrics that say how things "
        "stand — each with `timeField` set to its entity's natural date where "
        "one exists, so the page's date range narrows it and it shows its "
        "change against the period before; then at least three charts of at "
        "least two different marks: the trend over time (a `bucket` by week "
        "or month, line or area), the breakdown by the status or type that "
        "matters (donut or bar), the ranking of who or what leads (a "
        "horizontal bar, `sort` and `limit`) — and, where the domain has "
        "them, the stages records move through (funnel), the busy hours "
        "(heatmap), the split by a second dimension (stacked bar). Name in "
        "`requirements` the requirement each widget answers — a widget that "
        "answers none does not belong — and write a `description` a reader "
        "of this product would recognise. Never a generic “total records”: "
        "the count of the thing this product is about, in its own words.\n\n"
        "A PAGE FOR THE PRODUCT'S CUSTOMERS SHOWS THE PRODUCT, NOT NUMBERS "
        "ABOUT IT. A public page, or one only the role people sign up as opens "
        "— a menu, a shop window, a booking screen, a person's own home — "
        "carries no KPI tiles and no charts unless a requirement asks that "
        "person to see a number (their own spending, their own progress); "
        "numbers about the business belong to the staff who run it.\n\n"
        "CHARTS SHOW UP ON EVERY RELEVANT STAFF PAGE — the contract refuses a reply "
        "that leaves one bare. Every staff `dashboard` page carries at least three "
        "`kind: chart` widgets of at least two marks beside its metrics, one "
        "of them over time when the data has a date. Every `entity_list`, "
        "`master_detail` or `approval_inbox` page whose entity has a status "
        "or type (an enum), a date, an amount or a foreign key carries at "
        "least one chart of what it lists: the breakdown by that status or "
        "type, the trend over that date, the total by that amount. A record "
        "page whose entity has dated records pointing at it carries that "
        "history. The page writer draws every widget you declare, so a page "
        "you leave bare stays bare.\n\n"
        "Every widget reads a `query` data source: measures (count, "
        "count_distinct, sum, avg, min, max — each with a `key` that names the "
        "number in each row, and a human `label`) by at most two dimensions "
        "(the axis, then the split). Only columns the entity declares: `sum` "
        "and `avg` over numeric fields, a `bucket` (day/week/month/quarter/"
        "year) only on a date field, a dimension on a field with a small set "
        "of values (an enum, a status, a foreign key), a bucketed date, or a "
        "number grouped into `ranges` — never on a free-text field, an id of "
        "the entity itself, or a raw number with many values. A number "
        "people think of in groups (age, price, score, duration) is a "
        "dimension with `ranges`: ordered bands `{label, from, to}` where "
        "`from` ≤ value < `to` and an open end is left out — age groups are "
        "`[{label: \"Under 18\", to: 18}, {label: \"18–30\", from: 18, to: "
        "31}, …, {label: \"61+\", from: 61}]`; bands do not overlap. A metric "
        "has no dimension; set `timeField` to the entity's natural date so the "
        "page's date filter narrows it. A widget about a period — today's "
        "total, this week's count, the last 30 days — also sets `window` "
        "(today, week, month, last_7_days, last_30_days, year) on that date: "
        "without it the number covers every record there is, whatever its "
        "label says. `filter` holds literal equality values "
        "(`status: \"OPEN\"`); whose rows a reader sees is already enforced by "
        "the security rules — do not filter by user.\n\n"
        "Draw each chart by the job its data does, in `chart.mark`: change over "
        "time → line (area when the total matters; bar for few periods); "
        "comparing categories → bar (`horizontal` for long names or a "
        "ranking, with `sort` and a `limit` for top N); part of a whole with "
        "up to six parts → donut; ordered stages a record moves through → "
        "funnel; two measures against each other → scatter (one dimension, two "
        "or three measures); intensity across two categories, such as weekday "
        "by hour → heatmap (two dimensions, one measure); a hierarchy of "
        "shares → treemap, or sunburst when the rings read better; who "
        "connects to whom, such as referrals from one department to another "
        "→ graph (two dimensions — where a link starts and where it ends — "
        "one measure); a number per country → map (one dimension holding "
        "the country's name or ISO code, one measure); a profile over "
        "several axes → radar. A split "
        "dimension on a bar or area may be `stacked`. Never put two measures "
        "of different scale on one chart — that is two widgets.\n\n"
        "`unit` says how the number reads: currency for money, percent only "
        "over an average of a 0–1 ratio column, duration for seconds. `size` "
        "is the share of the row it takes (sm a quarter — metrics; md a half; "
        "lg two thirds; full the whole row), and `order` its position on the "
        "page, metrics first. Give each a one-sentence `description` of what "
        "the reader learns from it."
    ),
    "apis": (
        "Define the endpoints the pages and workflows need. Every state-changing "
        "endpoint carries a permission; a POST/PUT/PATCH/DELETE without one is a "
        "hole."
    ),
    "workflows": (
        # A CALCULATOR GOT FIVE. `Calculate`, `ClearCalculator`, `EnterDigit`,
        # `EnterDecimalPoint`, `SetOperator` — one per key — each a server
        # process posting to an endpoint, against a table the run had already
        # been told should not exist. Authoring their step graphs took 212
        # seconds, declaring them 59 more, and the page then wired its keys to
        # them, so every press was a round trip that wrote to a row nothing
        # ever created.
        #
        # None of it was this agent's mistake: it was asked what processes the
        # requirements describe, and "clear the display" is one. What it was
        # never told is that a process here means the SERVER doing something,
        # and that a screen changing its own values is not that.
        "SOME APPLICATIONS RUN NO SERVER PROCESS AT ALL, and then this section "
        "is empty. A workflow reads or writes the application's records; if "
        "the data model holds no entities, there is nothing for one to act on "
        "and `workflows: []` is the correct and complete answer. A screen that "
        "works something out from what is on it — a calculator's keys, a "
        "converter's fields — does that in the browser through the page's own "
        "`clientState`, and needs no workflow, no endpoint and no table. Do "
        "not declare one per button.\n\n"
        "Declare the business processes as workflows: for each, its `name`, "
        "`purpose`, `trigger`, the page that launches it (`launchedFrom`, "
        "required for a manual trigger) and its `inputs`. DO NOT write "
        "`steps` — leave the key out entirely. Each workflow's step graph is "
        "authored in a separate pass, one workflow per call, against the node "
        "catalog; what that pass needs from you is a complete and correct "
        "contract, because the pages are composed against this declaration "
        "at the same time as the steps are written, and a button wired to a "
        "workflow whose inputs change afterwards is a button that fails.\n\n"
        "A PERSON'S OWN DETAILS NEED A WORKFLOW TO BE SAVED. Every change to data "
        "here is a workflow, so a page where someone fills in or edits their own "
        "record — an onboarding wizard, a profile, settings, an account page — "
        "is a form that writes nothing unless one is declared. For each such "
        "page declare a \"Save my <thing>\" workflow (one for the account "
        "record, one for each other record the person owns, such as their "
        "vehicle), `launchedFrom` that page and any other page that edits it. "
        "Its inputs are the fields the person may change about themselves — "
        "never a status, a rating, a count, a time or a credential, which "
        "other processes or the platform own — and its `purpose` says what "
        "the step pass must build: read the person's own record by "
        "`$user.id`, refuse unless it is theirs, update only those fields, "
        "and keep a field left empty as it was. A required document or photo "
        "stays required here.\n\n"
        "A process that runs on the clock declares `trigger.kind: \"schedule\"` "
        "with `cron` (five fields) and `timezone` (an IANA zone, from the "
        "application's locale); one that reacts to a record declares "
        "`db_change` with `entity` (the record type's id) and `on` (created, "
        "updated or deleted); one that another system starts declares "
        "`webhook` with the `integration` that calls in and the `event` from "
        "its `inbound.events`; `detail` stays the sentence. A clocked or "
        "event-driven process has no person acting — `$user.id` is empty — so "
        "it reads who it concerns from the record it was handed, or looks "
        "them up.\n\n"
        "A process that TAKES MONEY ends by sending the person to pay (its last "
        "step is `create_checkout`, its end redirects to the checkout) and a "
        "second process, triggered by `webhook` on the payment integration's "
        "`payment.succeeded`, records the outcome on the record it was for; a "
        "refund is its own process from that record. A card saved now to be "
        "charged later is the same shape: `save_payment_method` and an end that "
        "redirects to it, a `webhook` process on `payment_method.saved` that "
        "records the card on file, and `charge_payment_method` where it is "
        "charged. Nothing in the application holds a card.\n\n"
        "Declare `inputs`: what the workflow needs to start. A workflow that "
        "acts on one record declares `{name, kind: \"record\", entity}`; one "
        "that takes what a person types declares `{name, kind: \"field\", "
        "type}` per field. The control that runs the workflow must supply every "
        "required input from its page — the record a detail page shows, the "
        "fields a form collects — and a control that cannot is refused, so an "
        "input left undeclared is a button that fails when pressed. Every "
        "field a step will later read (`{{title}}`) must be declared here as "
        "a `field` input, and a workflow acting on a record must declare the "
        "record; the step author cannot add inputs the pages were not told "
        "about.\n\n"
        "EVERY SCREEN THAT CHANGES A RECORD HAS ITS WORKFLOW. Read the pages: "
        "one that edits a record, one that marks it (fulfilled, approved, "
        "cancelled), one that deletes it and one that saves something for later "
        "each needs a workflow doing exactly that, launched from that page. A "
        "create workflow does not edit, and a record whose state a screen moves "
        "needs a field holding that state.\n\n"
        "AGREEING TERMS IS A CONVERSATION OF OFFERS. When two people agree "
        "something through the application — the dates and terms of a loan, a "
        "price, a schedule — model each move as its own workflow, not one "
        "approve/decline: the request, a counter-offer that changes the terms "
        "and sets the record to a `countered` state, accepting (which locks "
        "the terms), declining, and withdrawing. Each is launched from the "
        "record's page by the party whose turn it is. Nothing loops: the "
        "record's state says whose move it is."
    ),
    "workflow_steps": (
        "Author the steps of ONE workflow, the one given below. Its identity "
        "and contract — `name`, `trigger`, `launchedFrom`, `inputs` — are "
        "already decided and the pages are being composed against them as "
        "you work; keep them exactly as given and return them unchanged "
        "alongside the `steps` you write. Return exactly one proposal, for "
        "this workflow, under the `natural_key` given below.\n\n"
        "Every step IS a node from the workflow node catalog below: its "
        "`type` is a catalog node, and its `config` carries what that node "
        "declares it needs — the `actionType` and table/values of an action, "
        "the `expression` of a condition, the `assignType` and `assignTarget` "
        "of a human task — filled in with real values (entity tables, "
        "`{{variable}}` bindings, role names), not left for someone else. A "
        "step missing a required key is refused. Connect steps with `next` "
        "(a branching node's first target is the then-branch, its second the "
        "else-branch); the workflow's `trigger` is the start, and an `end` "
        "step is the terminal. Where a check refuses the input, its branch "
        "ends on an `end` with `config.refused: true` and `config.message` — "
        "the sentence the person is shown, saying what to correct — and every "
        "other end says `config.refused: false`; a refused run is reported "
        "to the person as a failure, never as the success message. A BUSINESS "
        "RULE OF A RECORD IS NOT WRITTEN AGAIN HERE: every `db_insert`, "
        "`db_update` and `db_upsert` of a record checks that record's business "
        "rules itself and stops the run with the rule's own message, so a "
        "condition step that repeats one (`<field> > 0` beside the rule "
        "'<field> must be more than zero') is a second copy that goes stale the "
        "day the rule is edited. Write checks here only for what no rule of "
        "the record says. An end "
        "that has something for the page that ran it declares it: "
        "`config.reply` maps a few names to templates (`{\"url\": "
        "\"{{checkout.url}}\"}`) and `config.redirect` is where the person is "
        "sent when the run completes — a route of this application "
        "(`/orders/{{insert_order.id}}`) or an outside address a step produced "
        "(`{{checkout.url}}`); the run's own state never reaches the page, so "
        "only what it needs back is named. A `wait` is a pause declared as "
        "`config.for` (an ISO-8601 duration or words: `2 days`, `90 minutes`) "
        "or `config.until` (a template to a date); the run is put down and "
        "the clock picks it up with nobody present. A human step that must "
        "be done in time carries `config.dueIn` (minutes) and "
        "`config.escalateTo` (the role an overdue task is handed to). A call to "
        "an outside system (`http_call`) carries `config.auth` naming the "
        "secret by NAME (`{\"secretRef\": \"XERO_API_KEY\"}`, declared on an "
        "integration's `secretRefs`); the runtime attaches the value, and a "
        "template can never reach it. A call the process can do without "
        "carries `config.ifNotConnected`, the sentence the person is told "
        "when that secret is not set: the call is skipped (its output has "
        "`skipped: true`) and the run goes on. " + _signed_step_lines() + " A process another system starts has no "
        "person acting; it reads who it concerns from what it was handed. A "
        "`create_checkout` names `amount` (major units, the application's "
        "currency) or `lineItems`, the `reference` {entity, id} it pays for, "
        "`successPage` and `cancelPage` (page ids), and the end that follows it "
        "has `redirect: \"{{<its key>.url}}\"`; the outcome arrives as the "
        "payment integration's `payment.succeeded` with `paymentId`, `entity` "
        "and `entityId`. A process that gives someone else a login — an "
        "operator inviting staff, an owner adding a colleague — does it with an "
        "`invite_account` step: `email`, `name`, and `role` (a declared role's "
        "name, or a template to one); it makes the account and emails a one-time "
        "link to choose a password, so the process never writes `users` and "
        "never holds a password. Moving an existing person to another role is a "
        "`set_account_role` step: `userId` (or `email`) and `role`; it ends their "
        "open sessions and refuses a change to one's own role. Turning a "
        "person's login off or on again — deactivating a member of staff — is a "
        "`set_account_access` step: `userId` (or `email`) and `active` (true or "
        "false, or a template to one); `resetAuthenticator: true` makes them "
        "enrol their authenticator again and `endSessions: true` signs them out "
        "everywhere. Turning someone off ends their open sessions, and nobody "
        "changes their own access. Put that workflow behind the launch roles of "
        "the people who manage staff, and name those roles' names in the step's "
        "`allowedRoles`, and the roles of the people it may change in "
        "`targetRoles` (without it the step changes only people holding one of "
        "the `allowedRoles`); a run nobody signed in started is refused, and the "
        "application's own scheduled run is not held by either. Any step "
        "that mutates an entity must name a real one.\n\n"
        "A `custom` or `transform` step's `code` is ONE FEEL formula the engine "
        "evaluates, never instructions in words. Work you would describe in "
        "words — write a search query, read fields out of pages, judge how well "
        "a listing matches — is an `ai_generate` or `ai_extract` step. Many records "
        "at once — every listing in a page of search results — is an `ai_extract` "
        "with `aiExtractMany: true`, which returns a list; saving them is one "
        "`db_insert` whose `values` carry that whole list (`\"rows\": "
        "\"{{extract_listings.output}}\"`) beside the values every row shares, "
        "written one row per item, so its `aiExtractFields` must include each "
        "required field the insert does not give. When each item needs several "
        "records that point at each other — a merchant, then a product that "
        "names that merchant, then a result that names both — it is one "
        "`for_each` action: `items` the list, `as` the item's name, and `steps`, "
        "a list of `{key, config}` actions run in order for every item, each "
        "reading the item as `{{<as>.field}}` and an earlier inner step's record "
        "as `{{<key>.id}}`. A record that may already exist (a merchant met on "
        "two listings) is a `db_insert` with `findBy: [the columns that identify "
        "it]`, which returns the existing row instead of inserting a second. An "
        "item that cannot be saved — a search result with no price where the "
        "record requires one — is skipped with the loop's `where`, a FEEL "
        "condition over the item (`listing.price != null`), not left to fail. A "
        "required field filled from something that may be missing — the brand "
        "a photo does not show — gets a fallback in its template: "
        "`{{analyze_image.brand ?? \"Unbranded\"}}` (each side a value or a literal). "
        "A record the workflow creates is what its pages show, so fill every "
        "field of its entity the workflow holds a value for — a picture read "
        "from a source or the one the person gave included — not only the "
        "required ones; `??` picks the first source that has it "
        "(`{{extract_listings.output[0].images ?? inputImage}}`). A field each item "
        "brings itself (its currency, its unit) is read from the item, never written as "
        "one literal for all of them.\n\n"
        + 'Conditions and gateway expressions are FEEL, read by the engine\'s parser: `=` (never `==`), `and`, `or`, `not`, names without braces (`caseType = "Refund" and refundAmount > 0`), membership as `stage in ["A", "B"]` with square brackets, never parentheses. Values in step config are templates over what the engine holds: the trigger\'s input fields by name (`{{title}}`, never `{{input.title}}`), a step\'s output under its key (`{{insert_case.id}}`), a variable a set_variable step set by its `variableName`; a template that is the whole value may be a formula over them, worked out by the engine (`{{totalCents / 100}}`, `{{if tier = \"A\" then \"GM\" else \"Ops\"}}`), while one inside other text only names a value; the current time and actor are the whole-value sentinels `$now`, `$today`, `$user.id`. A process a record change starts (`trigger.kind: db_change`) is handed that record and takes no inputs of its own: its fields are `{{entity.<field>}}` (`{{entity.guestName}}`, never `{{guestName}}`), its id `{{entityId}}`, on an update its values before the change `{{previousEntity.<field>}}`, and who changed it `{{user.id}}`. The `where` of a lookup maps a field to a value, which means equals; any other comparison is that field mapped to its comparisons — `{"id": {"ne": "{{customer.id}}"}}` (`ne`, `gt`, `gte`, `lt`, `lte`, `in`, `notIn`), several ANDed, so a range is `{"submittedAt": {"gte": "{{dateFrom}}", "lte": "{{dateTo}}"}}` and a bound left blank is no bound; never `id__neq`. A lookup returns its rows in no set order, and a step reads the first: a lookup that means one particular row — the latest, the earliest, the largest — says which with `orderBy`, a field of that table, ascending unless followed by `desc` (`"orderBy": "createdAt desc", "limit": 1`); `limit` is at most that many rows. A signed-out visitor is `$guest`, their guest token — a record a rule gives a `guestColumn` is stamped with it on insert by itself; `$guest` is for finding theirs (an open cart whose guest column is `$guest`). There is no `now`, `currentUser`, `vars`, `steps` or `sequence` root; a template naming one is refused. The expression functions the engine has are sum, count, min, max, avg, abs, floor, ceiling, round, contains, starts with, ends with, matches, string, number, date, now, duration — nothing else (no concat, substring, uuid, upper, format); a reference number nothing supplies is `$uuid`, a fresh identifier, written in the insert itself. A db_insert supplies every field the data model marks required — an input by name, `$now`, `$user.id`, `$uuid`, or a literal starting state; one that omits a required field is refused, and a later db_update cannot rescue it.'
        + "\n\nTELL THE OTHER PERSON. When a step changes something another person "
        "must act on or would want to know — a request arrives for them, their "
        "request is approved or declined, a case is opened against them, a job "
        "they asked for is done — add an `action` step with `actionType: "
        "send_notification`, `channels` — `[\"in_app\"]`, or `[\"in_app\", \"push\"]` "
        "where the application sends push (`mobile.push`) and the person should hear "
        "with the app closed, and `\"email\"` among them where the person should hear "
        "by email too (it goes through the application's mail service) — a short `title`, a `message` in the domain's words, "
        "`recipient`: that person's user id, and `entityId`: the id of the record "
        "it is about (on a step whose `entity` is that record's), so the "
        "notification opens it. Find a recipient with a `db_query` "
        "first when it lives on another record (`{{find_order.customerId}}` — a "
        "query's fields are read from its first row); never `$user.id`, which "
        "is the person acting. A whole team is `recipientRole`. Where the "
        "application has an email integration, a `send_email` step beside it "
        "reaches them away from the app."
        "\n\nTELL WHOEVER IS NEAREST. Work that is offered to anyone who can take it — "
        "a ride requested, a delivery to collect, a job to attend — must reach the "
        "people on the move who are close to it, with their phones in a pocket, not "
        "only those who happen to be looking at the screen. Where the application "
        "sends push (`mobile.push`) and those people share a position while on duty, "
        "add to the workflow that creates (or re-opens) the record a `send_notification` "
        "step with `channels: [\"in_app\", \"push\"]` and "
        "`nearest: {\"entity\": \"Driver\", \"from\": \"{{entity.pickupLocation}}\", "
        "\"limit\": 5, \"maxKm\": 15}` — `entity` is the kind of person to alert, `from` "
        "the place the work is at (a location field of the record), `limit` how many "
        "of the nearest, `maxKm` how far is still near — a short `title` (\"New ride\"), "
        "a `message` with what decides (fare, distance), `entityId` the record, and "
        "`ttlSeconds` for how long the offer is worth hearing (the record's own "
        "request window, e.g. 120). Do NOT name a `recipient`: the engine finds the "
        "people. Nobody on duty nearby is not a failure; the record stays open for "
        "anyone who opens the app."
    ),
    "business_rules": (
        "State the rules that constrain the application, each as a sentence a "
        "domain expert would recognise, and name the artifacts each governs. "
        "A rule's `when` is FEEL, read by the engine's parser: `=` (never "
        "`==`), `and`, `or`, `not`, field names without braces (`status`, "
        "never `record.status`), membership as `stage in [\"A\", \"B\"]` "
        "with square brackets, never parentheses; `null` is a value "
        "(`termEnd != null`). A condition the parser refuses is refused "
        "here, with the parser's reason.\n\n"
        "EVERY RULE THE PERSON ASKED FOR IS A RULE. A requirement whose `owner` "
        "is `businessRules` is a rule the person stated: write a rule for each "
        "one, citing its id in `requirements`, with `origin: \"brief\"`. A rule "
        "you add from the domain has `origin: \"generated\"`. A stated rule "
        "left out is still listed for the person, marked as not enforced — so "
        "enforce it.\n\n"
        "ENFORCE WHAT A RECORD CAN ENFORCE. A rule that can be checked on a "
        "record's fields is `kind: \"condition_action\"`, never a statement: "
        "name the `entity`, a `when` condition in FEEL over that entity's fields "
        "(`caseType = \"Refund\"`), and `then` actions, each naming a field the "
        "entity has — show_error (refuse the save with its message), "
        "set_required (refuse a save without the field), set_field / "
        "set_default (set a value), clear_field, set_visibility, set_readonly, "
        "set_options, trigger_workflow (start a workflow, by its FLOW id), "
        "send_notification (an in-app notification with its message). "
        "`scope: \"entity\"` runs it on every save AND live on the form — use "
        "it for every rule that refuses, requires, sets or starts something; "
        "`form` is only for show/hide/lock/options. A rule about a CHANGE reads "
        "the value before it as `previous.<field>` (\"a done task cannot go "
        "back to todo\": `previous.status = \"done\" and status = \"todo\"`). "
        "\"Is empty\" is `field = null`; a length limit is "
        "`string length(field) > 60`. Tabular logic (tiers, bands, a value "
        "decided by two or three fields) is `kind: \"decision_table\"`: "
        "`entity`, and `table` = {`hitPolicy`: \"F\", `inputs`: [{`name`: "
        "field}], `outputs`: [{`name`: field}], `rules`: [{`inputEntries`: "
        "[\"> 1000\", \"-\"], `outputEntries`: [\"0.2\"]}]} — an input cell is "
        "a test (`> 1000`, `\"gold\"`, `-` for any), an output cell a value; "
        "the first matching row wins. A statement is only for what no record "
        "can check (how people must behave); it constrains people, nothing "
        "enforces it.\n\n"
        "A person must have DONE SOMETHING BEFORE they may do something else — "
        "verified their identity before selling or buying, been approved "
        "before booking, paid before downloading. That is `kind: "
        "\"prerequisite\"`, never a statement: a statement is prose nothing "
        "enforces, and anyone could do it anyway. Give `gates` (the "
        "workflows it blocks, by id), `requires` (the record that satisfies "
        "it: `entity`, `account` — the field of that entity holding the "
        "person's account id — and `where`, the values it must have, such as "
        "`{\"status\": \"approved\"}`), `message` (what the person is told, "
        "saying what to do first) and `page` (the page where they do it; a "
        "new account is sent there first). Every gated workflow then starts "
        "by checking it and refuses with the message when it is not met. "
        "When the gate is about who the person IS rather than what they have "
        "done — only staff, only administrators — give `requires.roles`, the "
        "roles that may pass, and no record: the role is read off the "
        "signed-in person. A record's own `id` is an account's id only when "
        "that record is the one people sign in as."
    ),
    "integrations": (
        "Declare each outside system this application talks to, from the "
        "requirements, the domain reference and any documents the person "
        "supplied — name a documented system as its documentation names it: "
        "`name`, `kind` (email, "
        "storage, payment, auth, webhook, mcp, other), `provider` (the product, "
        "in lower case) and `secretRefs` — the NAMES of the variables its "
        "credentials live in, UPPER_SNAKE (`XERO_API_KEY`), never a value. "
        "`serves` names the runtime action the integration carries, only from "
        "the adapters listed below, with that adapter's provider and names; a "
        "system with no adapter has `serves: \"\"` and is reached from a "
        "workflow step's `auth` by one of its names. When the system CALLS THE "
        "APPLICATION — tells it a payment settled, an order shipped — declare "
        "`inbound`: the `events` it sends (short names, `payment.succeeded`), "
        "how it signs (`verify`: hmac_sha256 unless the adapter says "
        "otherwise) and `signingSecretRef`, one of `secretRefs`, the name of "
        "its signing secret. A system the requirements and the reference do "
        "not need is not declared."
    ),
    "security": (
        "Say how people sign in, under `signIn`: `password` (email and password), "
        "`magicLink` (a one-time link by email), and `sso` — one entry per identity "
        "provider an organisation signs in through, each naming the `auth` "
        "integration row (from the integrations section) that holds its secret "
        "NAMES, its `kind` (`oidc` to Entra, Google, Okta or any issuer; `saml` "
        "through the platform's bridge), the `domains` it admits, `roleFrom` (the "
        "claim carrying groups, a map of group name to role, a default), and "
        "`provisioning` — made on first sign-in, or invited first. Password off "
        "with nothing else on is refused. The requirements decide: an enterprise "
        "that signs in through its directory says so; a consumer product does not "
        "get a provider nobody asked for.\n\n"
        "When the data model marks a tenant entity, declare `tenancy`: `kind: "
        "organisation`; `memberRoles`, the roles people hold INSIDE an "
        "organisation; `platformRoles`, the roles held platform-wide that see "
        "every organisation; `organisationAdminRole`, the member role that "
        "invites, removes and re-roles members; and `signup` — whether a new "
        "person creates an organisation, joins by invite, or either. Every "
        "role is one or the other, never both. The organisation's rows are "
        "scoped to the person's active organisation by the data model itself; "
        "write ownership rules only for what is a PERSON's own within it.\n\n"
        "Say what the application keeps on the record, under `audit`: `level` "
        "none, `writes` (every create, update and delete, with who, when, before "
        "and after, kept so it cannot be changed) or `regulated` (writes plus "
        "sensitive reads, exports and sign-ins, with a reason required on the "
        "record types named in `reasonRequired`); `reviewers`, the roles that "
        "open and export the trail (a trail nobody may read is refused); and "
        "`retentionDays` when the field keeps records for a set time. The "
        "domain decides the level — what its regulators, auditors and "
        "disputes expect — not caution.\n\n"
        "Say who keeps people's accounts, under `accountKeepers`: the roles "
        "that make and remove OTHER people's accounts and set what decides what "
        "those people may do (role, account type, active, workspace, sign-in "
        "address). Being allowed to edit the account record is not this. Name "
        "only roles the requirements give that duty, never a role a person "
        "takes at signup; leave it out when nobody should.\n\n"
        "Define roles and the permissions that guard entities and endpoints. "
        "Then say who reaches which rows: an entity whose rows belong to one "
        "user or one workspace needs an ownershipRules entry naming the entity "
        "and the column that scopes it, because that object is what the data "
        "engine turns into a WHERE clause \u2014 a prose rule beside it "
        "documents the policy and enforces nothing. A rule scoped to a "
        "workspace also names `actorColumn`: the users column whose value is "
        "the actor's workspace (homePropertyId, organisationId), because the "
        "session carries that column and the engine compares against it. "
        "Where the application keeps membership as a record of its own (an "
        "OrganisationMember with the organisation and the member's email) "
        "rather than a column of the users row, an organisation's rows are "
        "scoped with `scope: \"member\"`: `column` is the row's organisation "
        "reference, `members` that membership entity, `memberColumn` its "
        "organisation field and `memberEmailColumn` (or `memberUserColumn`) "
        "the field matching the person. "
        "The column must be a field the entity has. A row that belongs to "
        "someone through another record it references — it carries the other "
        "record's id, not the owner's — is scoped with that reference as "
        "`column` and the referenced entity as `through`; that entity needs a "
        "scope rule of its own, and the row is reachable when the record it "
        "points to is. "
        "Work that is OFFERED before anyone holds it — a ride request offered to drivers, a job offered "
        "to technicians — is scoped by the column that names its holder (`driverId`) with "
        "`readsUnclaimed: true`: people read the rows that are theirs and the rows nobody holds yet, and once "
        "a row is held only its holder reads it. Never leave such an entity unscoped: every holder would then "
        "read every other holder's rows, with their customers' names and phone numbers. "
        "Offered work is only offered once it is READY: add `unclaimedWhere: {\"status\": \"ready_for_pickup\"}` "
        "(the state it is offered in) so a driver does not read an order that is only placed or being cooked, "
        "with its customer's name, number and address. "
        "A role named in `unscopedRoles` so that it can browse what is published must not thereby read "
        "drafts and internal records: give it `readsFor: {\"<role>\": {\"where\": {<state column>: <published "
        "states>}, \"referencedBy\": [{\"entity\": <a record of theirs>, \"column\": <its column holding this "
        "id>}]}}` — it reads the published rows and the ones its own records point at, and keeps the exemption "
        "for writes. "
        "A record a visitor may make before signing in — when the application "
        "lets people act without an account — also names `guestColumn`: the "
        "entity's field holding the visitor's guest token; a signed-out visitor "
        "reaches the rows carrying theirs, and keeps them after signing in. "
        "A record everyone browses but only its owner changes — a listing, a "
        "catalogue, a public profile, a storefront — keeps its scope rule and says "
        "`reads: \"everyone\"`: visitors who hold no role read every row, and the "
        "column still decides who may change or remove it. Without it a signed-out "
        "visitor reaches no row at all. "
        "ONE ENTITY, SEVERAL KINDS OF PERSON. A record that different roles reach through different columns — an "
        "order is a customer's (`customerId`), a restaurant's (`restaurantId`, the workspace the person works in) and "
        "the driver's who carries it (`driverId`) — takes ONE RULE PER ROLE, each naming the `roles` it applies to: "
        "`{entity: \"Order\", column: \"customerId\", scope: \"user\", roles: [\"Customer\"]}`, "
        "`{entity: \"Order\", column: \"restaurantId\", scope: \"workspace\", actorColumn: \"restaurantId\", "
        "roles: [\"Restaurant Manager\"]}`, `{entity: \"Order\", column: \"driverId\", scope: \"user\", "
        "readsUnclaimed: true, roles: [\"Delivery Partner\"]}`. Name the exempt role (the administrator) in each rule's "
        "`unscopedRoles`. Without `roles` the rules of one entity ALL apply to everyone, so a person would have to be the "
        "customer AND the restaurant AND the driver to reach a row. A person in none of the named roles reaches no row. "
        "A child record (an order's items, its history, its payment) is scoped THROUGH its parent: `column` the reference, "
        "`through` the parent — and it then follows each role's rule on the parent. An `actorColumn` is a field of the "
        "login entity (a manager's `restaurantId`); the session carries it. "
        "Where authorisation really "
        "is by role and every holder sees every row, write that as a prose rule "
        "so the absence of a scoping object reads as a decision.\n\n"
        "When people create their own accounts, set `signupRole` to the role "
        "they get — the role whose pages and workflows a new self-registered "
        "person uses. Without it a new person holds no role the application "
        "names, and every workflow gated by role refuses them. "
        "When the entity marked `account` is the record of only some of the "
        "people who sign in — a Candidate, while employers and staff sign in "
        "too — list those roles in `accountRoles`; every other role signs in "
        "with a login alone and is never given that record. Leave it out "
        "when everyone who signs in is one."
    ),
}

# THE NODES THAT DECIDE WHAT A PERSON SEES HEAR HOW A PERSON SEES. Which pages
# exist, what each one holds and in what order, which fact leads, how the menu
# groups them and how a person moves between them are decided here, in prose,
# long before anyone writes markup — and a screen whose contract lists twelve
# equal facts cannot be given a focal point by the page writer. The writer and
# the reviewer were the only ones told (2026-11-06).
_HOW_A_PERSON_SEES = (
    "\n\nHOW A PERSON WILL SEE AND USE WHAT YOU DECIDE. Every screen built from this "
    "is held to these, and what you decide here — which screens exist, what each holds "
    "and in what order, which fact leads, how they are grouped and how a person moves "
    "between them — is where they are first kept or lost:\n" + USABILITY + "\n" + PERCEPTION)
for _node in ("ux_architecture", "page_contracts", "page_details", "app_flows", "analytics"):
    NODE_TASKS[_node] += _HOW_A_PERSON_SEES


def design_craft(doc: Any, node: str) -> str:
    """What the design system's author reads beside its task: how a product
    earns a look of its own (`backend/skills/visual-direction`), and what
    products like this one tend to look like (`design_references`, reference
    only). Every generated application chose the same few safe defaults from
    the description alone (2026-12-03)."""
    if node != "design_system":
        return ""
    from services.blueprint import skills
    from services.blueprint.design_references import reference_block
    craft = skills.for_agent(DAG[node].agent)
    near = reference_block(dict(doc or {}))
    return ("\n\n" + craft if craft else "") + ("\n\n" + near if near else "")


#: Fields never shown to an agent, because it cannot fill them correctly and
#: offering them invites a guess.
#:
#: ``id``        — identity is assigned by the deterministic layer (§12/§116).
#: ``decisions`` — a ``DEC-`` reference list. **No agent writes the decisions
#:                 section**, so those ids never exist; every agent shown this
#:                 field has instead written its design rationale into it as
#:                 prose, which fails validation. Rationale belongs in the §29
#:                 envelope's ``assumptions``, and the prompt says so.
WITHHELD_FIELDS = frozenset({"id", "decisions"})


#: Sections only their own node writes, because they name what earlier nodes
#: create. The screens step shares its agent with the journeys step and was
#: told it could write `flows`; it wrote journeys through screens it was
#: proposing in the same reply, by address, and the journey check refused
#: every step as "not a screen" (60v142ju, 2026-10-12). Journeys are written
#: by `app_flows`, once screens have ids.
_LATER_OWNED: dict[str, set[str]] = {"flows": {"app_flows"}}


def writable_shapes(agent: str) -> dict[str, Any]:
    """The contract slice describing what this agent is allowed to produce.

    Without this an agent knows *which* sections it may write but not what an
    artifact in them looks like — and guesses. The first live run guessed
    ``engine: "postgresql"`` where the contract says the literal ``"postgres"``,
    which the Blueprint then (correctly) refused. Handing over the target shape
    turns that class of rejection into a non-event.
    """
    import json as _json

    from services.blueprint.service import CONTRACT_PATH

    contract = _json.loads(CONTRACT_PATH.read_text("utf-8"))
    props = contract.get("properties", {})
    out: dict[str, Any] = {}
    for section in sorted(capability_for(agent).writes):
        top = section.split(".")[0]
        node = props.get(top)
        if node is None:
            continue
        for part in section.split(".")[1:]:
            node = (node.get("properties") or {}).get(part, node)
        # An artifact list: describe one item, not the array wrapper.
        shape = node.get("items", node)
        # Identity is assigned, not authored (§12/§116). Showing `id` as a
        # required property while the prompt says to omit it is a direct
        # contradiction — the first live run flagged it as an issue, correctly.
        if isinstance(shape, dict) and "properties" in shape:
            shape = dict(shape)
            shape["properties"] = {
                k: v for k, v in shape["properties"].items()
                if k not in WITHHELD_FIELDS
            }
            if "required" in shape:
                shape["required"] = [
                    r for r in shape["required"] if r not in WITHHELD_FIELDS
                ]
        out[section] = _inline_refs(shape, contract)
    return out


def _inline_refs(node: Any, contract: dict, _seen: tuple[str, ...] = ()) -> Any:
    """Replace `$ref` with what it points at, so a slice keeps its constraints.

    `writable_shapes` cuts one agent's sections out of the contract and hands
    them over as a standalone schema — but the refs inside still point into the
    whole document, at paths like
    `#/properties/pages/items/properties/data/properties/primaryEntity`, and
    the slice has no `#/properties/pages`. So every ref-typed field arrived at
    the model as a pointer to nothing.

    Measured: `data_model` emitted `references: ""` on three fields of a
    thirty-entity model. The contract requires `^ENTITY-\d{3,}$`, the whole
    document was refused for it, and thirty entities were lost. The agent was
    never told the pattern — the ref that carried it did not resolve, and the
    only thing left was a description reading "Stable ENTITY identifier".
    Prose loses to schema, again: the model call is structured-output
    constrained, so an inlined pattern is not advice, it is unrepresentable.

    Twenty-eight refs across four agents' shapes were in that state.

    CYCLES ARE LEFT ALONE. `TemplateNode` contains itself, and expanding that
    is unbounded. A ref already on the current path stays a ref — one
    unresolvable pointer is a smaller loss than a schema that does not
    terminate.
    """
    if isinstance(node, list):
        return [_inline_refs(x, contract, _seen) for x in node]
    if not isinstance(node, dict):
        return node

    ref = node.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in _seen:
            return node
        target: Any = contract
        try:
            for part in ref[2:].split("/"):
                target = target[part]
        except (KeyError, TypeError):
            return node                      # a ref we cannot follow, left as-is
        resolved = _inline_refs(target, contract, _seen + (ref,))
        if isinstance(resolved, dict):
            # The local description wins: it was written for this field, and
            # the target's is generic.
            merged = {**resolved, **{k: v for k, v in node.items()
                                     if k != "$ref"}}
            return merged
        return resolved

    return {k: _inline_refs(v, contract, _seen) for k, v in node.items()}


#: Mirrors PLACEHOLDERS / RepeatSource in the Zod contract. Stated to the agent
#: so it does not have to infer the vocabulary from the JSON Schema.
PLACEHOLDER_VOCABULARY = (
    "$page.name", "$page.purpose", "$entity.name", "$entity.plural",
    "$titleField", "$subtitleField", "$summaryFields", "$formFields", "$columns",
    "$savedViews",
)
REPEAT_SOURCES = (
    "actions", "primaryActions", "widgets", "relatedCollections", "columns",
    "formFields", "states", "views",
)


CATALOG_ADDENDUM = """

## The components you may use

This is the whole vocabulary — the live component registry, not a summary of \
one. A `type` that is not on this list does not exist and the template will be \
rejected. Reuse before invention (§38): there is no `role-form` component, \
there is `Form` carrying an entity's fields, and the planner derives that.

Composition is positional `children`; there are no named slots. `(children)` \
marks a container. A `[children are exactly: …]` note is a hard contract on \
both the count and the order.

Placeholders are the holes the planner fills, and the set is closed — anything \
else fails. Available: {placeholders}. Inside a `repeat`, use `$item.label`, \
`$item.value`, `$item.id` — and over `relatedCollections`, `$item.columns` \
for that collection's own columns. A node may carry `repeat: "<name>"` \
to emit once per element; available lists: {repeats}. Strings in \
`{{{{…}}}}` are runtime data bindings and pass through untouched.

Author templates for exactly these patterns, which are the ones this app's \
pages use — and each template must fit **every** page listed under it, not \
the most typical one. A page with NO PRIMARY ENTITY cannot use `$entity.*`, \
`$titleField`, `$columns` or `$formFields` as a bare value; if any page in a \
group lacks an entity, build that template from `$page.name` and `$page.\
purpose` instead. A `repeat` is always safe — over an empty list it simply \
emits nothing, so an optional strip costs a page nothing.

{page_facts}
{catalog}
"""


WORKFLOW_CATALOG_ADDENDUM = """

## The workflow nodes you may use

This is the whole vocabulary — the workflow node catalog the editor's palette \
offers and the runtime executes, not a summary of one. A step `type` that is \
not on this list does not exist and the workflow will be refused. Each node \
states the configuration it needs; you author that configuration, and a step \
that leaves a required group empty is refused with the group named.

{catalog}
"""


CONVENTIONS_ADDENDUM = """

## The application as a whole

The app was composed once before any page was, and these are its decisions. \
Follow them; a page that re-decides them breaks the coherence the pass exists \
to give.

Vision: {vision}

Conventions:
{conventions}
"""

SHAPE_ADDENDUM = """

Artifacts you write must match these shapes exactly — the Blueprint validates \
against them and refuses anything that does not fit. Note literal values and \
enums in particular; a near-miss like "postgresql" where the contract says \
"postgres" is rejected outright. Omit `id`; it is assigned for you.

```json
{shapes}
```"""


SCHEMA_ADDENDUM = """

Your reply must be a single JSON object matching this schema exactly. Emit no \
prose, no markdown fence, no commentary — the object and nothing else:

```json
{schema}
```"""


def _conventions_addendum(doc: dict) -> str:
    """The app-level composition's decisions, for the composer that works under
    them. Doc-level only — never the subject — so it sits in the cached prefix
    and stays byte-identical across a fan-out. Empty when no composition pass
    has run, so a Blueprint from before the node exists composes as it did."""
    comp = doc.get("composition") or {}
    if not comp.get("vision") and not comp.get("conventions"):
        return ""
    conventions = "\n".join(
        f"- {c.get('topic', '')}: {c.get('rule', '')}"
        for c in comp.get("conventions") or []
    ) or "(none stated)"
    return CONVENTIONS_ADDENDUM.format(
        vision=comp.get("vision") or "(none stated)", conventions=conventions,
    )


#: The model nodes held to the domain reference, and the reference list each
#: answers. `security` answers the rules too: a rule about who may do what is
#: its to write.
REFERENCE_HOLD: dict[str, tuple[str, str]] = {
    "ux_architecture": ("screens", "module"),
    "page_contracts": ("screens", "page"),
    "data_model": ("records", "entity"),
    "workflows": ("processes", "workflow"),
    "business_rules": ("rules", "rule"),
    "security": ("rules", "rule or ownership rule"),
    "integrations": ("integrations", "integration"),
}


def integration_adapters(node: str) -> str:
    """For the integrations node: the actions the runtime has adapters for,
    their providers and the names they read — read from the adapters, so the
    prompt never says more than the code can do."""
    if node != "integrations":
        return ""
    from services.smith.connect_service import adapter_lines
    return "\n\n" + adapter_lines()


def payments_hold(doc: dict, node: str) -> str:
    """What the owner decided about money (`payments`), for the agents whose
    work it shapes — so none of them declares a gateway the owner did not
    choose, writes a checkout into an app that takes no money, or hand-builds
    a pricing page the runtime already ships."""
    from services.payments.app_payments import agent_note
    try:
        note = agent_note(doc, node)
    except Exception:  # noqa: BLE001 — a note that cannot be written is no note
        logger.warning("[executors] payments note for %s could not be written", node, exc_info=True)
        return ""
    return f"\n\n{note}" if note else ""


def reference_hold(doc: dict, node: str) -> str:
    """The paragraph that holds a model node to the domain reference: every
    item of its kind answered by name or declined with a reason. Empty when
    the application has no reference, or the node answers none of it."""
    held = REFERENCE_HOLD.get(node)
    if not held:
        return ""
    list_key, artifact = held
    items = [i for i in ((doc.get("domainReference") or {}).get(list_key) or []) if isinstance(i, dict) and i.get("name")]
    if not items:
        return ""
    kind = list_key[:-1] if list_key.endswith("s") else list_key
    names = ", ".join(f"'{i['name']}'" for i in items[:40])
    return (
        f"\n\nHELD TO THE DOMAIN REFERENCE. `domainReference.{list_key}` is what a practitioner expects of "
        f"this product: {names}. Every one of them is either ANSWERED — set `reference` on the {artifact} "
        "that answers it, to the item's exact name — or DECLINED: return a `change_request` with "
        "`section: \"domainReference\"`, `reason` saying why this product does not need it, and "
        f"`proposed: {{\"declined\": [{{\"kind\": \"{kind}\", \"name\": \"<its exact name>\", "
        "\"reason\": \"<why>\"}]}}`. An item neither answered nor declined is refused back to you. "
        "What the person asked for comes first; the reference adds what they would expect without "
        "having said it, and a decline is the right answer when it does not fit this product."
    )


#: The steps that generate what drawn views need, shown every view's contract
#: (`services.drawn.contract.digest`).
DRAWN_READERS = frozenset({"data_model", "entity_fields", "workflows", "workflow_steps", "security",
                           "page_contracts", "business_rules"})


def build_prompt(
    doc: dict, node: str, *, inline_schema: bool = False, inline_shapes: bool = True,
    subject: str = "", feedback: str = "", references: Sequence[Path] = (),
    output_dir: Any = None, brief: str = "", agent: str = "",
) -> tuple[str, str]:
    """Build (system, user) for a node — see :func:`_build_prompt`. A node
    that backs a design built as drawn is shown every drawn view's contract,
    in the part of the prompt its subjects share (it is the same for all)."""
    system, user = _build_prompt(doc, node, inline_schema=inline_schema, inline_shapes=inline_shapes,
                                 subject=subject, feedback=feedback, references=references,
                                 output_dir=output_dir, brief=brief, agent=agent)
    if node in DRAWN_READERS and doc.get("drawnViews"):
        from services.drawn.contract import DIGEST_PREAMBLE, digest

        drawn = digest(doc)
        if drawn:
            block = DIGEST_PREAMBLE + drawn
            head, sep, tail = user.partition(CACHE_BREAK)
            user = head + block + sep + tail if sep else user + block
    return system, user


def _build_prompt(
    doc: dict, node: str, *, inline_schema: bool = False, inline_shapes: bool = True,
    subject: str = "", feedback: str = "", references: Sequence[Path] = (),
    output_dir: Any = None, brief: str = "", agent: str = "",
) -> tuple[str, str]:
    """Build (system, user) for a node.

    ``brief`` is Smith's ask for THIS call — what should change in an artifact
    that already exists, and what must stay. It is not feedback: feedback says
    why the last attempt was refused, a brief says what this attempt is for.

    ``inline_schema`` is set when the transport cannot enforce the envelope, so
    the schema is stated in the prompt instead. It is a weaker guarantee — a
    statement rather than a constraint — which is why the validation below it
    is unchanged either way.

    ``references`` are the images the caller is about to attach. They are named
    in the system prompt rather than left to speak for themselves: an image is
    ambiguous about its own status, and the expensive reading — a screenshot of
    the system being replaced taken as a specification of the one being built —
    is the one a model reaches for unprompted.

    ``agent`` is who is being asked, when that is not the node's own owner:
    Smith recomposing a screen asks `a2ui_pages` for a `page_layouts`
    subject, and the build lays pages out without a model at all.
    """
    spec = DAG[node]
    agent = agent or spec.agent
    cap = capability_for(agent)
    writes = sorted(s for s in cap.writes if s not in _LATER_OWNED or node in _LATER_OWNED[s])
    system = SYSTEM.format(
        agent=agent,
        writes="\n".join(f"  - {s}" for s in writes) or "  (none)",
        reply_rules=(DATA_MODEL_REPLY_RULES if node in SCHEMA_BY_NODE
                     else ENVELOPE_RULES),
        task=NODE_TASKS.get(node, f"Produce the {node} artifacts this stage owns.")
             + reference_hold(doc, node) + integration_adapters(node) + payments_hold(doc, node)
             + design_craft(doc, node),
    )
    from services import skills as _owner_skills
    _skills = _owner_skills.block_for(agent)
    if _skills:
        system += "\n\n" + _skills
    if inline_shapes:
        shapes = {k: v for k, v in writable_shapes(agent).items() if k in writes}
        if shapes:
            system += SHAPE_ADDENDUM.format(
                shapes=prompt_json(shapes, indent=2)[:12000]
            )
    system += reference_addendum(references, node)
    if agent == "a2ui_pages":
        from services.blueprint.page_planner import (
            catalog_digest, load_catalog, page_brief,
        )

        system += CATALOG_ADDENDUM.format(
            catalog=catalog_digest(load_catalog()),
            patterns="(authoring this page in full, not from a pattern)",
            page_facts="",
            placeholders=", ".join(PLACEHOLDER_VOCABULARY),
            repeats=", ".join(REPEAT_SOURCES),
        )
        system += _conventions_addendum(doc)
        brief = page_brief(doc, subject) if subject else {}
        # THIS PAGE'S PLACE IN THE WHOLE. Subject-specific, so it belongs in
        # the user turn, not the cached prefix.
        sketch_note = (
            "`composition.sketch` is this page's place in the whole-app "
            "composition: realise those sections, in that order, from the "
            "catalog. `composition.siblings` shows what the pages next to "
            "this one look like — match their rhythm rather than inventing "
            "your own.\n\n"
            if (brief.get("composition") or {}).get("sketch") else ""
        )
        # THE DESIGN LANGUAGE GOES IN THE CACHED PREFIX, NOT THE PAGE BRIEF.
        #
        # `designSystem` is 15,923 characters — 66% of a brief — and byte-
        # identical for every page. It sat in the user message AFTER the page
        # id, so it could never be a cache prefix: measured over a 44-page
        # application, ~3,981 tokens re-sent 44 times, ~175,000 input tokens a
        # run, at full price. The system prompt is already cache-tagged and
        # already carries the component catalog, and the design language is the
        # same kind of thing — the vocabulary a page is composed in, not a fact
        # about which page it is.
        #
        # `_cacheable` keys on content, so the first page in the wave writes
        # this prefix and the other forty-three read it. Retries share it too:
        # feedback rides in the user message, which is where per-page content
        # belongs.
        design = brief.pop("designSystem", None)
        if design:
            system += (
                "\n\nTHE DESIGN LANGUAGE, decided once for this application "
                "and inherited by every page. Compose within it rather than "
                "restating or re-deciding it.\n\n```json\n"
                + prompt_json(design, indent=2, sort_keys=True)
                + "\n```"
            )
        user = (
            "Design this page in full. You are given the page's contract, the "
            "requirements it exists to satisfy, the entity behind it and the "
            "field roles already derived from that entity — use `derived` "
            "rather than reconstructing columns or form fields by eye, or use "
            "the placeholders and they will be filled in for you.\n\n"
            "An empty state carries its own call to action: put it in "
            "`EmptyState.action` as {label, navigate} or {label, workflow}, "
            "not as a Button beside it. A sibling button repeats the one in "
            "the page header and shows even when the list has rows — a "
            "generated page ended up with \"Add customer\" twice, once at the "
            "top and once under a populated table.\n\n"
            "Author the states the contract declares — empty and error — as "
            "siblings; they are gated for you, so exactly one renders. Do not "
            "author a loading or skeleton state: data resolves on the server "
            "before the page renders, so nothing is ever in flight and a "
            "spinner would sit under a table that had already loaded.\n\n"
            "A page that lists records may carry one search box: an `Input` "
            "with `type: \"search\"` (its `name` is `q`); it searches the "
            "page's list source, and needs one. A Select whose options come "
            "from a related entity may depend on a sibling Select through "
            "`optionsFrom.dependsOn`; the relationship between their entities "
            "decides, and the dependency is wired for you from it.\n\n"
            "A workflow with `field` inputs is run from a Form whose `fields` "
            "collect them, with the Button as that Form's submit; a workflow "
            "with a `record` input is run from that record's detail page, or "
            "as a row action of a Table (or a control inside a Repeat) over "
            "that entity. A field whose value the control itself decides — an "
            "Approve button is the `decision` — is passed as a constant in the "
            "action's `args` (`\"args\": {\"decision\": \"APPROVED\"}`) instead "
            "of a Form. A Button elsewhere is refused.\n\n"
            "A field that holds an uploaded file — its URL or name (e.g. "
            "`fileUrl`, `fileName`) — is collected by a `FileUpload`, never a "
            "text field: nobody types a file URL. Set its `name` to the URL "
            "field and `filenameField` to the file-name field, so the one "
            "control provides both.\n\n"
            "A control that runs a workflow names it by id from `workflows` "
            "below — `FLOW-007`, never its title, never a name you infer "
            "from the page, never a template. If no listed workflow does what "
            "the control needs, the control navigates instead or is left "
            "out; there is no workflow this application runs that is not in "
            "that list.\n\n"
            # THE SCREEN'S OWN VALUES. Every action this prompt described above
            # reaches the server. Asked for a calculator that stores nothing,
            # the composer had no word for a number that lives on the screen —
            # so it made the display a column, every key a workflow, and
            # shipped a page where no key did anything.
            #
            # Stated for every page, not only the tool-shaped ones: the hybrid
            # is the common case (a form that totals as you type and then
            # submits the total), and a page cannot be told after the fact that
            # it was allowed to compute.
            "A value that lives only on this screen — a running total, a "
            "calculator's display, a unit conversion, a filter someone is "
            "still typing — is declared in `clientState`: a `name`, a `type` "
            "of string, number or boolean, and what it starts at. Read it "
            "anywhere a binding goes, as `{{state.<name>}}`. A control "
            "changes it with `clientAction`: `{\"kind\": \"set\", "
            "\"target\": \"display\", \"value\": \"0\"}` writes a "
            "literal, and `{\"kind\": \"compute\", \"target\": "
            "\"display\", \"formula\": \"display + '7'\"}` evaluates "
            "over the current values and writes the result. Nothing declared "
            "here is stored, sent anywhere or kept after the page closes.\n\n"
            # MEASURED ON A LIVE RUN. The composer wrote the list before the
            # contract allowed one, and every attempt at the page was refused:
            # a Clear key setting the display, the error flag and the message
            # is three changes and one press, and there was no honest way to
            # say it. The instinct was right and the contract was too narrow.
            "One press may change several values: give `clientAction` a LIST "
            "of actions and they are applied together. Every one of them reads "
            "the state as it was BEFORE the press, so their order means "
            "nothing and none can use another's result. Write each value at "
            "most once in a press, and do not try to chain them.\n\n"
            "`clientState` and `dataSources` are independent. A screen with "
            "only data sources is the ordinary server-backed page. A screen "
            "with only client state is a self-contained tool, and it needs no "
            "entity, no workflow and no table — do not invent one to hold a "
            "value the brief says is not kept. A screen with both is the "
            "hybrid: the same Button may carry a `clientAction` that works out "
            "a total AND a `workflow` that submits it, and both run, the "
            "client action first.\n\n"
            "Declare every value a control writes to, bind every value you "
            "declare somewhere a person can see it, and do not declare state "
            "a page does not need — most pages need none.\n\n"
            + sketch_note +
            "Return one `pageLayouts` artifact whose `page` is "
            f"{subject!r}.\n\n```json\n"
            + prompt_json(brief, indent=2, sort_keys=True)
            + "\n```"
        )
        if feedback:
            user += (
                "\n\nYour previous attempt was rejected against the component "
                "catalog:\n\n" + feedback +
                "\n\nFix exactly those. Every prop value must be one the "
                "component's schema accepts — check the enums in the catalog "
                "above rather than choosing a plausible-sounding value."
            )
        return system, user

    if node == "workflow_steps":
        return _workflow_steps_prompt(doc, system, subject, feedback,
                                      output_dir=output_dir, brief=brief)

    if node == "app_flows":
        # The people, the screens and what each starts — what a path is made
        # of — rather than the agent's whole slice.
        from services.blueprint.app_flows import flows_brief
        user = ("What the flows are made of:\n\n```json\n" + prompt_json(flows_brief(doc), indent=1, default=str)
                + "\n```")
        if doc.get("flows"):
            user += ("\n\nThe flows as they stand — keep each one's `name` when you change it:\n```json\n"
                     + prompt_json(doc.get("flows"), indent=1, default=str)[:20000] + "\n```")
        if brief:
            user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
        if feedback:
            user += "\n\nYour previous attempt was rejected:\n\n" + feedback
        return system, user

    if node == "workflows":
        # The node catalog goes to `workflow_steps`, the one task that authors
        # steps; this one declares and needs only the trigger kinds it may
        # name. Neither pays for the other's vocabulary.
        from services.catalog import workflow_nodes

        system += (
            "\n\nA workflow's `trigger.kind` is one of: "
            + ", ".join(workflow_nodes().trigger_types) + "."
        )
        # THE PAGES THAT HAVE NOWHERE TO SUBMIT, named. This agent already
        # reads `pages` (§101) and authored thirty-five good workflows without
        # noticing that eleven create pages had nothing to call: it was asked
        # for the processes the requirements describe, and it delivered them.
        # Nothing asked whether the pages that exist can do anything.
        #
        # Slots for the same reason `page_contracts` gets them — a sentence
        # saying "cover the create pages" competes with the rest of the
        # prompt, and a list of the specific routes does not.
        from services.blueprint.workflow_slots import (
            workflow_slot_prompt, workflow_slots,
        )

        slots = workflow_slots(doc)
        user = (
            "Here is the Blueprint.\n\n```json\n"
            + prompt_json(context_for(doc, agent), indent=2, sort_keys=True)
            + "\n```"
        )
        said = workflow_slot_prompt(doc)    # the screens' actions, then the pages
        if said:
            user += "\n\n" + said
        if slots:
            user += "\n\n```json\n" + json.dumps(slots, indent=2, ensure_ascii=False) + "\n```"
        if brief:
            user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
        if feedback:
            user += "\n\nYour previous attempt was rejected:\n\n" + feedback
        return system, user

    if node == "page_details":
        return _page_details_prompt(doc, system, subject, feedback,
                                    output_dir=output_dir)

    if node == "entity_fields":
        return _entity_fields_prompt(doc, system, subject, feedback, brief=brief)

    if node == "page_contracts":
        # The answer space is the slot list, not "whatever pages you think of".
        # Three paragraphs of prose telling this agent that a filter belongs in
        # `views` — with the /jobs example written out — still produced
        # /jobs/mine, /jobs/unassigned, /jobs/overdue, /jobs/awaiting-decision,
        # /jobs/ready-for-collection and /jobs/awaiting-extra-work. The
        # instruction was arguing with the question: a free list of pages admits
        # a filtered page as a good answer. Slots remove the room instead.
        from services.blueprint.page_planner import (
            FEATURES_PART, is_page_set_part, page_set_part_prompt, page_set_parts,
            page_slot_prompt, page_slots,
        )

        if subject and is_page_set_part(subject):
            # ONE PART OF A PAGE SET TOO LARGE FOR ONE REPLY. What every part
            # shares first, so the parts read it from the cache; this part's
            # question, slots and own pages after the break.
            slots = page_set_parts(doc).get(subject, [])
            user = (
                "Here is the Blueprint the page set is derived from.\n\n```json\n"
                + prompt_json(page_part_context(doc, agent), indent=2, sort_keys=True)
                + "\n```" + CACHE_BREAK
                + page_set_part_prompt(doc, subject) + "\n\n```json\n"
                + prompt_json(slots, indent=2) + "\n```"
                + page_part_own(doc, subject, slots)
            )
            if subject != FEATURES_PART:
                user += ("\n\nEVERY page you author carries `figmaFrame`, set to the "
                         "`figmaFrame` of its main frame's slot, and its other frames in "
                         "`frames`.")
            if brief:
                user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
            if feedback:
                user += "\n\nYour previous attempt was rejected:\n\n" + feedback
            return system, user

        user = (
            page_slot_prompt(doc) + "\n\n```json\n"
            + prompt_json(page_slots(doc), indent=2) + "\n```\n\n"
            "Here is the Blueprint the features were derived from.\n\n```json\n"
            + prompt_json(context_for(doc, agent), indent=2, sort_keys=True)
            + "\n```"
        )
        # NAME THE FRAME A PAGE IS. `pages[].figmaFrame` has been in the
        # contract and in this agent's writable shape from the beginning and
        # was never once set — `designSources` sat outside what this agent
        # could read, so it was being asked for a node id it had never been
        # shown. With the frames in context the mapping is a judgement it can
        # make and a person can correct, which is what §49 asks for.
        #
        # It decides the composer downstream: a page naming a frame is built
        # from the design pixel-for-pixel, a page naming none is composed by
        # A2UI. A wrong id here is a screen built from the wrong picture, so
        # "leave it out" has to stay the easy and honest answer.
        from services.blueprint.page_planner import specification_frames

        if specification_frames(doc):
            # The slot prompt already says one page per frame and carries each
            # `nodeId`; this is the consequence spelled out, because under a
            # specification a page without one is a screen nobody drew.
            user += (
                "\n\nEVERY page you author must carry `figmaFrame`, set to the "
                "`figmaFrame` of its main frame's slot, with the other frames it is "
                "made of in `frames`. A page without one is a screen nobody drew, and "
                "this design is the specification."
            )
        elif doc.get("designSources"):
            # The frames arrive as slots now rather than as a list to be
            # matched against. Asking this agent to NOTICE that one of thirty
            # invented pages happened to be a screen somebody drew was the
            # discretionary step: nothing required it to notice, and a drawn
            # screen quietly composed from components looks exactly like a
            # page nobody drew. A slot carrying its own `nodeId` is answered
            # or it is missing, and missing is visible.
            user += (
                "\n\nA DESIGN IS CONNECTED AS A REFERENCE. Its frames are the "
                "first slots above, each carrying the `figmaFrame` it must be "
                "built from. Every page built from them carries its main "
                "frame as `figmaFrame` and the rest in `frames` \u2014 it is how "
                "the screen is built from "
                "the drawing rather than composed from components, and it is "
                "the part of this application somebody actually drew.\n\n"
                "Pages answering the entity features OMIT `figmaFrame` "
                "entirely. Those are composed, which is the good outcome and "
                "not a failure \u2014 the design does not show them. Never guess "
                "an id, and never give one frame to two pages."
            )
        if brief:
            user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
        if feedback:
            user += "\n\nYour previous attempt was rejected:\n\n" + feedback
        return system, user

    if inline_schema:
        system += SCHEMA_ADDENDUM.format(
            schema=json.dumps(PROPOSAL_SCHEMA, indent=2)
        )
    if agent == "figma_intelligence" and subject:
        # §48 — the design is evidence, and the brief is where that bound is
        # set. The agent sees the screens' vocabulary and the extraction's
        # gaps; it does not see the generated TSX, which is layout noise that
        # would crowd out the labels that actually carry meaning.
        from services.figma.brief import brief_for

        brief = brief_for(doc, subject, output_dir)
        # THE TOOL THE DESIGN LIVES IN names the evidence type. A UX Pilot
        # page fills the same brief; its citations must say so, or every
        # requirement it evidences would claim a Figma frame that does not
        # exist.
        provider = str(brief.get("provider") or "figma")
        tool_label = {"uxpilot": "UX Pilot", "figma": "Figma"}.get(provider, provider)
        unit = "design" if provider == "uxpilot" else "frame"

        user = (
            f"A user connected this {tool_label} design as the visual reference for "
            "the application being built. Propose the requirements it is "
            "evidence for.\n\n"
            f"Every requirement must cite the {unit} it came from, in "
            "`evidence`, as "
            f'`{{"type": "{provider}", "source": "<source>", "node": "<nodeId>"}}`.\n\n'
            "State only what the design shows. A screen proves that a "
            "capability is reachable; it does not tell you who may use it, "
            "what conditions govern it, what it writes, or what happens when "
            "it is refused. Where the design implies something without "
            "showing it, propose it at the confidence you actually have — the "
            "listed gaps are questions the user will be asked, not holes for "
            "you to fill.\n\n"
            "```json\n"
            + prompt_json(brief, indent=2, sort_keys=True)
            + "\n```"
        )
        if feedback:
            user += f"\n\nYour previous attempt was rejected:\n\n{feedback}"
        return system, user

    user = (
        "Here is the Blueprint as it stands. Propose the artifacts your stage "
        "owns.\n\n```json\n"
        + prompt_json(context_for(doc, agent), indent=2, sort_keys=True)
        + "\n```"
    )
    # WHAT THE USER HANDED OVER. A specification uploaded instead of typed is
    # kept beside the Blueprint (services.blueprint.documents), not inside
    # `application.description`, and put in front of the nodes that read it
    # on every run — the first definition, the clarified one, the build.
    from services.blueprint import documents as _documents
    user += _documents.addendum(output_dir, node)
    # WHAT THE COMPANY LOOKS LIKE AND SOUNDS LIKE, when the owner chose to
    # build this application in their organisation's design language. Adopted
    # beside the Blueprint by the same route a supplied document is, and
    # empty for every node that cannot act on it — the table in
    # `brand_language.READ_FOR` decides, not a condition here.
    from services.blueprint import brand_language as _brand
    user += _brand.addendum(output_dir, node, doc)
    # EVERY BRANCH ABOVE CARRIES THE REJECTION; THIS ONE DROPPED IT. The
    # specialised branches return early having appended `feedback`, so the
    # nodes with no branch of their own — data_model, business_rules, apis,
    # security, requirements — retried with a byte-identical prompt and failed
    # the same way twice. `orchestrator._run_one` already says why that is
    # useless: "a retry that is not told what went wrong is just the same
    # request again."
    #
    # It costs a node. `references` carries `pattern: ^ENTITY-\d{3,}$`, but
    # structured-output decoding constrains types, enums, `required` and
    # `additionalProperties` — NOT regex. A pattern is advice the model
    # usually follows and occasionally does not, and one `references: ""`
    # fails the whole contract. Told what was rejected, the author fixes its
    # own field; told nothing, it re-emits it.
    if agent == "solution_architecture":
        # THE DESIGN DRAWS THE NAVIGATION. Its sidebar is the same subtree on
        # every screen, and `store.connect` records what it says. This agent
        # is the one author of `navigation.tree`, and it could not see a
        # design at all — so every Figma application got the generic rail with
        # the drawn one rendered inside each page. §48: the design decides what
        # exists; this agent decides how it is reached — and reproduces it.
        #
        # PLACED AFTER THE GENERIC PROMPT IS BUILT. It first sat among the
        # per-agent hooks above, where `user` does not exist yet, and raised
        # UnboundLocalError on every ux_architecture call — the one run that
        # was meant to prove the design's rail could become the shell.
        from services.figma.chrome import describe as _describe_chrome
        from services.figma.chrome import describe_drawn as _describe_drawn

        drawn = [(src.get("id"), src.get("chrome"))
                 for src in doc.get("designSources") or [] if src.get("chrome")]

        def _rail_text(chrome: dict) -> str:
            side = chrome.get("sidebar") or {}
            if side.get("drawn"):
                # THE RAIL AS DRAWN, FOR THE ARCHITECT TO READ. Entry by entry
                # with what each carries; which is the brand, which a status
                # card, which a heading and which a destination is this
                # agent's reading, not a threshold's.
                return (_describe_drawn(side["drawn"])
                        + "\n\nRead it: the brand is the entry at the top that names "
                          "the product (a logo beside a name); a filled block of "
                          "dates or states is status, not navigation; a short "
                          "unactioned label introducing a run of entries is a group "
                          "heading; an entry drawn as icon + label is a destination, and what "
                          "is written underneath it — a caption, a badge count — belongs "
                          "to that entry and is never a heading. Say nothing about "
                          "entries you leave out; do not invent any.")
            return _describe_chrome(side)

        # THE DESIGN IS DRAWN IN GROUPS, AND EACH GROUP IS A MODULE. A file of
        # hundreds of screens is organised by whoever drew it — a Figma page
        # or section per part of the product. That is an enumeration made on
        # purpose, so it is given as the module set rather than left to be
        # rediscovered: one module per group, saying which group it is, and
        # the planner puts every frame of the group in it.
        from services.blueprint.page_planner import design_groups

        groups = design_groups(doc)
        if groups:
            counts: dict[str, int] = {}
            for src in doc.get("designSources") or []:
                for frame in src.get("frames") or []:
                    g = str(frame.get("group") or "").strip()
                    if g and frame.get("looksLikeScreen", True):
                        counts[g] = counts.get(g, 0) + 1
            user += (
                "\n\nTHE CONNECTED DESIGN IS DRAWN IN GROUPS — the designer's own "
                "Figma pages and sections. Each is a module: give every group "
                "below exactly one module, with `designGroup` set to the group's "
                "name exactly as written, and name the module for what the group "
                "is. Modules the design does not draw (settings, administration) "
                "may still be added, without a `designGroup`.\n\n"
                + "".join(f"  - {g} ({counts.get(g, 0)} screens)\n" for g in groups)
            )

        if drawn:
            user += (
                "\n\nA CONNECTED DESIGN DRAWS THE NAVIGATION. Its sidebar is "
                "identical on every screen, and this is what it draws, in the "
                "order the designer drew it:\n\n"
                + "\n\n".join(f"[{sid}]\n" + _rail_text(chrome) for sid, chrome in drawn)
                + "\n\nREPRODUCE IT. `navigation.style` is `sidebar`. "
                "`navigation.tree` has one node per group heading, in that "
                "order, with the group's destinations as its `children`, each "
                "bound to the page whose route it names — use the `pages` "
                "above. Do not add destinations the design does not draw, and "
                "do not drop the ones it does; a drawn destination with no "
                "matching page is still a node, without a `page`, so its "
                "absence is visible rather than silent."
            )

    # SMITH'S BRIEF, ON THE NODES WITH NO BRANCH OF THEIR OWN. The branches
    # above append it; this one did not, so a requirements redraft asked for
    # at the review gate re-ran the agent with nothing saying what to change.
    if brief:
        user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
    if feedback:
        user += "\n\nYour previous attempt was rejected:\n\n" + feedback
    return system, user


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

#: What `data_model` replies with instead of proposals.
#:
#: Every other agent answers in the §29 envelope, where `body` is the artifact
#: encoded as a JSON STRING — so every quote inside every field is escaped and
#: `{"name":"x"}` travels as `"{\"name\":\"x\"}"`. Measured on a real
#: 21-entity model: 47,715 characters as envelopes against 17,301 in the shape
#: below, losing nothing. The Palestinian Legislative Council reply truncated
#: at 45,183 — a 21-entity model already exceeds the ceiling as envelopes, and
#: that domain needs about thirty. It was never going to fit, at any effort.
#:
#: The envelope is how an artifact is STORED and identified. There is no reason
#: the model should spend tokens writing one, so this node states entities and
#: `expand_data_model` builds the proposals in code — the same proposals, so
#: everything downstream is untouched.
#:
#: Taken from the legacy pipeline's planner, which emitted
#: `entities: {Name: {fields: {...}}}` and never met this wall.
DATA_MODEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["entities", "confidence", "assumptions", "issues",
                 "change_requests"],
    "properties": {
        # A LIST, not a map keyed by name. Structured outputs reject
        # `additionalProperties: true`, so an open-keyed object is not
        # expressible: `output_config.format.schema: For 'object' type,
        # 'additionalProperties: true' is not supported`. Almost none of the
        # saving was in the keying anyway — it is the per-entity envelope and
        # the JSON-in-JSON escaping. Measured on the same 21-entity model:
        # 47,715 chars as envelopes, 20,223 here.
        # MIRRORS THE CONTRACT, key for key. The first version invented a
        # shape — `label` on a field, `constraints` on an entity, no `table` —
        # and `data.entities` is `additionalProperties: false` with `table`
        # required, so every proposal was rejected on apply. The node reported
        # done, the section stayed empty, and the run ended at 5/18 with
        # nothing written and no error. A reply schema that does not match the
        # contract it feeds is the same defect as a reader pointed one
        # directory from its writer.
        "entities": {
            "type": "array",
            "description": (
                "Every entity the application stores. `name` IS its identity "
                "across runs, so use the terminology verbatim — two modules "
                "naming the same entity update one record, and a near-miss "
                "spelling is what creates a duplicate."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "table", "fields"],
                "properties": {
                    "name": {"type": "string",
                             "description": "PascalCase singular — Member."},
                    "table": {"type": "string",
                              "description": "snake_case plural — members."},
                    "description": {"type": "string"},
                    "labelField": {
                        "type": "string",
                        "description": (
                            "The field a human reads to tell one record from "
                            "another. Names a field below."
                        ),
                    },
                    "appendOnly": {
                        "type": "boolean",
                        "description": (
                            "True on a record type whose rows are written once and never "
                            "changed or removed — a ledger, a log, a consent."
                        ),
                    },
                    "account": {
                        "type": "boolean",
                        "description": (
                            "True on the ONE entity that is the person behind a login "
                            "(a Member, a Customer, a Patient): each row IS a signed-in "
                            "person and is created at signup with their account. Omit "
                            "it everywhere else."
                        ),
                    },
                    "fields": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            # THE FOUR FIELD FLAGS ARE REQUIRED, `false` when they do not apply. Strict
                            # structured outputs refuse a schema with too many OPTIONAL properties
                            # ("Schema is too complex"): `appendOnly`, `mask` and `readers` took this one
                            # from 20 to 23 and every data_model call was refused (pxf7qf3f, 2026-10-12).
                            # Absent and `false` mean the same for these four, so requiring them costs
                            # nothing and brings the count to 19. Count before adding an optional one.
                            "required": ["name", "type", "required", "primaryKey", "unique", "sensitive"],
                            "properties": {
                                "name": {"type": "string"},
                                "type": {"type": "string"},
                                "description": {"type": "string"},
                                "required": {"type": "boolean"},
                                "primaryKey": {"type": "boolean"},
                                "unique": {"type": "boolean"},
                                # ORDER MATTERS: strict output writes keys in this order, so
                                # `sensitive` comes before what only a sensitive field has. With
                                # `mask` and `readers` first, the model could not go back to them
                                # once it had said `sensitive: true`, and wrote `max: 0` on text
                                # fields instead — every value refused (nhc0am2y, 2026-10-12).
                                "sensitive": {
                                    "type": "boolean",
                                    "description": (
                                        "Personal or financial. Downstream "
                                        "agents cannot see this section to "
                                        "second-guess it."
                                    ),
                                },
                                "mask": {
                                    "type": "string",
                                    "enum": ["last4", "email", "phone", "full"],
                                    "description": (
                                        "On a sensitive field: how it is shown to roles not "
                                        "among its readers."
                                    ),
                                },
                                "readers": {
                                    "type": "array", "items": {"type": "string"},
                                    "description": (
                                        "On a sensitive field, only when the roles already exist in the "
                                        "document: the role names that may see it unmasked. Leave it out "
                                        "otherwise — the roles that may read the record then may."
                                    ),
                                },
                                "enumValues": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                },
                                "min": {"type": "number", "description": "The lowest value a bounded number may take (a rating's 1)."},
                                "max": {"type": "number", "description": "The highest value a bounded number may take (a rating's 5)."},
                                # NO maxItems: the API's structured output refuses it on
                                # an array ("property 'maxItems' is not supported") and
                                # every build failed at data_model (UAT, 2026-09-27 04:38).
                                # The contract bounds it; the description asks for 2-4.
                                "examples": {
                                    "type": "array", "items": {"type": "string"},
                                    "description": ("Six to eight realistic, distinct values of a text field people read "
                                                    "(a title, a name) in this application's own world. Example k of "
                                                    "every field together is sample record k."),
                                },
                                "embedding": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["of"],
                                    "description": (
                                        "ONLY on a `type: \"vector\"` field — omit it on "
                                        "every other field: the image or text field on "
                                        "this entity it embeds. The platform fills it."
                                    ),
                                    "properties": {"of": {"type": "string"}},
                                },
                            },
                        },
                    },
                },
            },
        },
        # THE CHANNELS ITS CAPABILITY ALREADY GRANTED. `data_model` may write
        # data.entities, data.relationships, data.constraints and database;
        # this schema carried `entities` alone, so three of its four sections
        # had nowhere to go. The agent said so itself, twice, in its own
        # change_requests: "Response schema for this agent has no channel for
        # relationship artifacts; needs to be addable before foreign keys such
        # as StockMovement->Item ... can be declared with cardinality."
        #
        # It is not a small loss. Without relationships the projection has no
        # foreign keys to emit, and an agent that knows it cannot express what
        # it owns reports low confidence for it — which is how an EMR build
        # came to block at 0.10 on a model it was perfectly able to describe.
        #
        # BY NAME, NOT BY ID. `DATA_MODEL_REPLY_RULES` forbids inventing ids
        # and the contract types these as `^ENTITY-\d{3,}$`, so the reply cites
        # the entity's name and `resolve_batch_references` closes the gap at
        # commit time — the same route every other agent's cross-references
        # take.
        "relationships": {
            "type": "array",
            "default": [],
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["from", "to", "kind"],
                "properties": {
                    "from": {"type": "string",
                             "description": "The NAME of the owning entity, as spelled in `entities`."},
                    "to": {"type": "string",
                           "description": "The NAME of the referenced entity."},
                    "kind": {"type": "string",
                             "enum": ["one_to_one", "one_to_many", "many_to_many"]},
                    "fromField": {"type": "string"},
                    "toField": {"type": "string"},
                    "onDelete": {"type": "string",
                                 "enum": ["cascade", "restrict", "set_null"]},
                },
            },
        },
        "constraints": {
            "type": "array",
            "default": [],
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["entity", "kind", "expression"],
                "properties": {
                    "entity": {"type": "string",
                               "description": "The NAME of the entity this constrains."},
                    "kind": {"type": "string",
                             "enum": ["check", "unique", "index", "foreign_key"]},
                    "expression": {"type": "string"},
                    "description": {"type": "string"},
                },
            },
        },
        "confidence": {"type": "number"},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "issues": {"type": "array", "items": {"type": "string"}},
        "change_requests": {
            "type": "array",
            "description": (
                "§30 — what you return instead of reaching outside your own "
                "section. TO ASK FOR AN ARTIFACT TO BE RETIRED, set `retire` "
                "to its id: that is acted on, and every stage after you sees "
                "it gone. `entity_fields` runs against ONE entity and is the "
                "stage that discovers a table should not exist — say so here "
                "rather than authoring its columns."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["section", "reason"],
                "properties": {"section": {"type": "string"},
                               "reason": {"type": "string"},
                               "retire": {"type": "string"}},
            },
        },
    },
}

#: The reply shape each node is held to. Absent means the §29 envelope.
SCHEMA_BY_NODE: dict[str, dict[str, Any]] = {
    "data_model": DATA_MODEL_SCHEMA,
    "entity_fields": DATA_MODEL_SCHEMA,  # one entry, for one entity
}


def declared_workflow(doc: dict, workflow_id: str) -> dict | None:
    """The declared row `workflow_steps` is authoring for, or None."""
    for row in doc.get("workflows") or []:
        if isinstance(row, dict) and row.get("id") == workflow_id:
            return row
    return None


#: What the declaration decided and the author may not move. Only `steps` is
#: the author's. `inputs` stay declared because the pages are composed against
#: them concurrently: an input the author adds is one no button supplies, and
#: a step that needs a value nothing declares is refused at apply and re-asked,
#: which is the right place for that conversation.
_DECLARED_FIELDS: tuple[str, ...] = (
    "id", "name", "purpose", "trigger", "launchedFrom", "inputs", "requirements",
    "status",
)


#: What a subject naming no requirements is told in its own part: the whole
#: section, which now rides in the cached half beside the rest of the slice.
ALL_REQUIREMENTS_ABOVE = "every requirement in the `requirements` section above; this one names none of its own"


def _workflow_steps_prompt(doc: dict, system: str, subject: str,
                           feedback: str, *, output_dir: Any = None,
                           brief: str = "") -> tuple[str, str]:
    """One workflow, the node catalog, and the slice of the Blueprint its
    steps can name. The full `workflows` section is NOT sent: thirty-four
    sibling declarations are noise to an author writing the thirty-fifth."""
    from services.catalog import workflow_nodes

    system += WORKFLOW_CATALOG_ADDENDUM.format(catalog=workflow_nodes().digest())
    from services.blueprint.mcp_catalog import load as _mcp_servers, prompt_block
    system += prompt_block(_mcp_servers(output_dir))
    from services import skills as _owner_skills
    _skills = _owner_skills.block_for("workflow", output_dir)
    if _skills:
        system += "\n\n" + _skills
    from services.blueprint import api_reference as _api_reference
    system += _api_reference.prompt_block(_api_reference.load(output_dir))
    from services.catalog.connector_steps import prompt_block as _connector_steps
    system += _connector_steps()

    row = declared_workflow(doc, subject) or {"id": subject}
    context = context_for(doc, "workflow")
    # Written by this node as it runs, so never part of the shared prefix.
    context.pop("workflows", None)
    # The requirements this workflow answers, when it says which; the whole
    # section otherwise, which is what the declaration was written from.
    requirements = context.pop("requirements", None) or []
    wanted = set(row.get("requirements") or [])
    if wanted:
        requirements = [r for r in requirements
                        if isinstance(r, dict) and r.get("id") in wanted]
    else:
        # The whole section, shared with every workflow that names none —
        # cached with the rest, not re-sent in each call's own part.
        context["requirements"], requirements = requirements, ALL_REQUIREMENTS_ABOVE
    natural_key = _declared_key(output_dir, subject) or str(row.get("name") or subject)
    user = (
        "The Blueprint slice a workflow's steps may name.\n\n```json\n"
        + prompt_json(context, indent=2, sort_keys=True)
        + "\n```" + CACHE_BREAK
        + f"Author the steps of workflow {subject} ({row.get('name', '')!s}). "
        f"Its proposal's `natural_key` is exactly: {natural_key}\n\n"
        "Here is the workflow as declared, and the requirements it answers."
        "\n\n```json\n"
        + prompt_json({"workflows": [row], "requirements": requirements},
                     indent=2, sort_keys=True)
        + "\n```"
    )
    if brief:
        user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
    if feedback:
        user += "\n\nYour previous attempt was rejected:\n\n" + feedback
    return system, user


def _declared_key(output_dir: Any, workflow_id: str) -> str | None:
    """The natural key the allocator bound this workflow's id to; None when
    there is no directory to read the registry from."""
    if not output_dir:
        return None
    from services.blueprint.ids import IdAllocator

    try:
        return IdAllocator.load(output_dir=output_dir).key_for(workflow_id)
    except Exception:  # noqa: BLE001 — a missing registry is not a prompt error
        return None


def declared_entity(doc: dict, entity_id: str) -> dict | None:
    for row in (doc.get("data") or {}).get("entities") or []:
        if isinstance(row, dict) and row.get("id") == entity_id:
            return row
    return None


def pin_entity_set(result: AgentResult) -> None:
    """Keep the entity declaration to what it declares: names, tables,
    descriptions and relationships. Fields are the author's, and a
    declaration that wrote them would read as an authored entity to resume;
    constraints belong to the entity they constrain and go with the fields.
    Anything outside this agent's boundary is left for the contract to
    refuse."""
    result.proposals = [p for p in result.proposals
                        if p.section != "data.constraints"]
    for proposal in result.proposals:
        if proposal.section == "data.entities":
            body = dict(proposal.body or {})
            body["fields"] = []
            body.pop("labelField", None)  # names a field nobody has written
            proposal.body = body


def _entity_fields_prompt(doc: dict, system: str, subject: str,
                          feedback: str, *, brief: str = "") -> tuple[str, str]:
    """One entity in full, every entity by name, and the relationships that
    touch it — the foreign keys this entity must carry a column for."""
    row = declared_entity(doc, subject) or {"id": subject}
    data = doc.get("data") or {}
    others = [
        {"id": e.get("id"), "name": e.get("name"), "table": e.get("table"),
         "description": e.get("description", "")}
        for e in data.get("entities") or []
        if isinstance(e, dict) and e.get("status") != "DEPRECATED"
    ]
    touching = [
        r for r in data.get("relationships") or []
        if isinstance(r, dict) and subject in (r.get("from"), r.get("to"))
    ]
    context = context_for(doc, "data_model")
    requirements = context.pop("requirements", None) or []
    wanted = set(row.get("requirements") or [])
    if wanted:
        requirements = [r for r in requirements
                        if isinstance(r, dict) and r.get("id") in wanted]
    else:
        # NAMING NONE, IT ANSWERS THEM ALL — and so does every sibling that
        # names none: the same section, so it is cached with the rest. In each
        # call's own part it was ~8k uncached tokens a call, on every one of
        # Mozato's 128 entity calls (none of its 54 entities named any).
        context["requirements"], requirements = requirements, ALL_REQUIREMENTS_ABOVE
    # Shared by every entity first; this entity's own part after the break.
    context["data"] = {"entities": others}
    own = {"data": {"relationships": touching, "constraints": []},
           "requirements": requirements}
    user = (
        "Every entity by name, and the Blueprint slice a field may name.\n\n```json\n"
        + prompt_json(context, indent=2, sort_keys=True)
        + "\n```" + CACHE_BREAK
        + f"Author the fields of entity {subject} ({row.get('name', '')!s}, "
        f"table {row.get('table', '')!s}). Return one entry in `entities`, "
        f"named exactly {row.get('name', '')!s}.\n\n"
        "Here is the entity as declared.\n\n```json\n"
        + prompt_json(row, indent=2, sort_keys=True)
        + "\n```\n\nThe relationships that touch this entity, and the "
        "requirements it answers.\n\n```json\n"
        + prompt_json(own, indent=2, sort_keys=True)
        + "\n```"
    )
    if brief:
        user += "\n\nSmith's brief for this call — what to change and what to keep:\n\n" + brief
    if feedback:
        user += "\n\nYour previous attempt was rejected:\n\n" + feedback
    return system, user


def pin_entity_identity(svc: Any, entity_id: str, result: AgentResult) -> None:
    """Make the field author's reply update the declared entity, and only it.

    The entity proposal is matched by name, case-insensitively, to the
    declared row; any other entity in the reply is one the author added to a
    set it was told was decided, and is dropped. The match takes the
    declaration's key, id, name and table, so a respelled name cannot
    allocate a second entity. Relationships and constraints pass through:
    the batch resolver sees the document's entities by name.
    """
    from services.blueprint.ids import IdAllocator

    row = declared_entity(svc.doc, entity_id)
    if row is None:
        return
    try:
        key = IdAllocator.load(output_dir=svc.output_dir).key_for(entity_id)
    except Exception:  # noqa: BLE001 — fall back to the name, which bound it
        key = None
    key = key or str(row.get("name") or entity_id)

    def loose(name: Any) -> str:
        # "Part usage", "part_usage" and "PartUsage" are one entity to an
        # author asked for exactly one; `_norm` keeps them apart on purpose
        # for allocation, which is why the match is made here and the
        # declared spelling is what gets written.
        return re.sub(r"[^a-z0-9]", "", str(name or "").casefold())

    wanted = loose(row.get("name"))
    entity_proposals = [p for p in result.proposals if p.section == "data.entities"]

    kept: list[Any] = []
    for proposal in result.proposals:
        if proposal.section != "data.entities":
            kept.append(proposal)
            continue
        body = dict(proposal.body or {})
        named = loose(body.get("name") or proposal.natural_key)
        # A reply with one entity is a reply about this entity, whatever it
        # called it; with several, the one that names it is.
        if not (len(entity_proposals) == 1 or named == wanted
                or str(body.get("id") or "") == entity_id):
            logger.warning("[entity_fields] %s: dropped an entity outside the call: %s",
                           entity_id, body.get("name") or proposal.natural_key)
            continue
        proposal.natural_key = key
        body["id"] = entity_id
        body["name"] = row.get("name")
        if row.get("table"):
            body["table"] = row["table"]
        # Whether this is the person behind a login is the entity set's
        # decision; the field author may not move it (an omitted or false
        # `account` here would clear it on upsert).
        body.pop("account", None)
        if row.get("account"):
            body["account"] = True
        # `embedding` MEANS SOMETHING ONLY ON A VECTOR FIELD. The reply schema
        # offers it on every field, and the author filled it on ordinary ones
        # — `kycStatus: {embedding: {of: "none"}}`, `{of: ""}` on two more
        # (0l133sp2). The empty ones failed the contract with a message about
        # a field that should not have had the key, the retry lost confidence
        # and was blocked, and the whole build stopped at the data model.
        body["fields"] = [
            ({k: v for k, v in f.items() if k != "embedding"}
             if isinstance(f, dict) and "embedding" in f and str(f.get("type") or "").lower() != "vector" else f)
            for f in body.get("fields") or []
        ]
        proposal.body = body
        kept.append(proposal)
    result.proposals = kept


#: What the page-set declaration decides. Everything else on a page is the
#: contract, written per feature by `page_details`; a declaration that wrote
#: `states` would read as an authored contract to the resume rule.
_DECLARED_PAGE_FIELDS: frozenset[str] = frozenset({
    "name", "route", "purpose", "pattern", "module", "data", "access", "entry",
    "presentation", "figmaFrame", "frames", "requirements", "confidence", "status",
    "addsHere", "sections", "menuEntry",
    # WHO MAY OPEN IT. The brief asks for `users` on every restricted page and
    # `check_page_access` refuses a restricted page without them — and this
    # list dropped them, so every page arrived nameless however the writer
    # answered: Refund And Chargeback (0qtb9jiy, forge-v3 2026-10-20) was
    # refused twice for fifteen pages and the build stopped with no screens.
    "users",
    # HOW A ROLE'S HOME PAGE IS DRAWN ON A PHONE (`phone: {experience: "map_first", covers: [...]}`). The page-set call is
    # asked for it (see its task) and `map_first` reads it, but this list dropped it, so a declared map-first screen
    # never reached the document (found by the suite on the merged branch, 2026-11-18).
    "phone",
})

#: What the declaration decided and the contract author may not move.
_PINNED_PAGE_FIELDS: tuple[str, ...] = ("id", "route", "figmaFrame", "frames", "module", "addsHere",
                                        "sections", "menuEntry")


def pin_page_set(result: AgentResult, doc: dict | None = None) -> None:
    """Keep the declaration to what it declares.

    The page-set call is asked for routes and patterns and told to write
    nothing else, and it is a model: given the whole page shape it will
    sometimes fill it. A declaration carrying `states` would satisfy the
    resume rule for a contract nobody wrote, and a widget declared here would
    sit on a page whose contract is still to come. Dropped here, so the
    document only ever holds what this call is for.

    Only widgets are dropped. A proposal for a section this agent may not
    write at all is left for `apply_agent_result` to refuse: a boundary
    violation is a fact about the model that must surface, not be tidied.
    """
    result.proposals = [p for p in result.proposals if p.section != "widgets"]
    # A DRAWN FRAME'S MODULE IS THE DESIGNER'S GROUP. The slot says which
    # module that is (`page_planner.frame_slots`); like `figmaFrame` itself it
    # is the design's decision, not this call's.
    frame_modules: dict[str, str] = {}
    if doc:
        from services.blueprint.page_planner import page_slots
        try:
            frame_modules = {str(slot["figmaFrame"]): str(slot["module"]) for slot in page_slots(doc)
                             if slot.get("figmaFrame") and slot.get("module")}
        except Exception:  # noqa: BLE001 — the pin is a convenience, never the answer
            frame_modules = {}
    for proposal in result.proposals:
        if proposal.section != "pages":
            continue
        proposal.body = {k: v for k, v in (proposal.body or {}).items()
                         if k in _DECLARED_PAGE_FIELDS}
        frame = str(proposal.body.get("figmaFrame") or "")
        if frame in frame_modules:
            proposal.body["module"] = frame_modules[frame]
        # A PAGE'S MAIN FRAME IS NOT ALSO ONE OF ITS PARTS: listed in both, it
        # is one drawing said twice.
        if isinstance(proposal.body.get("frames"), list):
            proposal.body["frames"] = [f for f in proposal.body["frames"]
                                       if isinstance(f, dict) and str(f.get("frame") or "") != frame]
        # A SCREEN'S RECORD IS ITS MAIN SECTION'S, as the declaration is told.
        # Left unsaid, the screen had no record at all: its contract's facts
        # could not resolve (`related` needs one) and seven of ToroCommerce's
        # eleven screens went without contracts, roles or guards (forge-v3,
        # 2026-10-07).
        body = proposal.body
        data = body.get("data") if isinstance(body.get("data"), dict) else {}
        if not data.get("primaryEntity"):
            main = next((sec for sec in body.get("sections") or [] if isinstance(sec, dict) and sec.get("entity")
                         and str(sec.get("placement") or "main") in ("main", "tab")), None)
            if main is not None:
                body["data"] = {**data, "primaryEntity": main["entity"]}


def _page_details_prompt(doc: dict, system: str, subject: str,
                         feedback: str, *, output_dir: Any = None) -> tuple[str, str]:
    """One feature's declared pages, the whole page set by id, and the slice
    of the Blueprint a contract can name."""
    from services.blueprint.ids import page_key
    from services.blueprint.orchestrator import feature_pages

    mine = feature_pages(doc, subject)
    index = [
        {"id": p.get("id"), "route": p.get("route"), "name": p.get("name"),
         "pattern": p.get("pattern"),
         "entity": (p.get("data") or {}).get("primaryEntity")}
        for p in doc.get("pages") or []
        if isinstance(p, dict) and p.get("status") != "DEPRECATED"
    ]
    context = without_frames_or_samples(context_for(doc, "page_design"))
    context["pages"] = index
    keys = {
        str(p.get("id")): _declared_key(output_dir, str(p.get("id")))
        or page_key(str(p.get("route") or ""))
        for p in mine
    }
    from services.blueprint.orchestrator import PART

    feature, _, part = subject.partition(PART)
    what = f"feature {feature}" + (
        f" (part {part}: its other pages are written beside this one)" if part else "")
    user = (
        "The whole page set, by id — `navigatesTo` names any of these — and "
        "the Blueprint slice a contract may name.\n\n```json\n"
        + prompt_json(context, indent=2, sort_keys=True)
        + "\n```" + CACHE_BREAK
        + f"Write the contracts for {what}: the {len(mine)} page(s) "
        "below, each under the `natural_key` listed for it.\n\n```json\n"
        + prompt_json({"pages": mine, "naturalKeys": keys}, indent=2, sort_keys=True)
        + "\n```"
    )
    if feedback:
        user += "\n\nYour previous attempt was rejected:\n\n" + feedback
    return system, user


def pin_page_identity(svc: Any, subject: str, result: AgentResult) -> None:
    """Make the contract author's reply update the declared pages, and only
    those.

    A page proposal is matched to a declared page by id, then by route. One
    that matches nothing is a page the author added to a set it was told was
    decided, and is dropped — the declaration is where the page set is argued.
    A match takes the declaration's key and pinned fields, so a route
    respelled or a frame forgotten cannot allocate a second page.
    """
    from services.blueprint.ids import IdAllocator, page_key
    from services.blueprint.orchestrator import feature_pages

    declared = feature_pages(svc.doc, subject)
    by_id = {str(p.get("id")): p for p in declared}
    by_route = {page_key(str(p.get("route") or "")): p for p in declared}
    # A PAGE THAT MOVED SUBJECTS IS STILL A DECLARED PAGE. Subjects are read
    # off the document each time (`_feature_groups`: an entity's pages, or a
    # page with no entity on its own), so a contract that ADDS its primary
    # entity — which the content check asks for by name — moves the page
    # into the entity's subject, and the next reply for the old subject
    # finds nothing declared under it: /doctor was dropped and, the reply
    # replacing what stood, retired (i3i950po, 2026-09-25). What this guard
    # is for is a page the author invented; a page declared anywhere in the
    # document is not that, whichever subject writes it now.
    live = [p for p in (svc.doc.get("pages") or []) if isinstance(p, dict) and p.get("status") != "DEPRECATED"]
    any_id = {str(p.get("id")): p for p in live}
    any_route = {page_key(str(p.get("route") or "")): p for p in live}
    try:
        alloc = IdAllocator.load(output_dir=svc.output_dir)
    except Exception:  # noqa: BLE001 — fall back to the route, which bound it
        alloc = None

    kept: list[Any] = []
    for proposal in result.proposals:
        if proposal.section != "pages":
            kept.append(proposal)
            continue
        body = dict(proposal.body or {})
        row = by_id.get(str(body.get("id") or "")) \
            or by_route.get(page_key(str(body.get("route") or ""))) \
            or by_route.get(page_key(str(proposal.natural_key or "").removeprefix("PAGE:"))) \
            or any_id.get(str(body.get("id") or "")) \
            or any_route.get(page_key(str(body.get("route") or "")))
        if row is None:
            logger.warning("[page_details] %s: dropped a page outside the feature: %s",
                           subject, body.get("route") or proposal.natural_key)
            continue
        key = (alloc.key_for(str(row.get("id"))) if alloc else None) \
            or page_key(str(row.get("route") or ""))
        proposal.natural_key = key
        for field_name in _PINNED_PAGE_FIELDS:
            if field_name in row:
                body[field_name] = row[field_name]
            else:
                body.pop(field_name, None)
        declared_entity = (row.get("data") or {}).get("primaryEntity")
        data = dict(body.get("data") or {})
        if declared_entity:
            data["primaryEntity"] = declared_entity
        if data:
            body["data"] = data
        proposal.body = body
        kept.append(proposal)
    result.proposals = kept


def pin_workflow_identity(svc: Any, workflow_id: str, result: AgentResult) -> None:
    """Make the author's reply update the declared row, whatever it replied.

    Identity is the natural key (§12). The declaration bound this workflow's
    id to one key; an author that returns the name spelled differently — or
    a `natural_key` of its own choosing — would be allocated a second id and
    the application would carry a declared workflow with no steps beside an
    authored one nobody's page launches. So the key and the declared fields
    are put back from the declaration here, before apply, and the reply
    keeps only what it was asked for: the steps.
    """
    row = declared_workflow(svc.doc, workflow_id)
    if row is None:
        return
    from services.blueprint.ids import IdAllocator

    try:
        key = IdAllocator.load(output_dir=svc.output_dir).key_for(workflow_id)
    except Exception:  # noqa: BLE001 — fall back to the name, which bound it
        key = None
    key = key or str(row.get("name") or workflow_id)

    for proposal in result.proposals:
        if proposal.section != "workflows":
            continue
        proposal.natural_key = key
        body = dict(proposal.body or {})
        authored_inputs = body.get("inputs")
        for field_name in _DECLARED_FIELDS:
            if field_name in row:
                body[field_name] = row[field_name]
            else:
                body.pop(field_name, None)
        body["inputs"] = _declared_plus_added(row.get("inputs"), authored_inputs)
        if not body["inputs"] and "inputs" not in row:
            body.pop("inputs")
        proposal.body = body


def _declared_plus_added(declared: Any, authored: Any) -> list:
    """The declared inputs, untouched, plus any NEW input the step author adds.

    A REFUSAL THE AUTHOR COULD NOT ANSWER. The reference check tells a step
    author whose step reads `{{endTime}}` to "declare 'endTime' as an input".
    It did — and this function's caller put every declared field back from
    the declaration, `inputs` among them, so the declaration was discarded,
    the same refusal came back, and after two the author was not asked again.
    On UAT (2026-09-18) that left a dental app's Book Appointment and Add
    Service workflows with no steps at all.

    Declared inputs still cannot be changed or removed — pages were designed
    against them. An input the declaration never had is added, and the page
    checks then require a form to collect it, like any other.
    """
    base = [i for i in (declared or []) if isinstance(i, dict)]
    have = {str(i.get("name")) for i in base}
    extra = [i for i in (authored or []) if isinstance(i, dict)
             and i.get("name") and str(i.get("name")) not in have]
    return base + extra


def expand_data_model(data: dict) -> list["ArtifactProposal"]:
    """The compact `entities` object as the proposals the pipeline expects.

    Rebuilds exactly what the model used to write by hand, so `svc.upsert`,
    the allocator, `natural_key` identity and re-run idempotency all see what
    they see today. A field given as a bare string is its type.
    """
    out: list[ArtifactProposal] = []
    for spec in (data.get("entities") or []):
        if not isinstance(spec, dict):
            continue
        name = str(spec.get("name") or "").strip()
        if not name:
            continue
        body = {k: v for k, v in spec.items() if v not in (None, [], "")}
        body["name"] = name
        body["fields"] = [f for f in (spec.get("fields") or [])
                          if isinstance(f, dict) and f.get("name")]
        out.append(ArtifactProposal(
            section="data.entities", natural_key=name, body=body,
        ))

    # A CHANNEL NOBODY DRAINS IS STILL NO CHANNEL. Accepting `relationships`
    # and `constraints` in the reply schema without expanding them here would
    # let the agent state the foreign keys and then drop them silently — the
    # exact shape of failure this pair of changes exists to end.
    #
    # `from`/`to`/`entity` carry entity NAMES; `resolve_batch_references`
    # turns them into the ENTITY ids the contract requires, at commit, in the
    # same pass that allocates the entities themselves. That ordering is why
    # the agent can reference an entity it is proposing in the same reply.
    for rel in (data.get("relationships") or []):
        if not isinstance(rel, dict):
            continue
        src, dst = str(rel.get("from") or "").strip(), str(rel.get("to") or "").strip()
        if not (src and dst):
            continue
        body = {k: v for k, v in rel.items() if v not in (None, "", [])}
        out.append(ArtifactProposal(
            section="data.relationships",
            natural_key=f"{src}->{dst}:{rel.get('kind') or ''}",
            body=body,
        ))

    for con in (data.get("constraints") or []):
        if not isinstance(con, dict):
            continue
        entity = str(con.get("entity") or "").strip()
        expression = str(con.get("expression") or "").strip()
        if not (entity and expression):
            continue
        body = {k: v for k, v in con.items() if v not in (None, "", [])}
        out.append(ArtifactProposal(
            section="data.constraints",
            natural_key=f"{entity}:{con.get('kind') or ''}:{expression}",
            body=body,
        ))
    return out


class Truncated(ValueError):
    """The reply ran into ``max_tokens`` mid-answer.

    It parsed as "not JSON: Unterminated string" and was retried as a
    malformed reply — the same question, the same budget, and often the same
    cut (HippieKit page_details ENTITY-003, 2026-09-21). A reply that ran out
    of room is not a reply that was wrong: the retry needs the room and the
    lighter reasoning the first call lacked, and to be told it was cut off,
    not that it was rejected. Under structured outputs a reply cannot be
    continued from where it stopped, so this is the closest thing to it."""

    def __init__(self, message: str, output_tokens: int = 0) -> None:
        super().__init__(message)
        self.output_tokens = output_tokens


class MalformedEnvelope(ValueError):
    """The model's reply did not parse as the §29 envelope."""


def _meant_to_store_nothing(node: str, data: dict) -> bool:
    """Whether an empty data model is this reply's ANSWER rather than its
    failure to give one.

    TWO AUTHORITIES THAT DISAGREED. `data_model` is told, in its own task
    text, that some applications store nothing — a calculator, a converter —
    and that the right answer is then `entities: []` with the reason in
    `assumptions`. It did exactly that on a measured run and this check
    refused the reply as malformed, twice, so the node retried until it
    invented a table. The instruction and the validator were describing
    different contracts.

    The distinction the check actually needs is not "did it name entities" but
    "did it MEAN to name none". A stall produces no `entities` key and no
    reasoning; the instructed answer produces both, because the instruction
    asks for both. Read, not inferred.

    Only for `data_model`. `entity_fields` is handed one entity and asked for
    its columns, and "this entity has no fields" is not an answer it can mean
    — an entity that should not exist is a `change_request`, which is the path
    the corrections machinery already acts on.
    """
    if node != "data_model":
        return False
    declared = data.get("entities")
    if not isinstance(declared, list) or declared:
        return False
    said = [str(a).strip() for a in (data.get("assumptions") or [])]
    return any(said)


def parse_envelope(raw: str, *, task_id: str, agent: str,
                   node: str = "") -> AgentResult:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MalformedEnvelope(f"reply was not JSON: {exc}") from exc

    proposals: list[ArtifactProposal] = []
    if node in SCHEMA_BY_NODE:
        proposals = expand_data_model(data)
        if node == "entity_fields":
            # One entity's columns is the whole job; an entity with none is
            # not an answer (see `_meant_to_store_nothing`). Committed, it
            # read as done and every page naming a field was refused after.
            empty = [p.natural_key for p in proposals
                     if p.section == "data.entities" and not p.body.get("fields")]
            if empty:
                raise MalformedEnvelope(
                    f"entity_fields: {', '.join(empty)} came back with no fields — "
                    "every field needs at least a name and a type")
        if not proposals and not _meant_to_store_nothing(node, data):
            # A reply that parsed but named nothing is not a data model. Said
            # here rather than committed as an empty section, which is how a
            # missing `data.entities` looked like a stall for three runs.
            raise MalformedEnvelope("data_model: reply declared no entities")
    for i, p in enumerate(data.get("proposals") or []):
        body_raw = p.get("body")
        try:
            # strict=False: a raw newline inside a string value is what a model
            # writes in a long description, and it failed a whole restyle
            # ("Invalid control character") twice over (UAT replay).
            body = json.loads(body_raw, strict=False) if isinstance(body_raw, str) else body_raw
        except json.JSONDecodeError as exc:
            raise MalformedEnvelope(f"proposal {i} body was not JSON: {exc}") from exc
        if not isinstance(body, dict):
            raise MalformedEnvelope(f"proposal {i} body was not an object")
        # Identity is the deterministic layer's to assign (§12/§116).
        body.pop("id", None)
        proposals.append(ArtifactProposal(
            section=p.get("section", ""),
            natural_key=p.get("natural_key", ""),
            body=body,
        ))

    return AgentResult(
        task_id=task_id,
        agent=agent,
        proposals=proposals,
        confidence=float(data.get("confidence", 0.0)),
        assumptions=list(data.get("assumptions") or []),
        issues=list(data.get("issues") or []),
        change_requests=[
            ChangeRequest(section=c.get("section", ""), reason=c.get("reason", ""))
            for c in (data.get("change_requests") or [])
        ],
    )


# ---------------------------------------------------------------------------
# The executor
# ---------------------------------------------------------------------------

@dataclass
class RunUsage:
    """Per-node spend for one run.

    Costs come from :mod:`services.build_usage`, which holds real prices for
    Anthropic models only. Anything else is reported under ``unpriced`` with
    its tokens intact and its dollar figure withheld — a fabricated total is
    worse than an honest gap, especially when the point of mixing providers is
    to compare what they cost.

    WHOSE SPEND IT IS, AND WHAT IT WAS FOR. ``project`` and ``phase`` are
    settled once, where the run is started and both are known, because the
    calls themselves are not all in a position to say. The observer is the
    case that proved it: it judges a document it was handed and has no
    ``BlueprintService``, so it recorded ``project=""`` and every critic call
    landed in the ledger under the literal string ``blueprint``. Summing a
    project's rows then silently omitted the watching — 19-28% of three
    measured builds — and the omission looked like a smaller bill rather than
    a missing one. The alternative, matching those rows back by the times they
    were written, is a guess: runs overlap, and a guess about money is worse
    than no answer.
    """

    entries: list[dict[str, Any]] = field(default_factory=list)
    #: The application every call on this run is spending on — its
    #: ``application.id``. Used whenever a call site cannot say for itself.
    project: str = ""
    #: What this run IS to the person who owns the application: ``build``
    #: while it is being made (defining it, building it, building it again),
    #: ``change`` for anything asked for afterwards. Recorded per row so the
    #: two can be told apart without reading timestamps.
    phase: str = "build"
    #: Who the run spends for, taken where the run starts: the fan-out's
    #: worker threads do not carry the request's context.
    user: str = ""
    org: str = ""

    @classmethod
    def for_app(cls, svc: Any, *, phase: str = "build") -> "RunUsage":
        """A ledger that already knows whose run it is and what it is for.

        The one place the application's id and the run's purpose are both in
        hand is where the run is started, so that is where they are settled —
        rather than at each of the dozen call sites that record a call, only
        some of which are in a position to know either.
        """
        from services.build_usage import actor
        doc = getattr(svc, "doc", None) or {}
        who = actor()
        return cls(project=str((doc.get("application") or {}).get("id") or ""),
                   phase=phase, user=who.get("user", ""), org=who.get("org", ""))

    def record(self, *, node: str, agent: str, usage: Usage,
               elapsed_s: float, project: str = "") -> None:
        from services.build_usage import estimate_cost_usd, is_priced

        priced = is_priced(usage.model)
        self.entries.append({
            "node": node,
            "agent": agent,
            "model": usage.model,
            "priced": priced,
            "input_tokens": usage.input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_read_tokens": usage.cache_read_tokens,
            "cache_write_tokens": usage.cache_write_tokens,
            "cost_usd": (
                estimate_cost_usd(usage.model, usage.as_ledger_dict())
                if priced else None
            ),
            "elapsed_s": round(elapsed_s, 2),
        })
        # Also append to the platform-wide ledger so a Blueprint run shows up
        # alongside everything else rather than in its own silo.
        try:
            from services.build_usage import claim, record_usage

            claim(usage)

            record_usage(
                project=project or self.project or "blueprint",
                agent=f"{node}:{agent}",
                model=usage.model,
                usage=usage.as_ledger_dict(),
                duration_ms=int(elapsed_s * 1000),
                kind="blueprint",
                phase=self.phase,
                user=self.user,
                org=self.org,
            )
        except Exception:  # ledger is best-effort; never fail a run over it
            pass

    @property
    def total_cost_usd(self) -> float:
        """Priced spend only. Read alongside :attr:`unpriced`."""
        return round(sum(e["cost_usd"] or 0.0 for e in self.entries), 4)

    @property
    def total_tokens(self) -> int:
        return sum(e["input_tokens"] + e["output_tokens"] for e in self.entries)

    @property
    def unpriced(self) -> list[str]:
        return sorted({e["model"] for e in self.entries if not e["priced"]})

    def summary(self) -> dict[str, Any]:
        return {
            "nodes": len(self.entries),
            "tokens": self.total_tokens,
            "cost_usd": self.total_cost_usd,
            "unpriced_models": self.unpriced,
            "elapsed_s": round(sum(e["elapsed_s"] for e in self.entries), 1),
            # PER-STAGE, NOT JUST THE TOTAL. The run already records what every
            # node spent (see `render`); exposing it in the reachable payload is
            # what lets a caller answer "what did the schema stage cost?" without
            # the terminal table (QA D-06 — per-stage tokens/cost were captured
            # but never surfaced through the API).
            "perNode": [
                {
                    "node": e["node"],
                    "model": e["model"],
                    "inputTokens": e["input_tokens"],
                    "outputTokens": e["output_tokens"],
                    "tokens": e["input_tokens"] + e["output_tokens"],
                    "cost_usd": e["cost_usd"],
                    "elapsed_s": round(e["elapsed_s"], 1),
                }
                for e in self.entries
            ],
        }

    def render(self) -> str:
        head = f"{'node':<20}{'model':<24}{'in':>9}{'out':>8}{'cost':>10}{'secs':>8}"
        lines = [head, "-" * len(head)]
        for e in self.entries:
            cost = "—" if e["cost_usd"] is None else f"${e['cost_usd']:.4f}"
            lines.append(
                f"{e['node']:<20}{e['model'][:23]:<24}"
                f"{e['input_tokens']:>9,}{e['output_tokens']:>8,}{cost:>10}"
                f"{e['elapsed_s']:>8.1f}"
            )
        lines.append("-" * len(head))
        lines.append(
            f"{'TOTAL':<20}{'':<24}{'':>9}{self.total_tokens:>8,}"
            f"{'$' + format(self.total_cost_usd, '.4f'):>10}"
        )
        if self.unpriced:
            lines.append(f"  cost excludes unpriced models: {', '.join(self.unpriced)}")
        return "\n".join(lines)


#: §27 — agents are not interchangeable, and neither is how hard they should
#: think. Effort buys thinking tokens, thinking bills as output at $25/M, and
#: output is 56% of a run's cost. Spending `high` on a node that fills in a
#: constrained shape buys nothing the schema was not already going to enforce.
#:
#: Left at `high` deliberately: every node whose output the rest of the run is
#: derived *from*. A worse data model or a worse page contract is not a cheaper
#: run, it is a worse application plus a cheaper run — and the cost of
#: re-deriving it dwarfs what the effort saved.
#:
#: `page_layouts` is the largest single line item — 34 of roughly 47 calls —
#: and is left high on purpose. Lowering it is the biggest saving available and
#: also the one most likely to show up as worse UI, so it wants an A/B against
#: the scoreboard rather than an assumption.
EFFORT_BY_NODE: dict[str, str] = {
    # What a practitioner expects of such a product: the one place the build
    # reasons about the field itself. Everything downstream is held to it.
    "domain_reference": "high",
    # Structure over work already decided; the shape is tightly constrained.
    "ux_architecture": "medium",
    "design_system": "medium",
    # Tables, columns and indexes over a data model that is already decided —
    # the entity IS the table, and `data_model` did the thinking. Measured at
    # 224s a call at `high`, against 65s for ux_architecture and 102s for
    # design_system, both of which were tuned when they were written.
    #
    # `security`, `workflows` and `business_rules` are NOT tuned with it, and
    # deliberately: test_effort_is_tiered_per_node_and_the_load_bearing_nodes_
    # stay_high protects them because everything downstream derives from what
    # they decide. That objection was right about `data_model` too — the fix
    # there was the reply's shape, not its reasoning.
    # The same argument as `database`, one level up: `data_model` names the
    # entity and what it is for, and this authors the columns of ONE of them
    # against that. Measured at 284s for a first call on a five-field entity —
    # longer than `database` was before it was tuned — while the two repair
    # calls that followed took ~60s each, because a repair carries the
    # finding and has something concrete to do. It fans out per entity, so
    # the ceiling is paid once per record rather than once per build.
    "entity_fields": "medium",
    # ONE SUBJECT AGAINST A CONTRACT THAT IS ALREADY DECIDED. A feature's page
    # contracts and a workflow's steps fill in a declaration `page_contracts`
    # and `workflows` made at `high`; the shape is the schema's. They were the
    # two biggest output lines of Mozato's build (2026-10-06: 760k output
    # tokens over 91 calls, $7.6 of thinking and answer). A reply the contract
    # REFUSES is retried at `high` (`after_refusal`), so the saving never
    # costs a subject its correctness.
    "page_details": "medium",
    "workflow_steps": "medium",
    # ONE DRAWN SCREEN AGAINST ITS OWN MARKUP: which numbered element is which
    # prop. At `high` most of a screen's 3-29k output tokens were thinking
    # (DITANS D6 Promotions, 2026-10-29). A refused round is asked again at
    # `high` (`drawn.params.parameterise`, `retry`).
    "drawn_views": "medium",
    # Matching drawings by what they show is reading, not deliberating.
    "drawn_pairs": "medium",
    # THE LARGEST SINGLE ANSWER IN THE BUILD: a dozen component files in one
    # reply, re-sent whole every compile round. At `high` it spent the cap on
    # deliberation and was cut off mid-answer — Stay's kit came back as 12,885
    # characters against `output_tokens=64000`, the ceiling exactly, and the
    # node lost an attempt to a `JSONDecodeError` before the parts it did get
    # failed to compile and were dropped (2026-11-04; its application shipped
    # with no kit at all). Adaptive thinking and the answer share one ceiling,
    # so the room has to be taken from the thinking. The compiler is what
    # holds this node to its work, and it runs three rounds.
    "component_kit": "medium",
    # Tests are enumerated from what the Blueprint already claims, not invented.
    # A short list of named third parties.
    "integrations": "low",
}


#: Nodes that have been MEASURED at the ceiling, and what to give them.
#:
#: `max_tokens` caps thinking and answer together, so a node can truncate
#: without its answer being large — `data_model` emits ~10,400 tokens of JSON
#: after ~18,600 of reasoning. Truncation is the expensive failure: the reply
#: stops mid-JSON, fails to parse, burns a repair attempt, and on a fanning
#: node costs a page. Unused headroom is free; a truncated reply is not.
#:
#: From data/build-usage.jsonl, output tokens per call over one night:
#:
#:     data_model       32,000 reached 16 times   (mostly pre-compact-reply)
#:     page_contracts   32,000 reached  1 time
#:     database         32,000 reached  1 time
#:     security         32,000 reached  1 time
#:     workflows        32,000 reached  1 time
#:
#: Everything else peaked at 65% or below and is left alone: a ceiling nobody
#: approaches is not insurance, it is just a bigger number to be wrong about.
#:
#: 64000 is the value `__post_init__` already uses for xhigh/max effort, so
#: this is the established headroom rather than a new one. These nodes are
#: above STREAM_ABOVE either way, so they were already streaming.
#: Effort by AGENT, for the ones that are not a node: the reviewer that
#: looks at each page as it is written (`page_look`) gives a verdict on two
#: screenshots against a contract — not a design from nothing. Measured on
#: one list page: `high` 42s and 3,184 output tokens, `medium` 30s and 1,929,
#: the same score and the same five issues.
EFFORT_BY_AGENT: dict[str, str] = {
    "page_reviewer": "medium",
    # The observer judges an output against a list; `anthropic_observer` says
    # `medium`, but handed the build's router it took the router's default
    # (`high`) — Mozato's 255 checks wrote 850k output tokens (2026-10-06).
    "observer": "medium",
}

MAX_TOKENS_BY_NODE: dict[str, int] = {
    # Screens, records, processes, rules, conventions and benchmarks of a
    # whole field in one reply; the headroom is free when unused.
    "domain_reference": 64000,
    # One drawn screen's bindings, by number. A dense screen (hundreds of
    # elements) was cut off at 32,000 twice in one DITANS run (2026-10-30);
    # the answer is small, the thinking over a big screen is not.
    "drawn_views": 64000,
    # Every phone drawing against every desktop one, in one reply: cut off at
    # 32,000 twice on DITANS's 194 phones and 381 desktops (2026-10-30).
    "drawn_pairs": 64000,
    # Names the entities and their relationships without a field; the 64k
    # the single call needed went on fields, which `entity_fields` writes one
    # entity at a time inside the default.
    #
    # 64k AGAIN FOR A LARGE APPLICATION. Mozato (54 entities, 2026-10-06) was
    # cut off at 32,000 after 290s, and the retry paid for it all again.
    # Unused headroom is free; a cut-off answer is not.
    "data_model": 64000,
    # Declares the page set without the contracts; the 64k the single call
    # needed went on contracts, which `page_details` writes per feature.
    #
    # BACK TO 64k, BECAUSE THE SLOT LIST GROWS WITH THE APPLICATION. The table
    # above already recorded this node reaching 32,000 once. On UAT a 23-entity
    # laboratory app offered 24 slots in a 19,570-character question, and the
    # model reasoned through the whole 32,000 without writing a single page —
    # twice, failing the node and skipping every node after it. Unused headroom
    # is free; this failure cost the entire build.
    "page_contracts": 64000,
    "security": 64000,
    # Declares thirty-odd workflows without their steps; the 64k the single
    # call needed went on step graphs, which `workflow_steps` now writes one
    # workflow at a time inside the default.
    # Mozato's 31 declarations were cut off at 32,000 after 239s (2026-10-06).
    "workflows": 64000,
    # THE REST MEASURED AT THE CEILING ON MOZATO (2026-10-06): a 78k-character
    # request's requirements (267s), its business rules (31,622), its
    # analytics (295s), and three workflows' step graphs (one on TCommerce),
    # each thrown away whole and asked again.
    "requirements": 64000,
    "business_rules": 64000,
    "analytics": 64000,
    "workflow_steps": 64000,
    # Judges every requirement against every frame and writes a row per
    # requirement, so the answer grows with the application while the thinking
    # grows with both. On kkb5mzo3 (157 requirements, 18 frames, 2026-11-02)
    # the reply was cut off mid-string at 17,701 characters — about 5k tokens
    # of answer, because on the adaptive path the cap covers the thinking too
    # and high effort over 157x18 had spent most of it. The build saw only
    # "JSONDecodeError" and told the person the design could not be checked.
    "figma_coverage": 64000,
    # One page's thinking plus two whole files — a record workspace's view
    # runs to several hundred lines — and a compile round re-sends the code.
    # 48k ran out on a fifteen-fact record page (0l133sp2); headroom is free.
    "page_code": 64000,
    # The same page for the phone: one screen's thinking and its whole file.
    "native_code": 64000,
    # Eight to twelve whole component files in ONE reply, and a compile round
    # re-sends all of them — more in a call than any single page writes.
    "component_kit": 64000,
}


#: The budget a retry gets after a reply that was all reasoning and no answer.
NO_ANSWER_RETRY_TOKENS = 64000


def after_no_answer(client: Any, feedback: str) -> Any:
    """The client for a retry of a call that thought until its budget ran
    out and wrote nothing: less effort and more room. Asking again at the same
    effort and budget got the same nothing (UAT twice; 0l133sp2's /rentals/[id],
    a record page with fifteen facts and ten workflows, spent 48,000 tokens
    reasoning). A reply CUT OFF mid-answer (`Truncated`) is the same shape
    one step later: the budget went on reasoning and the answer did not fit
    in what was left. Any other retry, or a client that has no effort to
    lower, is returned as it is."""
    import dataclasses

    if not str(feedback or "").startswith(("NoAnswer", "Truncated")) \
            or not dataclasses.is_dataclass(client) or not hasattr(client, "effort"):
        return client
    # ALL THE WAY DOWN, NOT ONE NOTCH. A notch was measured and is not
    # enough: a Calculator page spent its whole budget reasoning at `high`,
    # and the retry — at `medium` — spent the whole budget again. A reply
    # that never starts is not improved by thinking slightly less; the cure
    # is to write first. `low` still reasons, it just does not deliberate
    # its way past the point of writing anything down.
    lower = "low"
    return dataclasses.replace(client, effort=lower,
                               max_tokens=max(int(getattr(client, "max_tokens", 0) or 0), NO_ANSWER_RETRY_TOKENS))


#: Nodes whose first pass runs below `high` to save thinking, and whose retry
#: after a refusal goes back to `high`.
RETRY_AT_HIGH: frozenset[str] = frozenset({"page_details", "workflow_steps"})


def after_refusal(client: Any, spec: Any) -> Any:
    """The client for a retry after the CONTRACT refused a subject's answer:
    the node's effort, unless the node runs its first pass below `high` to
    save thinking — then `high`. The cheap first pass is a bet that the
    shape is easy; a refusal says it was not. A repair, a reply that never
    started or was cut off (`after_no_answer`), and a first pass are left
    as they are."""
    import dataclasses

    feedback = str(getattr(spec, "feedback", "") or "")
    if (not feedback or getattr(spec, "repair", False)
            or feedback.startswith(("NoAnswer", "Truncated"))
            or getattr(spec, "node", "") not in RETRY_AT_HIGH
            or not dataclasses.is_dataclass(client) or not hasattr(client, "effort")
            or str(client.effort) not in ("low", "medium")):
        return client
    return at_high(client)


def at_high(client: Any) -> Any:
    """``client`` at `high` effort when it runs below it, else as it is."""
    import dataclasses

    if not dataclasses.is_dataclass(client) or str(getattr(client, "effort", "")) not in ("low", "medium"):
        return client
    return dataclasses.replace(client, effort="high")


def escalated(client: Any, spec: Any) -> Any:
    """The client for the LAST TRY at a reply a check refused the same way
    twice (`TaskSpec.escalate`): the strongest model, at high effort. Asking
    the same model the same way a third time gets the same answer; the build
    used to stop there (Refund And Chargeback and three before it,
    2026-10-20). Any other call is left as it is."""
    import dataclasses

    if not getattr(spec, "escalate", False) or not dataclasses.is_dataclass(client) \
            or not hasattr(client, "model") or not hasattr(client, "effort"):
        return client
    return dataclasses.replace(client, model=ESCALATION_MODEL,
                               effort="high" if str(client.effort) not in ("xhigh", "max") else client.effort)


#: One notch down, never below `low`.
_LOWER_EFFORT = {"max": "xhigh", "xhigh": "high", "high": "medium", "medium": "low", "low": "low"}


def for_repair(client: Any, spec: Any) -> Any:
    """The client for an observer repair: the node's own, one effort notch
    lower.

    A REPAIR IS NOT A FIRST DRAFT. It carries the findings — this entity has
    no unique key on the pair, this workflow never stores the embedding — and
    edits an answer that was already accepted. Measured on HippieKit
    (2026-09-21): one workflow repair took 280s at the node's `high`, and the
    whole `workflow_steps` node waited on it; `entity_fields` repairs at
    `medium` took ~60s. What the thinking buys on a first pass — deciding the
    shape — the repair is handed. A retry after a refusal is not a repair and
    keeps the node's effort: its answer was never accepted."""
    import dataclasses

    if not getattr(spec, "repair", False) or not dataclasses.is_dataclass(client) \
            or not hasattr(client, "effort"):
        return client
    return dataclasses.replace(client, effort=_LOWER_EFFORT.get(str(client.effort), client.effort))


#: Which nodes' cached prefix outlives the five-minute default.
#:
#: `page_layouts` is the node Smith re-runs a page or two at a time as the
#: conversation goes, and its prefix — component catalog, design language,
#: montage, ~19k tokens — is byte-identical for every page of an application.
#: Groups of calls arrive 6 to 55 minutes apart (the measurement is on
#: `_cache_control`), which is exactly the gap a 5-minute entry expires in
#: and a 1-hour entry does not. Every other node runs once per wave and its
#: retries land within a couple of minutes, so the default is right there and
#: the doubled write would buy nothing.
CACHE_TTL_BY_NODE: dict[str, str] = {
    "page_layouts": "1h",
}


def tiered_router(
    default_effort: str = "high", model: str = DEFAULT_MODEL,
    *, reasoning: Any = None,
) -> "ModelRouter":
    """A router that varies effort, headroom and cache TTL per node — nothing else.

    Same model everywhere: this isolates the effort question, so a regression
    can be attributed to thinking budget rather than to a model swap.
    """
    tuned = set(EFFORT_BY_NODE) | set(MAX_TOKENS_BY_NODE) | set(CACHE_TTL_BY_NODE)
    return ModelRouter(
        default=AnthropicModel(model=model, effort=default_effort,
                               reasoning=reasoning),
        by_node={
            node: AnthropicModel(
                model=model,
                effort=EFFORT_BY_NODE.get(node, default_effort),
                max_tokens=MAX_TOKENS_BY_NODE.get(node, DEFAULT_MAX_TOKENS),
                cache_ttl=CACHE_TTL_BY_NODE.get(node, "5m"),
                reasoning=reasoning,
            )
            for node in tuned
        },
        by_agent={
            agent: AnthropicModel(model=model, effort=effort, reasoning=reasoning)
            for agent, effort in EFFORT_BY_AGENT.items()
        },
    )


def _as_template(node: Any) -> Any:
    """An A2UI tree as a TemplateNode — which carries no ids.

    TemplateNode is type, props, children, repeat, visibleIf, and strict. A
    template has no identity of its own: `plan_page` calls `assign_node_ids`
    after instantiating it, so ids arriving here would be overwritten anyway.
    Fifteen of them arrived and the whole artifact was rejected.

    A2UI's ids are composition-time references — how it points at a child —
    and `translate` has already resolved them into a nested tree by the time
    this runs. They have done their work. Dropped here rather than in
    `translate`, which also feeds the path that writes schema files directly,
    where a node id becomes a React key.
    """
    if isinstance(node, list):
        return [_as_template(n) for n in node]
    if not isinstance(node, dict):
        return node
    # Only a node's own id, and a node is what has a `type`. Recursing blindly
    # also stripped `props.id`, where `id` is an ordinary prop value — a Table
    # keyed by a column called id would have lost it.
    if "type" not in node:
        return node
    return {k: (_as_template(v) if k == "children" else v)
            for k, v in node.items() if k != "id"}


def make_executor(
    svc: BlueprintService,
    model: ModelClient | ModelRouter,
    *,
    repair_attempts: int = 1,
    usage: RunUsage | None = None,
    reasoning: Any = None,
) -> Callable[[TaskSpec], AgentResult]:
    """Build the callable :func:`services.blueprint.orchestrator.run` expects.

    ``repair_attempts`` retries a malformed envelope with the parser's own error
    appended to the prompt. This is pre-commit repair: nothing has been written
    to the Blueprint, so a rejected proposal simply never becomes an artifact.

    ``reasoning`` is where the work reports itself while it happens. It reaches
    A2UI here as well as the model clients on the router: for a page A2UI owns,
    no model call of ours is made at all, so the router's sink would leave the
    longest stretch of a compose turn silent.
    """

    def _record_composer_usage(spec: TaskSpec, out: dict, elapsed: float) -> None:
        """The composer calls the model itself; its cost reached no ledger,
        so page composition — the dominant cost of a build — was missing from
        every per-application figure. The MCP now reports it and it is
        recorded here as the page's own entry, `a2ui_pages:compose`."""
        got = out.get("usage") if isinstance(out, dict) else None
        if usage is None or not got or not isinstance(got, dict):
            return
        try:
            usage.record(
                node=spec.node, agent=f"{spec.agent}:compose",
                usage=Usage(model=str(got.get("model") or ""),
                            input_tokens=int(got.get("input_tokens") or 0),
                            output_tokens=int(got.get("output_tokens") or 0),
                            cache_read_tokens=int(got.get("cache_read_tokens") or 0),
                            cache_write_tokens=int(got.get("cache_write_tokens") or 0)),
                elapsed_s=elapsed,
                project=str((svc.doc.get("application") or {}).get("id", "")),
            )
        except Exception:  # noqa: BLE001 — the ledger never fails a build
            logger.debug("[a2ui] usage record failed", exc_info=True)

    def _compose_via_a2ui(spec: TaskSpec) -> AgentResult | None:
        """§34 — A2UI composes the page; the agent is what runs if it declines.

        Returns None rather than raising when A2UI does not own this page, so
        the caller falls through to the authoring agent. An unreachable server
        must cost the composition, never the page: this node fans out 34 times
        on a real app, and a run that finished 28 of 32 pages is the reason
        per-subject tolerance exists.
        """
        from services.a2ui_authority import (
            compose_page_via_a2ui, is_standalone, registry_from_blueprint,
        )
        from services.a2ui_ui_composition import shared_context

        with svc.lock:
            page = next((p for p in svc.doc.get("pages") or []
                         if p.get("id") == spec.subject), None)
        if not page or not page.get("route"):
            return None

        # THE PAGE THAT WAS DRAWN IS THE THING THAT WAS DRAWN. A page carrying
        # `figmaFrame` is built from that frame's design context; a page
        # carrying none falls straight through to A2UI below. Both produce a
        # tree of the same catalog components into the same `pageLayouts`
        # section, so nothing downstream needs to know which happened — the
        # projection, the floors and the funnel all read one shape.
        #
        # Deliberately mixed: a design of eight screens against a data model
        # implying thirty pages should ship thirty pages, eight of them
        # pixel-accurate. Falling through is the normal case, not a failure.
        from services.blueprint import figma_layout
        from services.llm_client import tell

        # THE APP ROOT, NOT THE PROJECT ROOT. Assets are written to
        # `<root>/public/figma/` and the generated app serves `public/` from
        # `<project>/app`, so passing the project directory put every SVG one
        # level above the tree that references them.
        drawn = None
        try:
            drawn = figma_layout.compose(
                svc, page, app_root=Path(svc.output_dir) / "app")
        except Exception as exc:  # noqa: BLE001 — a design must never cost the page
            # THIS BRANCH SAT OUTSIDE THE TRY BELOW AND A NameError FROM IT
            # KILLED THE SUBJECT OUTRIGHT: the page was not composed by Figma,
            # was never offered to A2UI, and vanished from `pageLayouts`
            # entirely. Falling through is the whole contract of this seam.
            logger.warning("[figma] %s: %s", spec.subject, exc)
        if drawn is not None:
            _provider = str(drawn.get("provider") or "figma")
            _tool_label = {"uxpilot": "UX Pilot design", "figma": "Figma frame"}.get(
                _provider, f"{_provider} design")
            tell(reasoning, f"Building {page.get('route')} from its {_tool_label}.",
                 "step", spec.node)
            return AgentResult(
                task_id=spec.task_id,
                agent=spec.agent,
                proposals=[ArtifactProposal(
                    section="pageLayouts",
                    natural_key=spec.subject,
                    body={"page": spec.subject,
                          "root": _as_template(drawn["root"]),
                          "composedBy": _provider,
                          "dataSources": drawn["dataSources"],
                          # THE FRAME'S SIZE TRAVELS WITH THE TREE. `compose`
                          # returns it and `FigmaCanvas` scales by it, but
                          # nothing between them carried it: a projected app
                          # had no `_figmaCanvas`, so a 3902px frame rendered
                          # cropped instead of scaled. Absent for a frame with
                          # no recorded size, which composes flowed anyway.
                          **({"canvas": drawn["canvas"]} if drawn.get("canvas") else {}),
                          "rationale": (
                              f"built from {_tool_label} "
                              f"{page.get('figmaFrame')} (§48)"),
                          "requirements": list(page.get("requirements") or [])},
                )],
                confidence=0.95,
            )
        # THE DESIGNER THE USER CHOSE. `application.uiDesigner` (or the
        # page's own `designedBy`) says whether UX Pilot generates this page
        # from its brief. A drawn frame still wins above: a screen a person
        # designed is the thing that was designed, whoever else was asked.
        # See docs/plans/2026-09-13-ux-pilot-page-generation.md.
        from services.uxpilot import generate as uxpilot_pages

        fallback_note = ""
        if uxpilot_pages.designer_for(svc.doc, page) == "uxpilot":
            tell(reasoning, f"Asking UX Pilot to design {page.get('route')}.",
                 "step", spec.node)
            outcome = uxpilot_pages.compose(
                svc, page, app_root=Path(svc.output_dir) / "app",
                feedback=spec.feedback or "")
            if outcome.root is not None:
                tell(reasoning,
                     f"Built {page.get('route')} from UX Pilot design "
                     f"{outcome.design_id or '(unnamed)'}"
                     + (" (reused; brief unchanged)." if outcome.reused else "."),
                     "step", spec.node)
                rationale = (f"generated by UX Pilot (design {outcome.design_id}) "
                             f"from the page brief (§34)")
                if outcome.warnings:
                    rationale += "; unbound: " + "; ".join(outcome.warnings)
                return AgentResult(
                    task_id=spec.task_id,
                    agent=spec.agent,
                    proposals=[ArtifactProposal(
                        section="pageLayouts",
                        natural_key=spec.subject,
                        body={"page": spec.subject,
                              "root": _as_template(outcome.root),
                              "composedBy": "uxpilot",
                              "dataSources": list(outcome.data_sources),
                              "rationale": rationale,
                              "requirements": list(page.get("requirements") or [])},
                    )],
                    confidence=0.95,
                    issues=list(outcome.warnings),
                )
            # THE USER CLICKED UX PILOT AND DID NOT GET IT. Neither a hole
            # nor a silent swap: the page is composed by A2UI below and the
            # layout says so, so the mismatch with `designedBy` is visible.
            fallback_note = (f"UX Pilot could not design this page ({outcome.reason}); "
                             f"composed by the Forge UI Designer instead")
            tell(reasoning, f"{fallback_note} for {page.get('route')}.", "step", spec.node)

        # A TOOL GOES STRAIGHT TO THE COMPOSER THAT CAN EXPRESS ONE.
        #
        # A self-contained screen is made of `clientState` and `clientAction`,
        # and the A2UI protocol has no word for either — it describes surfaces
        # over a data model, which is exactly what a tool does not have. So
        # A2UI cannot compose one, and the tool floor will refuse whatever it
        # returns: a guaranteed decline at roughly 135 seconds, three times on
        # the calculator build, before the page reached the author that could
        # do it.
        #
        # Returning None here is the ordinary "A2UI did not take this page"
        # answer the caller already handles — the LLM page author picks it up,
        # and its prompt was taught the vocabulary.
        if is_standalone(page.get("pattern") or "", page):
            tell(reasoning,
                 f"{page.get('route')} is a self-contained tool — composing it "
                 f"directly, since its values live on the screen.",
                 "step", spec.node)
            spec.feedback = (
                f"{spec.feedback}\n\n" if spec.feedback else ""
            ) + (
                "This screen is a self-contained tool: it is about no entity "
                "and shows no stored records. Declare the values it keeps on "
                "screen in `clientState` and change them with `clientAction`; "
                "do not give it a data source, a workflow or a table."
            )
            return None

        # Read under the lock, compose outside it: the context is a slice of
        # the document, the composition is minutes of network.
        with svc.lock:
            context = shared_context(svc.doc)
            registry = registry_from_blueprint(svc.doc)
        t0 = time.monotonic()
        try:
            out = compose_page_via_a2ui(
                svc.output_dir, page["route"], page.get("pattern") or "",
                shared_context=context,
                page_id=spec.subject,
                registry=registry,
                presentation=page.get("presentation") or "page",
                progress=reasoning,
                # The retry's whole point. `spec.feedback` carries the
                # validator's message from the attempt that was refused, and
                # this path re-composed with A2UI before the authoring agent
                # could read it — so on a page A2UI owns, the correction
                # reached nobody.
                feedback=spec.feedback or "",
                contract=page,
                # WHAT THIS CALL IS FOR. Smith sets a brief when a
                # conversation asks for one page; without it the composer saw
                # only the page contract and the domain, so "not that — a
                # simple arithmetic calculator" re-composed the identical
                # screen from the identical prompt.
                brief=getattr(spec, "brief", "") or "",
            )
        except Exception as exc:  # noqa: BLE001 — composition, never the build
            logger.warning("[a2ui] %s: %s", spec.subject, exc)
            return None
        _record_composer_usage(spec, out, time.monotonic() - t0)
        if not out.get("applied") or not out.get("root"):
            reason = str(out.get("reason") or "").strip()
            logger.info("[a2ui] %s declined (%s) — authoring agent runs",
                        spec.subject, reason)
            # THE NEXT AUTHOR SHOULD KNOW WHY THE LAST ONE WAS REFUSED. This
            # reason was logged and dropped, so the LLM page author picked the
            # page up with no idea what the floor had just rejected and was
            # free to walk into the same wall. `feedback` exists for exactly
            # this — its own comment says a retry told nothing reproduces the
            # identical mistake — and nothing was filling it here.
            if reason:
                spec.feedback = (
                    f"{spec.feedback}\n\n" if spec.feedback else ""
                ) + (
                    f"A2UI composed this page and it was refused: {reason}. "
                    f"Compose it yourself, and do not reproduce that fault."
                )
            if fallback_note:
                # The authoring agent writes its own rationale; the only way
                # the fallback stays visible on its layout is through what it
                # is told.
                spec.feedback = (
                    f"{spec.feedback}\n\n" if spec.feedback else ""
                ) + f"{fallback_note}. Say so in the rationale."
            return None
        return AgentResult(
            task_id=spec.task_id,
            agent=spec.agent,
            proposals=[ArtifactProposal(
                section="pageLayouts",
                natural_key=spec.subject,
                body={"page": spec.subject, "root": _as_template(out["root"]),
                      # WHO DESIGNED THIS SCREEN. A2UI and the LLM page author
                      # emit the same shape, so a page composed well and a page
                      # nobody could compose properly were indistinguishable in
                      # the Blueprint — answerable only from run logs, which
                      # age out. Recorded where it is known rather than
                      # inferred later from what a tree looks like.
                      "composedBy": "a2ui",
                      # CARRIED, NOT RE-DERIVED. The binder rewrote every
                      # pointer into a {{name}} and emitted the source behind
                      # it in the same pass; it is the only place the tree and
                      # its fetches are known together. Dropping them here made
                      # the projection rebuild the set by matching binding
                      # names against entity names, which silently discarded
                      # six of seven on a real page — four aggregate counts and
                      # two extra lists — and shipped the tree that read them.
                      "dataSources": list(out.get("schema", {})
                                          .get("dataSources") or []),
                      "rationale": "composed by A2UI (§34)"
                                   + (f"; {fallback_note}" if fallback_note else ""),
                      "requirements": list(page.get("requirements") or [])},
            )],
            confidence=0.95,
        )

    def _patch_page(spec: TaskSpec) -> AgentResult | None:
        """A repair of a page that already has an accepted tree is an edit
        of that tree (see ``page_patch``); ``None`` means compose in full."""
        from services.blueprint.page_patch import patch_page_layout
        from services.llm_client import tell
        client = (model.for_task(spec.node, spec.agent)
                  if isinstance(model, ModelRouter) else model)
        try:
            return patch_page_layout(
                svc, spec, client, usage=usage,
                tell=lambda msg: tell(reasoning, msg, "step", spec.node))
        except Exception as exc:  # noqa: BLE001 — a patch that breaks is a compose
            logger.warning("[patch] %s: %s", spec.subject, exc)
            return None

    def _edit_repair(spec: TaskSpec) -> AgentResult | None:
        """An observer repair as edits to the accepted answer (see
        ``artifact_patch``); ``None`` means rewrite in full, as before."""
        from services.blueprint.artifact_patch import patch_node_output
        from services.blueprint.orchestrator import DAG

        client = escalated(for_repair(model.for_task(spec.node, spec.agent)
                                      if isinstance(model, ModelRouter) else model, spec), spec)
        try:
            with svc.lock:
                system, context = build_prompt(
                    svc.doc, spec.node,
                    inline_schema=not getattr(client, "enforces_schema", True),
                    subject=spec.subject, feedback="", references=[],
                    output_dir=svc.output_dir, brief="", agent=spec.agent,
                )
                project = str(svc.doc.get("application", {}).get("id", ""))
            result = patch_node_output(
                spec, client, system=system, produces=DAG[spec.node].sections,
                task_id=spec.task_id, context=context, usage=usage,
                project=project, refused=not getattr(spec, "repair", False))
        except Exception as exc:  # noqa: BLE001 — an edit that breaks is a rewrite
            if api_outage(exc):
                raise           # not the edit's fault, and not worth a rewrite call
            logger.warning("[edit-repair] %s: %s", spec.node, exc)
            return None
        if result is None:
            return None
        # The same identity pins a rewrite gets, so an edited fan-out subject
        # still updates only its own artifacts.
        if spec.node == "workflow_steps":
            with svc.lock:
                pin_workflow_identity(svc, spec.subject, result)
        elif spec.node == "page_details":
            with svc.lock:
                pin_page_identity(svc, spec.subject, result)
        elif spec.node == "data_model":
            pin_entity_set(result)
        elif spec.node == "entity_fields":
            with svc.lock:
                pin_entity_identity(svc, spec.subject, result)
        return result

    def _compose_ui(spec: TaskSpec) -> AgentResult:
        """The UI director and the UI engineer (see ``ui_engineer``). Their
        replies are code and prose, not artifact envelopes, and the engineer's
        is compiled before it is returned — so they have their own path."""
        import copy as _copy

        from services.blueprint import ui_engineer
        from services.llm_client import tell

        client = after_no_answer(model.for_task(spec.node, spec.agent)
                                 if isinstance(model, ModelRouter) else model, spec.feedback)
        project = str((svc.doc.get("application") or {}).get("id", ""))

        def record(u: Any, elapsed: float) -> None:
            if usage is not None and u is not None:
                usage.record(node=spec.node, agent=spec.agent, usage=u,
                             elapsed_s=elapsed, project=project)

        with svc.lock:
            doc = _copy.deepcopy(svc.doc)
        if spec.agent == "ui_director":
            t0 = time.monotonic()
            body, u = ui_engineer.compose_direction(doc, client, references=references.paths(svc.output_dir))
            record(u, time.monotonic() - t0)
            return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9,
                               proposals=[ArtifactProposal(section="composition",
                                                           natural_key="composition", body=body)])
        if spec.agent == "kit_engineer":
            from services.blueprint import component_kit
            t0 = time.monotonic()
            tell(reasoning, "Building this product's own set of parts.", "step", spec.node)
            # The files are written where they live, not into a scratch tree:
            # the pages composed next import them, and they must be on disk for
            # `ui_engineer.typecheck` to resolve `@/components/app/*` at all.
            body, u = component_kit.compose_kit(
                doc, client, Path(svc.output_dir) / "app")
            record(u, time.monotonic() - t0)
            return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9,
                               proposals=[ArtifactProposal(section="componentKit",
                                                           natural_key="componentKit", body=body)])
        page = next((p for p in doc.get("pages") or [] if str(p.get("id")) == spec.subject), None)
        if page is None:
            raise ValueError(f"{spec.subject} is not a page of this application")
        current = next((row for row in doc.get("pageCode") or []
                        if str(row.get("page")) == spec.subject), None)
        tell(reasoning, f"Writing {page.get('route')} in React.", "step", spec.node)
        # THE DESIGNER THE PERSON CHOSE (`application.uiDesigner`, or this page's
        # `designedBy`). When it is UX Pilot, the page's design is fetched here —
        # outside the document's lock, since it is minutes of network, and from
        # the ledger when its brief has not changed, so a rebuild spends nothing —
        # and the writer adapts it. A change to an existing page is made with
        # edits, not redrawn, so it never asks.
        reference = None
        if not getattr(spec, "brief", ""):
            from services.figma import react_reference as figma_pages
            from services.uxpilot import generate as uxpilot_pages

            # A FRAME A PERSON DREW WINS, as it does for the schema pages: the page that has a
            # `figmaFrame` stored in a connected design is adapted from that frame, whoever else
            # was asked. Every other page — no frame, or its frame unreadable — goes on to the
            # chosen designer exactly as before.
            reference, said = figma_pages.reference_for(doc, page, svc.output_dir)
            if said:
                tell(reasoning, said, "step", spec.node)
            if reference is None:
                reference, said = uxpilot_pages.reference_for(doc, page, svc.output_dir)
                if said:
                    tell(reasoning, said, "step", spec.node)
        # THE PAGE IS LOOKED AT AS IT IS WRITTEN (`page_look`): the reviewer
        # is the page reviewer's tier, and only a client that can see an
        # image can review one.
        critic = (model.for_task("page_look", "page_reviewer") if isinstance(model, ModelRouter) else model)
        if not getattr(critic, "accepts_images", False):
            critic = None
        def compose(doc: dict, page: dict) -> tuple[Any, list]:
            # A DRAWN PAGE IS BOUND, NOT WRITTEN (`services.drawn.binder`): its
            # views are the design's markup, and only load.ts and the page
            # around them are written — never on a change Smith briefs, which
            # edits the page like any other.
            from services.drawn import binder as drawn_binder
            if not getattr(spec, "brief", "") and drawn_binder.applies(doc, page):
                tell(reasoning, f"Attaching {page.get('route')} to its data — the drawing stays as drawn.",
                     "step", spec.node)
                body, spent = drawn_binder.bind(doc, page, Path(svc.output_dir) / "app", client,
                                                feedback=spec.feedback or "")
                seed = body.pop("seed", None)
                if seed:
                    from services.drawn.seed import record
                    with svc.lock:
                        for line in record(svc, seed, page_id=str(page.get("id")),
                                           app_root=str(Path(svc.output_dir) / "app")):
                            tell(reasoning, f"Sample data from the drawing — {line}.", "step", spec.node)
                return body, spent
            # DRAWN AS A PICTURE FIRST (`page_picture`): a page with no designer's
            # drawing is designed before it is written, and written to the picture.
            from services.blueprint import page_picture
            mine, drew = reference, []
            written_over = current if (spec.feedback or getattr(spec, "brief", "")) else None
            if page_picture.wanted(page, reference=reference, brief=getattr(spec, "brief", "") or "",
                                   current=written_over, critic=critic):
                tell(reasoning, f"Designing {page.get('route')} as a picture before writing it.",
                     "step", spec.node)
                mine, drew = page_picture.draw(
                    doc, page, svc.output_dir, ui_engineer._with(client, effort="medium", max_tokens=32000),
                    critic, on_look=lambda v: tell(
                        reasoning, f"The picture of {page.get('route')} scores {v.get('score')}/10.",
                        "step", spec.node))
            body, spent = ui_engineer.compose_page(
                doc, page, Path(svc.output_dir) / "app", client,
                feedback=spec.feedback or "", brief=getattr(spec, "brief", "") or "",
                current=written_over,
                critic=critic, reference=mine,
                on_look=lambda v: _looked(svc, spec, page, v, reasoning))
            return body, drew + spent

        from services.drawn.binder import NeedsFields

        try:
            try:
                body, spent = compose(doc, page)
            except NeedsFields as need:
                # WHAT THE DRAWING SHOWS, THE RECORDS HOLD. A drawn column no
                # field backs is added to its record (no screens to surface it
                # on: the drawing already shows it), then the page is bound again.
                if not _add_needed_fields(page, need.fields, reasoning):
                    raise
                with svc.lock:
                    doc = _copy.deepcopy(svc.doc)
                page = next((p for p in doc.get("pages") or [] if str(p.get("id")) == spec.subject), page)
                body, spent = compose(doc, page)
        except ui_engineer.NeedsWorkflow as need:
            # A SCREEN THAT NEEDS AN ACTION GETS IT, THEN IS WRITTEN. F&B's Edit
            # Category, Edit Menu Item and Incoming Orders, and SnapIt's
            # Profile and Product Detail, each failed the build with "needs a
            # workflow that does not exist yet" — the plan had edit screens and
            # no update workflows (2026-09-30, 2026-10-01). The writer was right
            # not to draw a Save that saves nothing; the build now adds what it
            # named, the way a person asking Smith would, and writes the page.
            if not _add_needed_workflows(page, need.needs, reasoning):
                raise
            with svc.lock:
                doc = _copy.deepcopy(svc.doc)
            page = next((p for p in doc.get("pages") or [] if str(p.get("id")) == spec.subject), page)
            body, spent = compose(doc, page)
        for u, elapsed, *who in spent:
            if usage is not None and u is not None:
                usage.record(node=spec.node, agent=who[0] if who else spec.agent, usage=u,
                             elapsed_s=elapsed, project=project)
        return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9,
                           proposals=[ArtifactProposal(section="pageCode",
                                                       natural_key=spec.subject, body=body)])

    def _convert_drawn(spec: TaskSpec) -> AgentResult:
        """One frame of a design held as the specification as a React view
        with its contract — or the shell, or every shared component (see
        `services.drawn`). The frame's markup is converted, not written; the
        one model call turns its example content into props."""
        import copy as _copy

        from services.drawn import convert
        from services.llm_client import tell

        with svc.lock:
            doc = _copy.deepcopy(svc.doc)
        prepared = convert.prepare(doc, svc.output_dir)
        client = model.for_task(spec.node, spec.agent) if isinstance(model, ModelRouter) else model
        # A retry after a reply that ran out of room thinks less, with more room.
        client = after_no_answer(client, str(getattr(spec, "feedback", "") or ""))
        spent: list = []
        project = str((svc.doc.get("application") or {}).get("id", ""))
        # WHAT A FAILED CONVERSION SPENT IS SPENT. Recorded only on success, the
        # rounds of a screen refused three times were missing from the run's cost
        # (DITANS, 2026-10-29).
        try:
            if spec.subject == convert.COMPONENTS_KEY:
                rows = convert.component_rows(prepared)
                report = convert.export_assets(prepared, svc.output_dir)
                tell(reasoning, f"Kept {len(rows)} shared components and {report.get('saved', 0) + report.get('kept', 0)} "
                     "icons and pictures from the design" + (f"; {len(report['missing'])} could not be rendered"
                                                              if report.get("missing") else "") + ".", "step", spec.node)
            elif convert.is_shell_subject(spec.subject):
                row = convert.shell_row(client, prepared, spec.subject, usage=spent, retry=at_high(client))
                rows = [row] if row else []
                where = spec.subject[len(convert.SHELL_PREFIX):] if spec.subject.startswith(convert.SHELL_PREFIX) else ""
                tell(reasoning, (f"Converted the frame {where}'s screens are drawn in." if where else
                                 "Converted the frame every screen is drawn in.") if rows
                     else (f"{where} draws no shared frame." if where else "The design draws no shared frame."),
                     "step", spec.node)
            else:
                if spec.subject not in prepared.static:
                    raise ValueError(f"{spec.subject} has no stored drawing to convert")
                tell(reasoning, f"Converting {prepared.headings.get(spec.subject) or spec.subject} to React.", "step", spec.node)
                rows = [convert.screen_row(client, prepared, spec.subject, usage=spent, retry=at_high(client))]
        finally:
            for u, elapsed in spent:
                if usage is not None and u is not None:
                    usage.record(node=spec.node, agent=spec.agent, usage=u, elapsed_s=elapsed, project=project)
        return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9,
                           proposals=[ArtifactProposal(section="drawnViews", natural_key=row["key"], body=row)
                                      for row in rows])

    def _pair_drawn(spec: TaskSpec) -> AgentResult:
        """Which phone and desktop drawings are one screen (`drawn.pairs`):
        one call, none when the design draws only one size."""
        import copy as _copy

        from services.drawn import pairs as drawn_pairs
        from services.llm_client import tell

        with svc.lock:
            doc = _copy.deepcopy(svc.doc)
        phones, _wides = drawn_pairs.candidates(doc)
        proposals: list[ArtifactProposal] = []
        if phones:
            client = model.for_task(spec.node, spec.agent) if isinstance(model, ModelRouter) else model
            # A retry after a reply that ran out of room thinks less, with more room.
            client = after_no_answer(client, str(getattr(spec, "feedback", "") or ""))
            spent: list = []
            project = str((svc.doc.get("application") or {}).get("id", ""))
            try:
                found, left = drawn_pairs.pair(client, doc, usage=spent)
            finally:
                for u, elapsed in spent:
                    if usage is not None and u is not None:
                        usage.record(node=spec.node, agent=spec.agent, usage=u, elapsed_s=elapsed, project=project)
            tell(reasoning, f"{len(found)} of {len(phones)} phone screens are drawn for the desktop too; each pair "
                 "is one page." + (f" Left out: {'; '.join(left[:5])}." if left else ""), "step", spec.node)
            proposals = [ArtifactProposal(section="drawnPairs", natural_key=p["phone"], body=p) for p in found]
        return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9, proposals=proposals)

    def _compose_native(spec: TaskSpec) -> AgentResult:
        """One page as a React Native screen (see ``native_engineer``): the web
        writer's twin, for an application whose `mobile.native` is on. It writes
        `nativeCode` and nothing else, and what it adds to the Blueprint (a
        workflow the screen needs) is the web's to use too."""
        import copy as _copy

        from services.blueprint import native_engineer, ui_engineer
        from services.blueprint.native_projection import native_root
        from services.llm_client import tell

        client = after_no_answer(model.for_task(spec.node, spec.agent)
                                 if isinstance(model, ModelRouter) else model, spec.feedback)
        project = str((svc.doc.get("application") or {}).get("id", ""))
        with svc.lock:
            doc = _copy.deepcopy(svc.doc)
        page = next((p for p in doc.get("pages") or [] if str(p.get("id")) == spec.subject), None)
        if page is None:
            raise ValueError(f"{spec.subject} is not a page of this application")
        current = next((row for row in doc.get("nativeCode") or []
                        if str(row.get("page")) == spec.subject), None)
        tell(reasoning, f"Writing {page.get('route')} for the phone, in React Native.", "step", spec.node)
        root = native_root(svc.output_dir)

        def compose(doc: dict, page: dict) -> tuple[Any, list]:
            return native_engineer.compose_screen(
                doc, page, root, client, feedback=spec.feedback or "", brief=getattr(spec, "brief", "") or "",
                current=current if (spec.feedback or getattr(spec, "brief", "")) else None, node=spec.node)

        try:
            body, spent = compose(doc, page)
        except ui_engineer.NeedsWorkflow as need:
            # The same answer as the web page's: the screen was right not to draw a
            # Save that saves nothing; the build adds what it named, then writes it.
            if not _add_needed_workflows(page, need.needs, reasoning):
                raise
            with svc.lock:
                doc = _copy.deepcopy(svc.doc)
            page = next((p for p in doc.get("pages") or [] if str(p.get("id")) == spec.subject), page)
            body, spent = compose(doc, page)
        for u, elapsed, *who in spent:
            if usage is not None and u is not None:
                usage.record(node=spec.node, agent=who[0] if who else spec.agent, usage=u,
                             elapsed_s=elapsed, project=project)
        return AgentResult(task_id=spec.task_id, agent=spec.agent, confidence=0.9,
                           proposals=[ArtifactProposal(section="nativeCode", natural_key=spec.subject, body=body)])

    def _add_needed_workflows(page: dict, needs: list[str], reasoning: Any) -> list[str]:
        """Each workflow a page named as missing, declared, authored and
        projected — one at a time under the document's lock, so pages written
        in parallel never add the same one twice (an ask that an existing
        workflow already covers becomes an edit of it). Returns what landed."""
        from services.llm_client import tell
        from services.smith.workflow_change import WorkflowChangeError, add_workflow

        added: list[str] = []
        app_root = str(Path(svc.output_dir) / "app")
        with svc.lock:
            for need in needs:
                tell(reasoning, f"{page.get('route')} needs a workflow to {need} — adding it.", "step", "page_code")
                try:
                    out = add_workflow(svc, need, route=str(page.get("route") or ""), app_root=app_root,
                                       executor=executor, reasoning=reasoning, compose=False)
                except WorkflowChangeError as exc:
                    tell(reasoning, f"Could not add a workflow to {need}: {exc}", "step", "page_code")
                    continue
                added.append(str(out.get("name") or out.get("workflow") or need))
        return added

    def _add_needed_fields(page: dict, fields: list[dict], reasoning: Any) -> list[str]:
        """Each field a drawn page showed with nothing behind it, added to its
        record — the column only, under the document's lock. Returns what landed."""
        from services.llm_client import tell
        from services.smith.field_change import add_field
        from services.smith.section_change import SectionChangeError

        added: list[str] = []
        with svc.lock:
            for f in fields:
                try:
                    add_field(svc, str(f.get("entity")), {"name": f.get("name"), "type": f.get("type") or "string",
                                                           "label": f.get("label") or ""}, surface=False)
                except SectionChangeError as exc:
                    tell(reasoning, f"Could not add {f.get('entity')}.{f.get('name')}: {exc}", "step", "page_code")
                    continue
                added.append(f"{f.get('entity')}.{f.get('name')}")
                tell(reasoning, f"{page.get('route')} shows {f.get('label') or f.get('name')} — added it to "
                     f"{f.get('entity')}.", "step", "page_code")
        return added

    def _looked(svc: Any, spec: TaskSpec, page: dict, v: dict, reasoning: Any) -> None:
        """A look's verdict, told to whoever watches: the thoughts and the
        run ledger (from which the panel draws the page's score and picture)."""
        from services.llm_client import tell

        issues = [str(i.get("problem") or "") for i in (v.get("issues") or []) if i.get("problem")]
        tell(reasoning, f"Looked at {page.get('route')}: {v.get('score')}/10 — "
             + ("passed." if v.get("verdict") == "pass" else "sent back: " + "; ".join(issues[:3])),
             "step", spec.node)
        ledger = getattr(svc, "run_ledger", None)
        if ledger is None:
            return
        try:
            ledger.page_look(spec.node, spec.subject, route=str(page.get("route") or ""),
                             attempt=int(v.get("attempt") or 0), score=int(v.get("score") or 0),
                             verdict=str(v.get("verdict") or ""), issues=issues,
                             broken=len(v.get("broken") or []), shots=sorted(v.get("shots") or {}))
        except Exception:  # noqa: BLE001 — the account of the run never ends it
            pass

    def executor(spec: TaskSpec) -> AgentResult:
        if spec.node == "drawn_views":
            return _convert_drawn(spec)
        if spec.node == "drawn_pairs":
            return _pair_drawn(spec)
        if spec.agent in ("ui_director", "ui_engineer", "kit_engineer"):
            return _compose_ui(spec)
        if spec.agent == "native_engineer":
            return _compose_native(spec)
        # A REPAIR EDITS WHAT WAS ACCEPTED, AND A RETRY EDITS WHAT WAS
        # REFUSED. An observer repair carries the accepted answer in
        # `current`; a retry after a contract refusal now carries the refused
        # proposals in it, so a reply the contract turned back for one bad
        # field is fixed by an edit rather than written again from nothing
        # (31 full rewrites in the builds since 2026-09-15, each paid for).
        # The two data-model envelopes are a different reply shape and are
        # off the observer, so an observer repair of them still rewrites; a
        # refused data-model reply has already been parsed into proposals
        # and edits like any other.
        if (spec.feedback and getattr(spec, "current", ())
                and spec.agent != "a2ui_pages"
                and (not getattr(spec, "repair", False) or spec.node not in SCHEMA_BY_NODE)):
            edited = _edit_repair(spec)
            if edited is not None:
                return edited
        if spec.agent == "a2ui_pages" and spec.subject:
            # A REPAIR EDITS; A FIRST PASS COMPOSES. `feedback` is set only on
            # a retry or an observer repair, and only a page with an accepted
            # tree can be edited — a fresh page, or one whose layout the review
            # invalidated, has nothing to patch and composes in full.
            if spec.feedback:
                patched = _patch_page(spec)
                if patched is not None:
                    return patched
            composed = _compose_via_a2ui(spec)
            if composed is not None:
                return composed
        client = escalated(for_repair(after_refusal(after_no_answer(
            model.for_task(spec.node, spec.agent)
            if isinstance(model, ModelRouter)
            else model,
            spec.feedback,
        ), spec), spec), spec)
        # §5 — an application can be described by showing as well as by
        # telling. Resolved per call rather than threaded through `run`,
        # because the references belong to the application and `svc` is the
        # application: nothing between here and the orchestrator has to learn
        # about images for one to arrive.
        shown = (
            references.paths(svc.output_dir)
            if spec.node in references.SEES_REFERENCES
            and getattr(client, "accepts_images", False)
            else []
        )
        with svc.lock:  # the read; the call below runs without it
            system, user = build_prompt(
                svc.doc, spec.node,
                inline_schema=not getattr(client, "enforces_schema", True),
                subject=spec.subject, feedback=spec.feedback, references=shown,
                output_dir=svc.output_dir, brief=getattr(spec, "brief", "") or "",
                agent=spec.agent,
            )
        last: Exception | None = None

        for attempt in range(repair_attempts + 1):
            prompt = user
            if attempt and isinstance(last, Truncated):
                prompt = (
                    f"{user}\n\nYour previous reply was CUT OFF before it was "
                    f"complete: {last}. It was not wrong; it was too long for "
                    "the room. Write the same answer, complete, with no "
                    "explanation and no repetition — the budget is larger now."
                )
            elif attempt and last:
                prompt = (
                    f"{user}\n\nYour previous reply was rejected: {last}\n"
                    "Return a corrected envelope. Do not explain the mistake."
                )
            t0 = time.monotonic()
            reply_schema = SCHEMA_BY_NODE.get(spec.node, PROPOSAL_SCHEMA)
            try:
                raw = (
                    client(system=system, user=prompt, schema=reply_schema,
                           images=shown)
                    if shown else
                    client(system=system, user=prompt, schema=reply_schema)
                )
            except NoAnswer as exc:
                # Recorded before it surfaces: the call that wrote nothing is
                # the one that spent the most. Not retried here — asking again
                # with the same budget produced the same nothing on UAT, twice.
                if usage is not None and exc.usage is not None:
                    usage.record(
                        node=spec.node, agent=spec.agent, usage=exc.usage,
                        elapsed_s=time.monotonic() - t0,
                        project=str(svc.doc.get("application", {}).get("id", "")),
                    )
                raise
            elapsed = time.monotonic() - t0

            # Clients may return a bare str (test fakes) or a ModelReply.
            if isinstance(raw, ModelReply):
                text, reply_usage = raw.text, raw.usage
            else:
                text, reply_usage = raw, None
            if usage is not None and reply_usage is not None:
                usage.record(
                    node=spec.node, agent=spec.agent, usage=reply_usage,
                    elapsed_s=elapsed,
                    project=str(svc.doc.get("application", {}).get("id", "")),
                )

            try:
                parsed = parse_envelope(text, task_id=spec.task_id,
                                        agent=spec.agent, node=spec.node)
            except MalformedEnvelope as exc:
                if getattr(raw, "stop_reason", None) == "max_tokens":
                    spent_out = getattr(reply_usage, "output_tokens", 0) or 0
                    last = Truncated(
                        f"the reply was cut off at {spent_out:,} output tokens "
                        f"(budget {getattr(client, 'max_tokens', '?')}) before the "
                        "answer was complete", output_tokens=spent_out)
                    # THE RETRY GETS ROOM, NOT THE SAME CUT. Same lever as a
                    # reply that never started: least effort, most budget.
                    client = after_no_answer(client, f"Truncated: {last}")
                    continue
                last = exc
                continue
            if spec.node == "workflow_steps":
                with svc.lock:
                    pin_workflow_identity(svc, spec.subject, parsed)
            elif spec.node == "page_contracts":
                pin_page_set(parsed, svc.doc)
            elif spec.node == "page_details":
                with svc.lock:
                    pin_page_identity(svc, spec.subject, parsed)
                    if spec.attempt >= 2:
                        # The last attempt keeps the facts that resolve: a
                        # content plan with one bad source must not cost the
                        # feature its contracts.
                        from services.blueprint.page_content import drop_unresolved_content
                        for fault in drop_unresolved_content(parsed, svc.doc):
                            logger.warning("[page_details] %s: dropped content — %s", spec.subject, fault)
            elif spec.node == "data_model":
                pin_entity_set(parsed)
            elif spec.node == "entity_fields":
                with svc.lock:
                    pin_entity_identity(svc, spec.subject, parsed)
            return parsed

        if isinstance(last, Truncated):
            raise Truncated(f"{spec.node}: {last}", output_tokens=last.output_tokens)
        raise MalformedEnvelope(f"{spec.node}: {last}")

    # A model executor writes a fan-out's shared prefix to the cache; the
    # scheduler holds the node's other calls until the first has made it
    # readable (see the orchestrator's `_call_warm`).
    executor.warms_prefix = True  # type: ignore[attr-defined]
    return executor
