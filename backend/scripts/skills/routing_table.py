"""Show (or rewrite) who reads each library skill.

    python scripts/skills/routing_table.py            # print slug -> agents, and why
    python scripts/skills/routing_table.py --write    # rewrite tests/fixtures/skill_routing.json

Run it after adding a skill to the library or changing `services/skill_router.py`, READ the
printed routing, then `--write` it: the test that compares the library with that file is how a
change in who reads a skill gets a reviewer.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from services import skill_library as lib  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "skill_routing.json"


def main() -> int:
    skills = sorted(lib.library().values(), key=lambda s: (s.category, s.slug))
    for s in skills:
        print(f"{s.category:12} {s.slug:38} {', '.join(s.build_agents) or '(Smith only)':60} [{s.routed_by}]")
    if "--write" in sys.argv:
        GOLDEN.write_text(json.dumps({s.slug: list(s.build_agents) for s in sorted(skills, key=lambda s: s.slug)},
                                     indent=1, sort_keys=True))
        print(f"\nwrote {GOLDEN}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
