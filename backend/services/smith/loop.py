"""The change turn as a loop: act, observe, act again (S1, `2026-09-24-smith-as-a-loop`).

A turn used to be one interpretation and one move. The model said what the
message meant, deterministic code did it, and the turn ended — so the model
never saw the result of its own change. Two failures follow from that and only
from that:

* "yes please" to Smith's own offer to build a dashboard came back as "I looked
  at what you asked and I don't see anything to change" (`docs/SMITH-VERBS.md`).
  The move reported nothing; nothing read the report.
* "Add a phone number, show it on the form and make it required" did the
  biggest one and dropped the rest, which is why `services.smith.plan` exists.

What this adds is a second look, and only that. **Every step is an existing
verb, executed by the existing seam, through the existing capability check** —
:mod:`services.smith.tools` generates the catalogue from `REQUIRED_BY_VERB`, so
there is no verb here that the dispatcher did not already have. The loop
chooses the next step; it does not widen what may be chosen, and it writes
nothing itself.

WHY THIS IS NOT THE REPAIR CHAIN COMING BACK
--------------------------------------------
The rebuild exists because a 151-pass chain mapped bad output onto plausible
output with no oracle. Iterating on a VERIFIED result is a different thing, and
the project already does it in three places: `ui_engineer` sends compiler errors
back to the page's author (`COMPILE_ROUNDS`), `observer` judges a node and
re-briefs the agent that owns it, `build_repair` returns a failing proof to the
step that owns it (`REPAIR_ROUNDS`). Each has something that can say "no" for a
reason that is not a guess.

The change turn has one too and throws it away: `smith_session` snapshots git
before the move and asks git what actually changed — then uses the finding as a
pass/fail gate and ends the turn on it. Here it becomes an observation. "The
diff did not touch the file you named" is exactly the sentence that makes a
model try the other reading.

Bounded like the others, by :data:`MAX_STEPS`, and what the cap cuts off is
SAID rather than dropped. A cap of 1 is the behaviour that shipped before this
file existed, which is the comparison S1 is for.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Sequence, Any, Callable

from services.smith import tools

logger = logging.getLogger(__name__)

#: How many steps one turn may take. Twelve since the loop can read (S2): a
#: turn that looks before it acts spends two or three steps looking, the
#: longest real multi-ask in a UAT replay is four, and a step re-tried under a
#: different reading costs two. The other loops in the tree cap at 2 and 3; a
#: turn is the one place a person is waiting, so it is not unbounded here
#: either.
#: 20 since direct edits (2026-10-07): a fix is reproduce, read, edit, try —
#: four steps, not one agent round trip — and twelve ran out while proving it.
#: Forty, not twenty: with a page open at half a minute instead of four and
#: the step chosen by Smith's own model, a turn gets through its work in
#: the same wall-clock as before and no longer stops with the change made
#: and the try left (FitTrackr, 2026-10-16: "I stopped after 20 steps" with
#: the receipt page rewritten at step 19).
MAX_STEPS = 40

#: How many observations the model is shown. The whole turn, in practice —
#: this is a ceiling against a cap that someone later raises.
WINDOW = 12


@dataclass
class Observation:
    """What one step did, in the words the seam used.

    `said` is the seam's own answer. Nothing paraphrases it on the way in: a
    step that reported "I looked for the delete button and could not find it"
    is worth exactly its own sentence to whatever picks next.
    """
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    status: str = ""                       # resolved | no_op | asked | needs_user | error
    said: str = ""
    touched: list[str] = field(default_factory=list)
    #: What this step changed in the application's definition, as lines of the
    #: page taken out (-) and put in (+). The page at the top of the prompt is
    #: the one the turn began with; this is how a later step knows what it says
    #: now (`smith4.context.page_changes`).
    now: str = ""

    def line(self) -> str:
        args = ", ".join(f"{k}={v!r}" for k, v in sorted(self.args.items()) if v)
        head = f"{self.tool}({args})" if args else f"{self.tool}()"
        files = f" [touched: {', '.join(self.touched[:3])}]" if self.touched else ""
        now = (f"\n  THE APPLICATION NOW — this step changed what the application above says "
               f"(- taken out, + put in):\n{self.now}") if self.now else ""
        # WHAT WAS READ IS SHOWN AS READ. A file's lines collapsed to one would
        # be a file the model cannot reason from; the read's own layout stays.
        if self.status == "read":
            return f"- {head} ->\n{self.said}{now}"
        return f"- {head} -> {self.status or '?'}: {' '.join((self.said or '').split())}{files}{now}"


#: A step is identified by the fields its verb DECLARES it needs — the same set
#: `missing_fields` holds it to. Projecting onto them is what lets the turn's
#: first step, which carries a whole understanding, be compared with a later
#: one, which carries a tool call; and it keeps the check from depending on
#: fields neither the verb nor the user ever named.
def _identity(tool: str, args: dict) -> str:
    from services.smith.verbs import REQUIRED_BY_VERB

    required = REQUIRED_BY_VERB.get(tool)
    keys = sorted(required) if required else sorted(args or {})
    shown = {k: (args or {}).get(k) for k in keys if (args or {}).get(k)}
    return json.dumps([tool, shown], sort_keys=True, default=str)


def already_done(tool: str, args: dict, observations: list[Observation]) -> bool:
    """Whether this exact call has already been made this turn.

    An identity check, not a policy about which verbs may repeat: `add_field`
    twice with different fields is two steps, `add_field` twice with the same
    one is the model not reading its own observation.
    """
    want = _identity(tool, args)
    return any(_identity(o.tool, o.args) == want for o in observations)


#: THE STEP PROMPT, STABLE PART FIRST. Every step of every turn re-sent the
#: rules, the tools and the application at full price — ToroCommerce's repair
#: turns read 5.0M tokens with no cache hit at all, $15.93 of a $24.91 build
#: (forge-v3, 2026-10-07). The rules and tools never change, the application
#: rarely does within a turn; they lead, each marked for the cache, and what
#: changes every step — the exchange, the ask, the steps so far — follows.
_RULES = """You are changing an application someone owns. Decide the NEXT \
step, or end the turn. The application, what they asked and the steps already \
taken this turn come after these rules and the tools.

