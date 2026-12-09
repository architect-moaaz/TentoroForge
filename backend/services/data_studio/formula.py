"""Calculations a person writes in a report: `[Payout] * 1.2`, `YEAR([Filed on])`,
`IF([Status] = "Paid", [Payout], 0)`.

A formula is read by this parser, not handed to the database: fields are named
in square brackets, text is in quotes, and only the functions in FUNCTIONS
exist. What comes out is SQL built from those pieces alone, so nothing a person
types ever runs as SQL. Every mistake is said in words, with what was meant
when it can be guessed.

Kinds: every value is a number, text, a date or a yes/no — sums and averages
take numbers, date functions take dates, IF takes a yes/no test.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import Callable

NUMBER, TEXT, DATE, FLAG = "number", "text", "date", "flag"
MAX_LENGTH, MAX_DEPTH = 500, 24

KIND_WORDS = {NUMBER: "a number", TEXT: "text", DATE: "a date", FLAG: "a yes/no"}


class FormulaProblem(ValueError):
    """A formula that cannot be worked out; the message says why, in words."""


@dataclass(frozen=True)
class Fn:
    name: str
    group: str
    usage: str
    about: str
    example: str
    args: tuple[int, int]                    # least, most (-1: any number)


#: What a person can call. The SQL each one becomes is in `_call`.
FUNCTIONS: tuple[Fn, ...] = (
    Fn("ROUND", "Numbers", "ROUND(number, places)", "Rounds to so many places after the point.", "ROUND([Payout], 0)", (1, 2)),
    Fn("ABS", "Numbers", "ABS(number)", "The number without its minus sign.", "ABS([Balance])", (1, 1)),
    Fn("CEILING", "Numbers", "CEILING(number)", "Rounds up to a whole number.", "CEILING([Hours])", (1, 1)),
    Fn("FLOOR", "Numbers", "FLOOR(number)", "Rounds down to a whole number.", "FLOOR([Hours])", (1, 1)),
    Fn("PERCENT", "Numbers", "PERCENT(part, whole)", "The part as a percentage of the whole.", "PERCENT([Paid], [Billed])", (2, 2)),
    Fn("LARGER", "Numbers", "LARGER(a, b)", "The larger of two numbers.", "LARGER([Estimate], [Actual])", (2, 2)),
    Fn("SMALLER", "Numbers", "SMALLER(a, b)", "The smaller of two numbers.", "SMALLER([Estimate], [Actual])", (2, 2)),
    Fn("UPPER", "Text", "UPPER(text)", "In capital letters.", "UPPER([Region])", (1, 1)),
    Fn("LOWER", "Text", "LOWER(text)", "In small letters.", "LOWER([Email])", (1, 1)),
    Fn("TRIM", "Text", "TRIM(text)", "Without spaces at either end.", "TRIM([Name])", (1, 1)),
    Fn("CONCAT", "Text", "CONCAT(a, b, …)", "Joins pieces of text into one.", 'CONCAT([First name], " ", [Last name])', (2, 10)),
    Fn("LEFT", "Text", "LEFT(text, count)", "The first few characters.", "LEFT([Postcode], 3)", (2, 2)),
    Fn("RIGHT", "Text", "RIGHT(text, count)", "The last few characters.", "RIGHT([Phone], 4)", (2, 2)),
    Fn("LENGTH", "Text", "LENGTH(text)", "How many characters.", "LENGTH([Notes])", (1, 1)),
    Fn("REPLACE", "Text", "REPLACE(text, find, with)", "Swaps every match for something else.", 'REPLACE([Code], "-", "")', (3, 3)),
    Fn("CONTAINS", "Text", "CONTAINS(text, part)", "Yes when the text has the part in it (any case).", 'CONTAINS([Notes], "urgent")', (2, 2)),
    Fn("YEAR", "Dates", "YEAR(date)", "The year, like 2026.", "YEAR([Filed on])", (1, 1)),
    Fn("QUARTER", "Dates", "QUARTER(date)", "The quarter, 1 to 4.", "QUARTER([Filed on])", (1, 1)),
    Fn("MONTH", "Dates", "MONTH(date)", "The month, 1 to 12.", "MONTH([Filed on])", (1, 1)),
    Fn("MONTH_NAME", "Dates", "MONTH_NAME(date)", "The month's name, like March.", "MONTH_NAME([Filed on])", (1, 1)),
    Fn("DAY", "Dates", "DAY(date)", "The day of the month.", "DAY([Filed on])", (1, 1)),
    Fn("WEEKDAY", "Dates", "WEEKDAY(date)", "The day's name, like Monday.", "WEEKDAY([Filed on])", (1, 1)),
    Fn("DAYS_BETWEEN", "Dates", "DAYS_BETWEEN(start, end)", "How many days from one date to another.", "DAYS_BETWEEN([Filed on], [Paid on])", (2, 2)),
    Fn("ADD_DAYS", "Dates", "ADD_DAYS(date, days)", "The date so many days later (or earlier with a minus).", "ADD_DAYS([Filed on], 30)", (2, 2)),
    Fn("TODAY", "Dates", "TODAY()", "Today's date.", "DAYS_BETWEEN([Filed on], TODAY())", (0, 0)),
    Fn("IF", "Logic", "IF(test, then, otherwise)", "One value when the test is true, another when not.", 'IF([Payout] > 1000, "Large", "Small")', (3, 3)),
    Fn("IFEMPTY", "Logic", "IFEMPTY(value, instead)", "The value, or something instead when it is empty.", 'IFEMPTY([Region], "Unknown")', (2, 2)),
    Fn("AND", "Logic", "AND(test, test, …)", "Yes when every test is true.", 'AND([Paid], [Payout] > 0)', (2, 10)),
    Fn("OR", "Logic", "OR(test, test, …)", "Yes when any test is true.", 'OR([Status] = "Open", [Status] = "New")', (2, 10)),
    Fn("NOT", "Logic", "NOT(test)", "Yes when the test is false.", "NOT([Paid])", (1, 1)),
)
_BY_NAME = {f.name: f for f in FUNCTIONS}

OPERATORS = (
    {"symbol": "+ - * /", "about": "Add, take away, multiply and divide numbers."},
    {"symbol": "&", "about": "Join text: [City] & \", \" & [Country]."},
    {"symbol": "= <> < > <= >=", "about": "Compare two values; gives yes or no."},
)


def catalogue() -> dict:
    """The functions and operators, as the builder lists them."""
    return {"functions": [{"name": f.name, "group": f.group, "usage": f.usage, "about": f.about, "example": f.example}
                          for f in FUNCTIONS],
            "operators": list(OPERATORS)}


# ── reading ────────────────────────────────────────────────────────────────

_TOKEN = re.compile(r"""\s*(?:
    (?P<field>\[[^\[\]]{1,120}\])
  | (?P<number>\d+(?:\.\d+)?)
  | (?P<string>"[^"]{0,200}"|'[^']{0,200}')
  | (?P<name>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op><=|>=|<>|!=|[-+*/&=<>(),])
)""", re.X)


def _tokens(text: str) -> list[tuple[str, str, int]]:
    out, i = [], 0
    text = text.rstrip()
    while i < len(text):
        m = _TOKEN.match(text, i)
        if not m or m.end() == i:
            bad = text[i:].strip()[:12]
            hint = " Put text in double quotes, and field names in square brackets." if bad[:1] not in "[\"'" else \
                " Close it with the matching bracket or quote."
            raise FormulaProblem(f"I can't read “{bad}”.{hint}")
        kind = m.lastgroup or ""
        out.append((kind, m.group(kind), m.start(kind)))
        i = m.end()
    return out


@dataclass
class Out:
    sql: str
    kind: str


Resolve = Callable[[str], "Out | None"]


class _Parser:
    def __init__(self, text: str, resolve: Resolve, known: list[str]):
        self.toks = _tokens(text)
        self.i = 0
        self.resolve = resolve
        self.known = known
        self.depth = 0
        self.used: list[str] = []

    # helpers
    def peek(self) -> tuple[str, str, int] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, value: str | None = None) -> tuple[str, str, int]:
        t = self.peek()
        if t is None:
            raise FormulaProblem(f"The formula stops too soon{f' — it needs “{value}”' if value else ''}.")
        if value is not None and t[1].upper() != value:
            raise FormulaProblem(f"Expected “{value}” but found “{t[1]}”.")
        self.i += 1
        return t

    def deeper(self) -> None:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaProblem("That formula nests too deeply to follow — split it into two calculations.")

    # grammar: compare > add > multiply > unary > primary
    def formula(self) -> Out:
        out = self.compare()
        t = self.peek()
        if t is not None:
            raise FormulaProblem(f"I don't know what to do with “{t[1]}” here. Is an operator or a comma missing?")
        return out

    def compare(self) -> Out:
        left = self.add()
        t = self.peek()
        if t and t[0] == "op" and t[1] in ("=", "<>", "!=", "<", ">", "<=", ">="):
            self.take()
            right = self.add()
            return _compare(left, "<>" if t[1] == "!=" else t[1], right)
        return left

    def add(self) -> Out:
        left = self.multiply()
        while (t := self.peek()) and t[0] == "op" and t[1] in ("+", "-", "&"):
            self.take()
            right = self.multiply()
            if t[1] == "&":
                left = Out(f"(CAST({left.sql} AS VARCHAR) || CAST({right.sql} AS VARCHAR))", TEXT)
            else:
                left = Out(f"({_num(left, t[1])} {t[1]} {_num(right, t[1])})", NUMBER)
        return left

    def multiply(self) -> Out:
        left = self.unary()
        while (t := self.peek()) and t[0] == "op" and t[1] in ("*", "/"):
            self.take()
            right = self.unary()
            left = Out(f"({_num(left, t[1])} * {_num(right, t[1])})" if t[1] == "*"
                       else f"({_num(left, '/')} / NULLIF({_num(right, '/')}, 0))", NUMBER)
        return left

    def unary(self) -> Out:
        t = self.peek()
        if t and t[0] == "op" and t[1] == "-":
            self.take()
            inner = self.unary()
            return Out(f"(-{_num(inner, '-')})", NUMBER)
        return self.primary()

    def primary(self) -> Out:
        t = self.take()
        kind, value, _ = t
        if kind == "number":
            return Out(value, NUMBER)
        if kind == "string":
            return Out("'" + value[1:-1].replace("'", "''") + "'", TEXT)
        if kind == "field":
            name = value[1:-1].strip()
            got = self.resolve(name)
            if got is None:
                close = difflib.get_close_matches(name, self.known, n=1, cutoff=0.5)
                raise FormulaProblem(f"There is no field “{name}”{f' — did you mean [{close[0]}]?' if close else '.'}")
            self.used.append(name)
            return got
        if kind == "op" and value == "(":
            self.deeper()
            inner = self.compare()
            self.take(")")
            self.depth -= 1
            return inner
        if kind == "name":
            upper = value.upper()
            if upper in ("TRUE", "YES"):
                return Out("TRUE", FLAG)
            if upper in ("FALSE", "NO"):
                return Out("FALSE", FLAG)
            fn = _BY_NAME.get(upper)
            if fn is None:
                close = difflib.get_close_matches(upper, list(_BY_NAME), n=1, cutoff=0.6)
                if self.peek() and self.peek()[1] == "(":
                    raise FormulaProblem(f"There is no function {value}{f' — did you mean {close[0]}?' if close else '.'}")
                raise FormulaProblem(f"“{value}” is not a field or a function. Put field names in square brackets, "
                                     f"like [{value}], and text in double quotes.")
            self.take("(")
            self.deeper()
            args: list[Out] = []
            if self.peek() and self.peek()[1] != ")":
                args.append(self.compare())
                while self.peek() and self.peek()[1] == ",":
                    self.take()
                    args.append(self.compare())
            self.take(")")
            self.depth -= 1
            least, most = fn.args
            if len(args) < least or (most >= 0 and len(args) > most):
                raise FormulaProblem(f"{fn.name} takes {_count(fn.args)}: {fn.usage}.")
            return _call(fn, args)
        raise FormulaProblem(f"“{value}” can't start a value here.")


def _count(args: tuple[int, int]) -> str:
    least, most = args
    if least == most:
        return "nothing" if least == 0 else f"{least} value{'s' if least > 1 else ''}"
    return f"{least} to {most} values"


# ── kinds ──────────────────────────────────────────────────────────────────

def _num(o: Out, why: str = "") -> str:
    if o.kind == NUMBER:
        return o.sql
    if o.kind == FLAG:
        return f"CAST({o.sql} AS INTEGER)"
    if o.kind == TEXT:
        return f"TRY_CAST({o.sql} AS DOUBLE)"
    raise FormulaProblem("Dates can't be added or multiplied — use DAYS_BETWEEN or ADD_DAYS." if why else
                         "That needs a number, not a date.")


def _text(o: Out) -> str:
    return o.sql if o.kind == TEXT else f"CAST({o.sql} AS VARCHAR)"


def _date(o: Out, fn: str) -> str:
    if o.kind == DATE:
        return o.sql
    if o.kind == TEXT:
        return f"COALESCE(TRY_CAST({o.sql} AS DATE), CAST(TRY_CAST({o.sql} AS TIMESTAMP) AS DATE))"
    raise FormulaProblem(f"{fn} needs a date, and this is {KIND_WORDS[o.kind]}.")


def _flag(o: Out, fn: str) -> str:
    if o.kind == FLAG:
        return o.sql
    raise FormulaProblem(f"{fn} needs a yes/no test, like [Status] = \"Paid\" or [Payout] > 100.")


def _compare(a: Out, op: str, b: Out) -> Out:
    if NUMBER in (a.kind, b.kind) and DATE not in (a.kind, b.kind):
        return Out(f"({_num(a)} {op} {_num(b)})", FLAG)
    if DATE in (a.kind, b.kind):
        return Out(f"({_date(a, 'Comparing dates')} {op} {_date(b, 'Comparing dates')})", FLAG)
    if a.kind == FLAG and b.kind == FLAG:
        return Out(f"({a.sql} {op} {b.sql})", FLAG)
    return Out(f"(lower({_text(a)}) {op} lower({_text(b)}))", FLAG)


def _call(fn: Fn, a: list[Out]) -> Out:
    n = fn.name
    if n == "ROUND":
        places = a[1] if len(a) > 1 else Out("0", NUMBER)
        if not re.fullmatch(r"\d{1,2}", places.sql):
            raise FormulaProblem("ROUND's places must be a plain whole number, like ROUND([Payout], 2).")
        return Out(f"round({_num(a[0])}, {places.sql})", NUMBER)
    if n in ("ABS", "CEILING", "FLOOR"):
        return Out(f"{ {'ABS': 'abs', 'CEILING': 'ceil', 'FLOOR': 'floor'}[n] }({_num(a[0])})", NUMBER)
    if n == "PERCENT":
        return Out(f"(100.0 * {_num(a[0])} / NULLIF({_num(a[1])}, 0))", NUMBER)
    if n in ("LARGER", "SMALLER"):
        return Out(f"{'greatest' if n == 'LARGER' else 'least'}({_num(a[0])}, {_num(a[1])})", NUMBER)
    if n in ("UPPER", "LOWER", "TRIM"):
        return Out(f"{n.lower()}({_text(a[0])})", TEXT)
    if n == "CONCAT":
        return Out("concat(" + ", ".join(f"COALESCE({_text(x)}, '')" for x in a) + ")", TEXT)
    if n in ("LEFT", "RIGHT"):
        return Out(f"{n.lower()}({_text(a[0])}, CAST({_num(a[1])} AS INTEGER))", TEXT)
    if n == "LENGTH":
        return Out(f"length({_text(a[0])})", NUMBER)
    if n == "REPLACE":
        return Out(f"replace({_text(a[0])}, {_text(a[1])}, {_text(a[2])})", TEXT)
    if n == "CONTAINS":
        return Out(f"contains(lower({_text(a[0])}), lower({_text(a[1])}))", FLAG)
    if n in ("YEAR", "QUARTER", "MONTH", "DAY"):
        return Out(f"{n.lower()}({_date(a[0], n)})", NUMBER)
    if n == "MONTH_NAME":
        return Out(f"monthname({_date(a[0], n)})", TEXT)
    if n == "WEEKDAY":
        return Out(f"dayname({_date(a[0], n)})", TEXT)
    if n == "DAYS_BETWEEN":
        return Out(f"date_diff('day', {_date(a[0], n)}, {_date(a[1], n)})", NUMBER)
    if n == "ADD_DAYS":
        return Out(f"CAST({_date(a[0], n)} + to_days(CAST({_num(a[1])} AS INTEGER)) AS DATE)", DATE)
    if n == "TODAY":
        return Out("current_date", DATE)
    if n == "IF":
        test = _flag(a[0], "IF")
        then, other = a[1], a[2]
        if then.kind == other.kind:
            return Out(f"(CASE WHEN {test} THEN {then.sql} ELSE {other.sql} END)", then.kind)
        if {then.kind, other.kind} <= {NUMBER, FLAG}:
            return Out(f"(CASE WHEN {test} THEN {_num(then)} ELSE {_num(other)} END)", NUMBER)
        return Out(f"(CASE WHEN {test} THEN {_text(then)} ELSE {_text(other)} END)", TEXT)
    if n == "IFEMPTY":
        v, instead = a
        if v.kind == instead.kind and v.kind != TEXT:
            return Out(f"COALESCE({v.sql}, {instead.sql})", v.kind)
        return Out(f"COALESCE(NULLIF(TRIM({_text(v)}), ''), {_text(instead)})", TEXT)
    if n in ("AND", "OR"):
        return Out("(" + f" {n} ".join(_flag(x, n) for x in a) + ")", FLAG)
    if n == "NOT":
        return Out(f"(NOT {_flag(a[0], 'NOT')})", FLAG)
    raise FormulaProblem(f"{n} is listed but not wired.")   # pragma: no cover — every listed name is above


def compile(text: str, resolve: Resolve, *, known: list[str] | None = None) -> tuple[Out, list[str]]:
    """The formula as SQL and its kind, with the fields it names; or a FormulaProblem."""
    text = (text or "").strip()
    if text.startswith("="):
        text = text[1:].strip()
    if not text:
        raise FormulaProblem("Write a formula, like [Payout] * 1.2.")
    if len(text) > MAX_LENGTH:
        raise FormulaProblem(f"That formula is longer than {MAX_LENGTH} characters — split it into two calculations.")
    p = _Parser(text, resolve, known or [])
    return p.formula(), p.used
