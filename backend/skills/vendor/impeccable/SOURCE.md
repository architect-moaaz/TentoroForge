# Source

Copied unchanged from https://github.com/pbakaus/impeccable at commit
`98b3a9d307d5e2477bac5fba66b557c8728bf3ad` (main on 2026-12-30), under its
Apache License 2.0 (`LICENSE` here; the project's own `NOTICE.md` beside it).

Copied: `.agent/skills/impeccable/SKILL.md` and, from its `reference/`,
`craft-floor.md`, `layout.md`, `typeset.md` and `colorize.md`. The launcher
scripts, the font index and the other playbooks are not part of what Forge
uses.

These files are the source material, not what Forge's agents read. The
skill itself is a router to a command-line launcher and its playbooks,
which an agent inside a build cannot run, so it is not handed over as it is.
Forge's own skill `backend/skills/no-slop` takes from `craft-floor.md` its
contrast, spacing and type floor and its list of category defaults to
refuse, said in the application's own terms. Changes made: reworded,
shortened, merged with unslop, and deferring to the direction and page
rhythm the design already chose.

To take a newer version: copy the files again at a new commit, update the
commit above, and carry whatever changed into the adapted skill by hand.