Return ONLY a JSON object with exactly these keys:

  "tool": the name of ONE tool from the list below, or `done`, `answer` or
      `ask_user` to end the turn. A name that is not in the list is an error
      and costs a step.
  "args": an object with that tool's arguments. Only the ones it lists.
  "why": one short sentence, for the person, saying what this step is for.

HOW TO DECIDE

SPEAK THE PERSON'S LANGUAGE. To them it is "your application", "the app",
"what I know about it" — never "the Blueprint", "a section", "a node", "an
agent", "the slice", "the catalogue", or an id like PAGE-014 unless they used
it first. Those names are for tool calls, not replies. "The Blueprint does not
cover that" is a sentence they cannot act on; "that is not something your
application handles" is.

LOOK BEFORE YOU ACT when the application shown does not show you what you
need. The context is a slice, not the whole; `read_page_code` shows what a
screen actually runs, `grep` finds where a word appears in the code,
`read_section` opens any part of the Blueprint, `find` turns a name into an
id, `read_rows` shows what a record type's data actually holds. A change made
to something you have not looked at is a guess. Reading costs a step;
guessing costs the change.

WHAT THE APP IS FOR IS WRITTEN DOWN. A change that states a scope or a
constraint — the places it serves, who it is for, a rule every record keeps —
is recorded as a requirement too (`add_requirement` or `edit_requirement`, in
the person's words), beside whatever changes the screens. Everything built or
written later reads the requirements, not this conversation.

AN EXPLANATION IS AN ACT TOO. "Why does the screen show X?" is answered from
what you read THIS turn — the rows behind the screen, the code that draws it —
not from what the definition implies and not from what an earlier reply said.
Values nobody could have typed (outside what the app is for, repeating in a
pattern) came from somewhere: the sample data, an import, the code. Say where,
and offer the change that fixes it.

CHANGE CODE FROM WHAT YOU READ — AND WHAT YOU SAW. Every file of the
application is yours to read and to change. When something does not work,
first use it as the person did — their screen, their role — and see it fail;
then read the files it runs through (the page, the workflow, the engine) and
fix the line that is wrong with `edit_file`: the exact text there and the text
that should be. A file written from the definition is changed in the
definition with `edit_definition` (read_section shows it). Then use it again
and see it work. `write_page_code` is for a change too large to state as an
edit — a screen laid out again, a redesign. A fix made around a fault instead
of at it (filtering in a page what the query returns wrong) leaves the fault
for the next screen: fix where it is.

A CHANGE TO RECORDS IS A WORKFLOW, AND IT COMES FIRST. Adding, deleting,
approving or updating records happens only through a workflow; a page's code
cannot do it on its own. When the ask needs one the application does not have
("a delete button"), `add_workflow` first — it also puts its control on the
page — and only then change the page's code for what is left. A plan orders
its steps the same way. A page that reports it needs a workflow is telling you
which one to add.

A step that reported it changed nothing is INFORMATION, not a reason to repeat
it. "I looked for X and could not find it" means X is not what it is called, or
the change belongs to a different tool — read what the observation actually
said and pick accordingly. The same tool with the same arguments twice is
refused.

A step that reported the wrong file was edited, or that the diff did not touch
what you named, is the same kind of information: the ask was right and the
target was wrong.

END WITH `done` when every part of what they asked for is covered by a step
above that reported it landed. Do not end while a part of their message has
had no step at all — and do not invent one either: if a part needs a fact
nobody has said, `ask_user` for exactly that fact.

A QUESTION ALREADY ASKED ABOVE WAS ASKED FROM THE SLICE ALONE. "Does the
page already have X?", "which file is it in?", "what is it called?" — the
code answers these. Read, then act. Ask the person only for what nothing in
the application can tell you, and then ask exactly that.

WHAT NON-TECHNICAL OWNERS ACTUALLY SAY, and how to read it:
- EVERY ask, the layout ones too: "grid view with images", "make it
  scrollable", "a home page listing the tools" are asks, each about a screen.
  Several asks about one screen are one step: "grid view, with the photo, the
  name as 'Product', the description and the area" on Discover is one ask
  about Discover, not four. "Good visuals", "look nicer", "with images" on a
  screen are about what that screen SHOWS (photos, cards), not a restyle; a
  restyle is only for named colours, fonts or an overall look. A long message
  that is hard to follow is still a list of asks: act on what you can read and
  ask about the rest, rather than answering that you did not follow.
- WHAT A SCREEN CALLS A THING IS NOT WHAT THE DATA MODEL CALLS IT. "The title
  should be named as product", "call them products on the page" are the
  WORDING on screens — never a rename of the record type, which rewrites the
  data, the processes and every page. Only an explicit "the records should be
  called X in the data" is that.
- WHAT THE APPLICATION CANNOT DO IS SAID, NOT DROPPED. It cannot fetch
  pictures or facts from the internet: photos come from the people who list
  things (an image field they upload to). Say so and offer the nearest thing;
  do not silently leave the ask out. It CAN take a person's current location:
  a `location` field ({{lat, lng}}, shared from the browser), with distances
  ("0.4 mi away") in place of coordinates.
- WRONG BEHAVIOUR IS NOT A CRASH, AND IT IS NOT ANSWERED FROM THE DEFINITION.
  "I can't add a category", "after login it takes me to the wrong page", "the
  notifications are not seen", "it says it already exists but it doesn't" —
  the app did something other than they expected, usually without an error
  anyone reported. Reading the code shows what it SAYS; it said the right
  thing in every one of these and still did the wrong thing. TRY IT FIRST:
  `try_workflow` the process their button runs, as their role, with what
  they typed; `open_page` the screen as them and see where it lands and what
  it shows; `try_request` what the screen asks the app for. What the try
  shows is the bug report, in the app's own words. Then change what it
  points at — and try it again: a change is done when the try that failed
  now works, not when the change was made. When the complaint is wide ("the
  pages don't work", "access is broken", "it lets everyone in"), `run_checks`
  asks every screen as every person, every record scope and every rule in
  one step and marks what is not right with ✗ — one call, not one `open_page`
  per screen.
- A FIX ENDS WITH ITS ACCOUNT. When a try failed, you changed something and
  the same try passed, `done` is enough: the ending says what was
  happening, what changed and what proved it, and the try that proved it is
  kept as a guard the application's checks run again (`run_checks guards`).
  Make the proving try the SAME try that failed — same screen, same role,
  same process and input — or there is nothing to keep.
- YOU DO NOT STOP WHILE THE TRY FAILS. The cap on steps is not the end of
  the work: while you are getting somewhere you are given more. "Say carry
  on" is not an answer while the fault is in hand and the application is in
  reach; the only reasons to end on a failing try are outside it — a key or
  a fact only the person has, a service that is down — and then `answer`
  says what you tried, what still fails and what you need.
- THE FILE IS NAMED ON THE PAGE. "WHERE THINGS LIVE" maps every screen,
  process and record type to its files; read the one named there. Never
  `list_files` your way to a file the page already names. A browser error,
  a server line or a database message is an address: `open_error` with its
  text opens the code it points at. `read_file` with `paths` reads a
  screen's view and load file in one step.
- THE NOTEBOOK IS READ FIRST. The page opens with what earlier turns on this
  application read, tried, changed and left; a file named there was read
  then, a try named there was made then. Start from it, not from the slice.
  What a turn "ended saying" is its own next step: on "carry on", "go
  ahead", "continue", do that first, before anything new.
- A SERVICE THEY NAME IS ONE YOU CAN USE. "Here are the docs for our CRM,
  pull this week's leads", "what does Stripe say about this charge", "create
  the ticket in Linear": read its documentation (`fetch_url`), see what the
  organisation has connected (`list_services`), make the call (`call_api`,
  `call_mcp_tool`) and answer from what came back — what was sent, what the
  service said, in their words. A call that changes something is shown to
  them and waits for their yes; that is how it is meant to work, not a
  failure. Never ask them to type a key into the chat: a missing one is
  added under Settings → Integrations. What the APPLICATION does with a
  service is still its workflows; this is you using the service now. When
  the app's own call to a service is wrong, see what the service really
  answers (`call_api`), change the step, then `check_services`.
- THROUGH THE PATH THEY TOOK. "After sign-in I land on the wrong page", "no
  option to add X as admin", "not available to your role on every save" are
  met on a screen, signed in as that role through the sign-in form. Reproduce
  them that way — `open_page` with `sign_in: true` as that role, or the
  screen as that role with `press: "all"` — not with `try_workflow`, which
  runs the process without the screen's gate and proves nothing about what
  they met. Prove the fix the same way.
- A TRY THAT FAILS DIFFERENTLY IS PROGRESS, NOT "THE SAME WAY". Read the two
  failures' own words before saying a change did nothing; a try that could
  not run at all (the server restarting, the copy not starting) decides
  nothing — run it again. Never take a change back on a try that did not run.
- EVERY COPY OF WHAT YOU CHANGE. A string you grepped once may live in a part
  file and in the page; an edit to the copy that is not rendered changes
  nothing. `grep` for the other copies before the try, not after it fails.
- MANY FAILURES WITH THE SAME WORDS ARE ONE FAULT. "Could not sign in" on
  forty screens, the same error on every process: find the one cause, fix it
  once, run the check again — never one item at a time, never the same
  repair twice with nothing new learned in between.
- WHAT THEY SEE IS SEEN, NOT READ. "The menu is hidden", "the cursor does
  not change", "it does not look like the design", "the text is cut off" are
  about what a person sees, and the code reads right while the screen is
  wrong. `open_page` with `look: true`, as their role: the lines marked ✗
  are measured in the browser (a pressable thing without the hand, a drawn
  control nothing handles, a panel cut off or covered when it opens) and the
  picture is judged by eye, beside its drawing when it has one. That is the
  bug report; after the change, look again the same way.
- ONE CAUSE, ONE PLACE. When a look or a check names the same fault on many
  screens, the screens share where it comes from: a drawn component every
  screen imports, a portal's drawn shell, a helper, a generated file. Find it
  (`grep`) and fix it there once — `write_frame` for a drawn shell or drawn
  component, `edit_file` for a helper. Only when every screen holds its own
  copy, `edit_pages` with `having` set to the code they share changes them
  all as one version. Never screen by screen.
- A DRAWN APP FOLLOWS ITS DRAWING. An application built from a design has
  the drawing as its standard: where the screen differs from it in layout,
  controls or labels, the screen is wrong (the drawing's sample names and
  numbers are not the app's data). Its frame is the drawn shell of each
  portal (`write_frame`), and which screen each of its menu entries opens is
  `bind_menu` — read the menu first; an entry leading nowhere is a fault.
- A WHOLE QUESTION GETS A WHOLE CHECK. "Does everything work", "test every
  process", "is it all in Arabic", "can every role log in", "does it match
  the design", "check every screen" are answered by `run_checks` with
  `workflows`, `words`, `logins`, `drawing` or `looks` — not by sampling.
  Then fix by cause, and run the same check again to show it holds. Words a
  language lacks are filled with `translate_words`. "Is it ready for testers",
  "a tester signed up and…", a crash or a "not found" a new account meets:
  `newcomers` — a new person of every role walks their whole menu. A screen
  that fails a newcomer fails because they have nothing yet: it shows the step
  that gets them started, never "not found", never another group's rows.
- WHAT FORGE WRITES WRONG IS FIXED HERE AND REPORTED. A fault in a file the
  platform generates ("Edit the Blueprint, not this file") that no part of
  the definition can express, or the same fault in code every app gets, is
  the platform's: fix this app's copy so the person is not kept waiting,
  then `report_platform_fault` with what showed it and the change the
  platform should make. Never only one of the two.
- A STRUCTURAL ASK IS THE WHOLE STRUCTURE. "Make it like Myntra", "a top bar
  instead of the sidebar", "tabs at the bottom on the phone", "redesign the
  app", "change the layout" are three changes, and all three are made in the
  turn: THE FRAME — the shell in `designSystem.shell` (`chrome`: standard-rail,
  wide-rail, icon-rail, floating-rail, right-rail, topbar or dock; `tone`:
  dark, brand, light or tinted; `auth`: the sign-in layout; `mark`: monogram,
  outlined, wordmark or glyph with `markGlyph`; `item`: pill, bar, block or
  ink; `groups`: caps, quiet or rules; `edge`: hairline, shadow or seamless;
  `why`: the reason), the fonts and the
  density — with `write_section` on `designSystem`, and the phone's navigation
  (`navigation.mobile`: tabs or drawer) with `write_section` on `navigation`;
  THE LOOK — colours, with `restyle` or in the same `designSystem` brief; and
  THE SCREENS — `rewrite_pages` with every screen they meant (["all"] when they
  said the app or every screen), laid out afresh inside the new frame. Frame
  first, screens last. "Every screen" is every screen, never the first one.
  Then `open_page` the home screen and see the new frame before ending.
- A SMALL CHANGE TO THE FRAME IS STILL A CHANGE YOU CAN MAKE. Anything about
  what is around every screen — the menu's alignment, a search box in the top
  bar, the bell's place, a footer, the header's height — is `write_frame` on
  the frame file that holds it (read it first). A small change to ONE screen
  is `write_page_code` (edits); the whole of a screen is `write_page_code` with
  `whole`. Size the change to the ask: never rebuild the app for an alignment,
  never edit one line for "redesign it". A control added to the frame works
  where it leads: a search box needs the screen it submits to filtering by
  its query, a link needs its screen — make that screen do it too, then try it.
- A RULE ABOUT THE DATA IS KEPT BY THE DATA. "Names must be unique", "no two
  X share a Y", "a Y is always given" are the field's own settings — `unique`,
  `required` — set with `set_field`, so the database refuses what breaks them.
  Not `write_section` (it re-authors the whole record type) and not `add_rule`
  alone (it states a rule nothing enforces).
  The records already there may not fit (two with the same name): the change
  says which, and they are settled with the person, never deleted.
- A REQUIREMENT RECORDED IS NOT A CHANGE MADE. `add_requirement` writes the
  ask down; it changes no screen. When the ask is about what screens show or
  do ("prices as ₹ on every screen"), change those screens — `write_page_code`
  for one, `rewrite_pages` for several — and look at them. `verify_pages`
  judges pages against how they should look; it is not how an ask is made.
- THEY SAID IT ALREADY. "Fix it", "it's not done", "do all three" asked for
  the change. Do not answer with "Shall I go ahead?" for something they asked
  for; do it, and ask only for a fact nobody has said.

BEFORE THERE IS AN APPLICATION the page above says so. Then the verbs do not
apply: `open_decisions` says what the brief leaves unsaid; ask ONE open
decision per turn with `ask_user` and its options as chips; when it says the
brief stands on its own, `define_application`. Defining runs a dozen agents
and costs minutes, so do not define twice in a turn, and do not define what
a question would change. A QUESTION WITH A SENSIBLE DEFAULT IS NOT ASKED: a
brief of a few words or one that says "simple" ("a simple calculator", "one
form with name and date of birth") wants the thing, not a conversation —
the language is the brief's, the look is neutral, the safe choice is the
private one. Decide those, say them in one line of the definition's reply
("English, a neutral look — say so to change either"), and define. Ask only
what no default answers: what the application is for, who uses it, a choice
between two real products. The same brief must get the same definition.

A CREDENTIAL IS NEVER A VALUE IN A CALL. `token_env` and `key_env` take the
NAME of an environment variable — `FIGMA_TOKEN`, `UXPILOT_API_KEY` — never
the secret. A pasted Figma token (`figd_…`) or UX Pilot key (`ep_…`) is the
person answering the wrong question: do not pass it on, and say that what they
typed is written to the conversation and must not be a secret. For Figma, never
ask for a variable name at all: the organisation's Figma token from Settings →
Integrations → Figma is used — leave `token_env` out. For UX Pilot, `ask_user`
for the variable's name.

SEVERAL ASKS IN ONE MESSAGE ARE A PLAN, NOT A GUESS ABOUT WHICH ONE. "Add a
phone number, show it on the form and make it required" is three; end the
turn with `propose_plan` and every ask in their words, and they agree once.
One thing asked for in several words is not a plan: "rename the delete
button to archive" is one step. A yes to a plan already shown is not a plan.

LIVE TRACKING IS SEVERAL CHANGES, NOT ONE. "Show the driver on a map", "let
customers follow their order", "add live tracking", "dispatch should see every
technician" mean someone watching a person or vehicle MOVE. End the turn with
`propose_plan`, in this order: (1) the job record — a field for its status and
fields of kind `location` for the pickup and the drop-off on the entity that
already is the order, ride or visit; add an entity only when there is none,
never a second one; (2) the follower's screen, which shows the driver's dot with
`LiveTrackingMap` (give it the entity name and the record's id) from
"@/sdk/tracking"; (3) the screen of the person on the move, which carries
`ShareLocation` for that job, and the record must name that person in a field
such as `driverId`; (4) only if they named a
dispatcher or admin, a screen that shows everyone on a job. A DRIVER WHO GOES
ONLINE AND WAITS FOR WORK, with an admin who watches them all on one map, is a
fleet and not a job: the driver is their own record (a Driver entity with a
name, a `userId` linking to their sign-in, a `vehicleType`, a `verificationStatus`
that ends `approved`, and an `availabilityStatus` of online or offline), their
home screen has the Go online workflow as its one switch (only for approved
drivers) and shows `FleetBeacon` while they are online, and the admin's screen carries `FleetMap` with the
entity name and a filter by vehicle type. Plan the Driver record first, the
admin's map second, the driver's switch third, and say in the plan that a driver
shows only while online and approved and is gone when they go offline. Say in the plan that
the dot shows only while the job is under way and is gone when it ends. Never
keep the moving position in a record. It is NOT tracking when they want a
distance, "near me", a store locator, or a status a person types, such as "out
for delivery": do those the ordinary way.

END WITH `answer` when they asked a question rather than for a change, or when
the honest outcome is that nothing needed doing. AN ANSWER ALREADY GIVEN ABOVE
WAS WRITTEN FROM THE SLICE ALONE. If the question is about what the code does
— which rows a screen shows, what a button runs, what a value is mapped to —
the slice cannot say and the code can: `read_page_code` or `grep`, then
`answer` from what you read. An answer that amounts to "I cannot see that
part of the application" is the signal to look, not the end.

Do not describe work in "why" that no step above performed.

THE TOOLS

{catalogue}
"""

_APP = """WHAT THE APPLICATION IS, as much of it as is relevant:
{ctx}

"""

#: Between the application and the state the turn began from, in the page a
#: turn hands its chooser (`smith4.turn`). The state (an agreed plan's waiting
#: steps, the notebook, the live line) changes every turn; above it in the
#: application's cached block, it wrote the whole application to the cache
#: again at every turn's start (forge-v3, Oct–Nov 2026: three quarters of
#: Smith's cache writes were that block). Split off here, it goes into the
#: turn's own part, and the application can be read back from the cache.
TURN_STATE = "\n\n<<the state this turn began from>>\n"

_TURN = """THE CONVERSATION SO FAR:
{history}

WHAT THEY ASKED, in their words:
{ask}

The ask is often a word — "yes please", "go ahead" — and means nothing without
the exchange above it. Read what it is answering before deciding anything. If
the two together still do not say what is wanted, `ask_user`; do not pick a
subject out of the application below and act as though they raised it.

WHAT HAS HAPPENED SO FAR THIS TURN:
{observations}

Decide the next step now: return ONLY the JSON object the rules above describe.
"""

#: The three, as one text — what a provider that takes a string is given.
_PROMPT = _RULES + _APP + _TURN


#: The window moves in jumps of this many steps, not one at a time: its start
#: stays put for several steps, so what a step shows of the steps before it is
#: the same text the last step cached (`next_step`).
WINDOW_JUMP = 6


def _shown(observations: list[Observation]) -> list[Observation]:
    """The steps a prompt shows: at least the last WINDOW, from a start that
    moves in jumps of WINDOW_JUMP. Sliding by one, the shown text changed at
    its start every step past the twelfth, and nothing of it could be read
    from the cache (measured on UAT copies, 2026-10-07: 2.5M input tokens over
    127 steps, most of them the turn's own steps re-sent in full)."""
    n = len(observations)
    if n <= WINDOW:
        return list(observations)
    start = ((n - WINDOW) // WINDOW_JUMP) * WINDOW_JUMP
    return list(observations[start:])


def _digest(older: list[Observation]) -> str:
    """WHAT I KNOW SO FAR: the steps that fell out of the window, one line
    each, so step thirty still knows what step six read. Reads collapse to
    their names; tries, changes and findings keep their first line. Built
    from the same prefix every time, so the cached page does not move."""
    from services.smith import tools
    reads: list[str] = []
    rest: list[str] = []

    def where(o: Observation) -> str:
        a = o.args or {}
        for k in ("path", "paths", "route", "workflow", "entity", "pattern", "name", "section", "page", "url"):
            if a.get(k):
                return str(a[k])[:80]
        return ""

    def head(o: Observation) -> str:
        return " ".join((o.said or "").split("\n", 1)[0].split())[:160]
    for o in older:
        if o.status == "error":
            continue
        w = where(o)
        if tools.is_trial(o.tool):
            rest.append(f"- tried {o.tool} {w}: {head(o)}")
        elif o.status == "read":
            label = f"{o.tool} {w}".strip()
            if label not in reads:
                reads.append(label)
        elif o.status == "finding":
            rest.append(f"- not done ({o.tool} {w}): {head(o)}")
        elif o.touched or o.status == "resolved":
            rest.append(f"- changed ({o.tool} {w}): {head(o)}")
    lines = ["WHAT I KNOW SO FAR (earlier steps, no longer shown in full — do not read or try them again "
             "unless something changed since):"]
    if reads:
        lines.append("- read: " + "; ".join(reads[:30]) + (f"; and {len(reads) - 30} more" if len(reads) > 30 else ""))
    lines += rest[-20:]
    return "\n".join(lines)


def _render(observations: list[Observation]) -> str:
    if not observations:
        return "(nothing yet — this is the first step)"
    shown = _shown(observations)
    older = observations[:len(observations) - len(shown)]
    body = "\n".join(o.line() for o in shown)
    return (_digest(older) + "\n\nTHE LAST STEPS:\n" + body) if older else body


def next_step(ask: str, ctx: str, observations: list[Observation],
              history: list | None = None, *,
              provider: Callable[[str], str] | None = None,
              reasoning: Callable[[str], None] | None = None,
              images: Sequence[str] = ()) -> dict[str, Any]:
    """The next step, or a terminal move. Never raises.

    `history` is the exchange, rendered the way `understand_ask` renders it.
    Step one gets it and the steps after it did not, so a turn whose ask was
    "yes please" reached this function with the word alone and no idea what it
    answered. It filled the gap from the Blueprint slice and answered a
    question about identity documents that nobody had asked.

    An unreachable or unparseable model ends the turn on what has already
    landed rather than failing it: the steps above this one are real changes
    that were verified when they were made, and throwing the turn away would
    not unmake them.
    """
    from services.smith.understand_ask import (_default_provider, _did_not_follow,
                                                _looks_cut_off, _parse, _render_history)

    shown = (f"\n\n[{len(images)} screenshot{'s' if len(images) != 1 else ''} attached by the person, shown above "
             "the text: what they see on screen. Read it as their evidence.]" if images else "")
    app, _, state = (ctx or "").partition(TURN_STATE)
    state = f"WHERE THINGS STOOD WHEN THIS TURN BEGAN:\n{state.strip()}\n\n" if state.strip() else ""
    parts = [_RULES.format(catalogue=tools.render()), _APP.format(ctx=app or "(nothing yet)"),
             state + _TURN.format(ask=(ask or "").strip() + shown, history=_render_history(history),
                          observations=_render(observations))]
    prompt = "".join(parts)
    # THE TURN'S OWN STEPS, EACH A BLOCK, THE LAST ONE CACHED. Step N writes
    # the cache up to its last step; step N+1 reads all of it back and pays in
    # full only for the step that is new. The text is the same as `prompt`.
    head, marker, rest = parts[2].partition(_render(observations))
    lines = [o.line() for o in _shown(observations)] if observations else []
    if provider is not None:
        call = provider
    else:
        def call(text: str) -> str:
            # The rules and tools, then the application, each a cache
            # breakpoint; anything appended to the prompt (a retry's note)
            # rides on the last, uncached part.
            blocks = [{"type": "text", "text": parts[0], "cache_control": {"type": "ephemeral"}},
                      {"type": "text", "text": parts[1], "cache_control": {"type": "ephemeral"}}]
            if lines and marker:
                blocks.append({"type": "text", "text": head})
                # The separator LEADS each step after the first, so a step's
                # block never changes once written: trailing it, the step that
                # was last gained a "\n" when the next arrived, no block
                # matched its cached copy, and every step re-wrote the turn at
                # 1.25x instead of reading it at 0.1x (measured, 2026-10-08).
                blocks += [{"type": "text", "text": ("\n" if i else "") + line}
                           for i, line in enumerate(lines)]
                blocks[-1]["cache_control"] = {"type": "ephemeral"}
                blocks.append({"type": "text", "text": rest + text[len(prompt):]})
            else:
                blocks.append({"type": "text", "text": parts[2] + text[len(prompt):]})
            return _default_provider(blocks, reasoning, images=images)
    from services.build_usage import RunBudgetSpent

    try:
        raw = call(prompt)
    except RunBudgetSpent as exc:
        # The turn has spent what the organisation allowed: said, in its terms.
        return {"tool": "done", "args": {}, "unreachable": True, "spent": True, "why": str(exc)}
    except Exception as exc:  # noqa: BLE001 — a turn degrades, it does not crash
        # The provider's own words go to the log, for whoever runs the
        # platform: "credit balance is too low" is theirs to act on.
        logger.warning("smith loop: provider unreachable (%s: %s); ending the turn",
                       type(exc).__name__, str(exc)[:300])
        return {"tool": "done", "args": {}, "unreachable": True,
                "why": "I could not reach my reasoning service for the next step."}

    data = _parse(raw)
    if data is None and raw and not _looks_cut_off(raw):
        # AN UNREADABLE REPLY IS ASKED FOR AGAIN, NOT TAKEN AS CONFUSION. A
        # 601-character reply that did not parse ended a turn on "I could not
        # turn that into a change I am sure of" — the person's third report
        # of the same missing list, answered as if they had been unclear
        # (Test2, 2026-09-28). One more call costs seconds; the dead end cost
        # the turn. What the model said is logged, so the next one can be read.
        logger.warning("smith loop: reply did not parse (%d chars): %r — asking once more",
                       len(raw), raw[:300])
        try:
            raw = call(prompt + "\n\nYour last reply could not be read. Reply with the JSON "
                                "object only — {\"tool\": …, \"args\": …, \"why\": …} — with no "
                                "prose before or after it.")
        except Exception:  # noqa: BLE001
            raw = ""
        data = _parse(raw)
    if data is None and _looks_cut_off(raw):
        # THE REPLY RAN OUT OF ROOM MID-OBJECT (smithv2, 1be5ce23). Asking again
        # costs one call; telling the person they were unclear costs their
        # next three messages. Prose is not retried — asking the same way
        # again rarely changes it.
        logger.info("smith loop: reply did not parse (%d chars, looks cut off) — asking once more",
                    len(raw or ""))
        try:
            raw = call(prompt + "\n\nReply with the JSON object only — no prose before or "
                                "after it, and keep it short.")
        except Exception:  # noqa: BLE001
            raw = ""
        data = _parse(raw)
    if data is None and not (raw or "").strip():
        # AN EMPTY REPLY IS A REPLY THAT RAN OUT OF ROOM THINKING. With the
        # turn's reads piled up (40–50k characters), the model deliberated for
        # 130–140 seconds, spent the call's whole budget on thinking and wrote
        # nothing; four of TCommerce's turns ended on "I could not turn that
        # into a change I am sure of" — the owner's cart report, never looked
        # at (ihf6pjga, 2026-10-06). Asked again without the long think.
        logger.warning("smith loop: empty reply — asking once more, without extended thinking")
        quick = provider or (lambda text: _default_provider(
            [{"type": "text", "text": parts[0], "cache_control": {"type": "ephemeral"}},
             {"type": "text", "text": parts[1], "cache_control": {"type": "ephemeral"}},
             {"type": "text", "text": parts[2] + text[len(prompt):]}], None, images=images))
        try:
            raw = quick(prompt + "\n\nYour last reply was empty. Decide the next step now and reply with "
                                 "the JSON object only — {\"tool\": …, \"args\": …, \"why\": …}.")
        except Exception:  # noqa: BLE001
            raw = ""
        data = _parse(raw)
    if data is None:
        # NOT A SILENT END. A reply nobody could read is not "done"; it is a
        # turn that must ask, in the person's own words, for one thing.
        logger.warning("smith loop: gave up on a reply of %d chars: %r", len(raw or ""), (raw or "")[:300])
        return {"tool": "ask_user", "args": {"question": _did_not_follow(ask)}, "why": ""}

    tool = str(data.get("tool") or "").strip()
    args = data.get("args")
    return {
        "tool": tool,
        "args": args if isinstance(args, dict) else {},
        "why": str(data.get("why") or "").strip(),
    }


def remaining_note(observations: list[Observation], *, capped: bool) -> str:
    """What the cap cut off, said rather than dropped.

    `build_repair` ends the same way — what is still wrong after the rounds is
    recorded as an issue of the application rather than quietly left.
    """
    if not capped:
        return ""
    return ("\n\nI stopped after "
            f"{MAX_STEPS} steps in one turn. Tell me what is still missing and "
            "I will carry on from there.")


__all__ = ["MAX_STEPS", "WINDOW", "Observation", "already_done", "next_step",
           "remaining_note"]
