"""Take Forge's baseline: the five learning measures over the last N days.

    cd backend && python3.11 scripts/learning_baseline.py --days 90 [--out FILE] [--json]

Reads the database named by DATABASE_URL, the app folders the projects point at,
and the usage ledger (FORGE_USAGE_LOG). Writes counts only — no app, person or
organisation names — so the table can be kept in the repository.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


async def _main(days: int, out: str | None, as_json: bool) -> int:
    from database import async_session
    from services.learning.baseline_sources import load_apps, load_usage
    from services.learning.measures import baseline, to_markdown

    until = datetime.now(timezone.utc)
    since = until - timedelta(days=days)
    async with async_session() as db:
        apps = await load_apps(db, since=since)
    result = baseline(apps, load_usage(), since=since, until=until)
    text = json.dumps(result.as_dict(), indent=2, default=str) if as_json else to_markdown(result)
    if out:
        Path(out).write_text(text, encoding="utf-8")
    print(text)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--out")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    return asyncio.run(_main(args.days, args.out, args.json))


if __name__ == "__main__":
    raise SystemExit(main())
