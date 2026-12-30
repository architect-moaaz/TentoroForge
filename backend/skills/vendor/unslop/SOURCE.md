# Source

Copied unchanged from https://github.com/heydamir/unslop at commit
`86c7e48a902b3ebab404a79489efdf16ae068773` (main on 2026-12-30), under its
CC BY 4.0 licence (`LICENSE` here). unslop was created by Damir Sokolovsky
(https://x.com/heydamir); keep this credit in any copy or adaptation.

Copied: `SKILL.md`, `references/signs.md`, `references/tokens.md`,
`references/visuals.md`. The rest of the repository (scripts, the story
video, example pages and reference images) is not part of what Forge uses.

These files are the source material, not what Forge's agents read. Forge's
own skill `backend/skills/no-slop` is adapted from them for agents that work
unattended inside a build: the parts written for a person in a chat (look at
the screen, audit, set the direction and wait for an answer, render up to
three times, the report and the story video) are left out, hex values are
left to the design system, and the rest is said in the application's own
terms (its surface and type-role classes, its rhythm, its icon set).
Changes made: reworded, shortened, merged with impeccable's craft floor, and
deferring to the direction and page rhythm the design already chose.

To take a newer version: copy the files again at a new commit, update the
commit above, and carry whatever changed into the adapted skill by hand.
