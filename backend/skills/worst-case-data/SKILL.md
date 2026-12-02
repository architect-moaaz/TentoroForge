---
name: worst-case-data
description: How a page and its parts hold up when the data is not kind — long and one-letter names, text in any script, values with nowhere to break, missing values, huge and zero numbers, forty records or none. Read by the kit engineer and the UI engineer; every page is rendered and reviewed under such data before it ships.
source: distilled from emilkowalski/skills (MIT) — break-ui and its CATALOG; see backend/skills/vendor/emil-kowalski/SOURCE.md
---

Pages get built against kind data: eight tidy rows with medium-length names. Real records are not
like that, and every page here is ALSO rendered with forty records of the data below, and with no
records at all, at a desk and on a 390px phone. The page must hold in all of them. Two faults are
proved by the browser and fail the page outright: the page scrolling sideways, and "undefined",
"NaN" or "[object Object]" printed on screen.

## What real data brings

- Names: `Aleksandra Wiśniewska-Kowalczyk`, `J`, `Christopher Alexander Montgomery III`, `王秀英`,
  `نور الهدى عبد الرحمن` (right to left), `🦊 Fox`, a name missing altogether.
- Values with nowhere to break: `bartholomew.fitzgerald@northwind-industries-holdings.example.com`, long
  URLs, ids, file names, `Benachrichtigungseinstellungen`.
- Copy from data: a 600-character note with a line break in it; an empty title; twelve tags.
- Numbers: `12,345,678.90`, `0`, `1`, `1,000,000`; a count of exactly one.
- Collections: none, one, forty.

## A row that holds

- The text column is the one that gives: `min-w-0 flex-1` on it (in a grid, `grid-cols-[minmax(0,1fr)_auto]`).
  Everything of fixed size — avatar, icon, badge, the trailing action — is `shrink-0`, so it is never
  squashed into an oval or pushed off the edge.
- A badge or chip never wraps: `whitespace-nowrap shrink-0`; decide what yields instead.
- Once text can wrap, top-align the row (`items-start`) so an avatar is not adrift beside three lines.

## Long text: wrap, truncate or clamp — decided per field

- **Wrap** what identifies something (a name, a title on its own page): two lines is fine.
- **Truncate** secondary metadata at the end (`truncate`), and put the full value in `title={value}` so it
  can still be read; it is shown in full on the record's own page.
- **Clamp** previews in cards and lists (`line-clamp-2`, `line-clamp-3`) so cards keep one height.
- **Break** values with no spaces where they would overflow: `[overflow-wrap:anywhere]` on an email, a
  URL, an id — never `break-all` on words, which splits ordinary words mid-way.
- **Never truncate** a number, an amount or a date. Give it the room.
- Text boxes with tall scripts or accents do not clip: no `overflow-hidden` on a tight line-height.
- A person's name in any script gets `dir="auto"` where it sits beside other text.

## Values that are not there

- Never print a missing value: no `null`, `undefined`, `NaN`, `[object Object]`, no blank gap where a
  value was. Show `—` in the muted ink, or leave the line out entirely and keep the layout steady.
- Formatters take `null` and `undefined` and return the dash; a status word or tone for a value the
  formatter does not know returns a neutral fallback, never `undefined` (a page that drew a chip for an
  unknown status crashed on an undefined tone).
- Initials come from the first and last word, by character not by byte (`Array.from(name)[0]`), skip
  suffixes like III, and fall back to an icon when there is no name.

## Numbers and counts

- Format through the app's formatters or `Intl.NumberFormat`: separators, the currency, `0` shown as 0.
  A huge count may be compact (`1.2M`) where precision does not matter; money is never compacted.
- `tabular-nums` wherever numbers are compared or right-aligned.
- Plurals are right at one and zero: `1 booking`, `0 bookings` (`n === 1 ? "booking" : "bookings"`).
- A share drawn as a bar is held to 0–100 however wrong the number is.

## Many records, and none

- Forty records: the page shows a sensible amount and says how many there are ("Showing 20 of 40",
  "Show more", pages) rather than one endless column.
- Twelve tags: the first few, then `+8`.
- None: an empty state that says what will be here and, when the person may, offers the action that
  creates the first one. Never a bare "No records".

## Phones

- The PAGE never scrolls sideways at 390px. A wide table scrolls inside its own `overflow-x-auto`
  container, or becomes stacked rows below `md`. Nothing has a fixed width wider than a phone.
- Nothing is reachable only by hovering.
