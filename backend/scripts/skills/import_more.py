#!/usr/bin/env python3
"""Second re-runnable importer for the Forge skill library (backend/skills/library).

`import_library.py` owns the first 70 skills; this script owns the ones chosen in `more_picks.py`
(source repos ranked by GitHub stars). Both write the same on-disk layout. This one also owns the
shared files: it regenerates `manifest.json` and `THIRD-PARTY-NOTICES.md` for ALL skills (the first 70
are read back from disk, where `import_library.py --check` already proves them against their sources).

Each pick is fetched at its pinned commit through `gh api`, its repository licence is verified (SPDX from
the licence API and from the LICENSE text, both in the allowed list; or a per-skill LICENSE file), the
loader contract of services/skill_library.py is enforced, the vetted injection scan must be clean, and
skills that depend on bundled scripts are left out.

Usage (run with backend/.venv/bin/python):
  import_more.py              write/refresh the library
  import_more.py --check      verify our skills byte-for-byte against the pinned sources (and the shared files)
  import_more.py --dry-run    show what would be included/excluded, change nothing
  import_more.py --discover   re-read stars, HEAD commit and licence of every source repo and show drift
"""
from __future__ import annotations

import concurrent.futures
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))  # backend/

import import_library as IL  # noqa: E402  (its helpers: gh, tree, raw, process)
from more_picks import REPOS, REPO_EXCLUSIONS, STARS_CHECKED  # noqa: E402
from services import skill_library as L  # noqa: E402

LIB = IL.LIB
IMPORTED_AT = IL.IMPORTED_AT
MAX_TAGS = 5
MAX_SUMMARY = 170
#: A skill whose text tells the reader to run bundled scripts cannot work in Forge, which only reads text.
_SCRIPT_RUN = re.compile(r"\b(?:python3?|node|bash|sh|uv\s+run|npx|bun|deno|tsx|ruby)\s+(?:-\w+\s+)*[\w./${}-]*scripts?/", re.I)
_SCRIPT_MAX = 1  # more than this many such lines -> excluded


def parse_picks() -> list[dict]:
    entries = []
    for repo, (stars, ref, block) in REPOS.items():
        assert re.fullmatch(r"[0-9a-f]{40}", ref), (repo, ref)
        for line in block.strip().splitlines():
            path, category, tags, summary = (x.strip() for x in line.split("|", 3))
            tags_l = [t.strip() for t in tags.split(",") if t.strip()]
            assert category in L.CATEGORIES, (path, category)
            assert 3 <= len(tags_l) <= MAX_TAGS, (path, tags_l)
            assert 20 <= len(summary) <= MAX_SUMMARY, (path, len(summary))
            entries.append({"repo": repo, "path": path, "ref": ref, "category": category, "tags": tags_l,
                            "summary": summary, "stars": stars})
    keys = [(e["repo"], e["path"]) for e in entries]
    assert len(keys) == len(set(keys)), "duplicate picks"
    return entries


def _il_state() -> tuple[list[dict], dict[str, dict]]:
    """(manifest rows, slug -> skill.json) for import_library.py's skills, read back from disk."""
    keys = {(e["repo"], e["path"]) for e in IL.SKILLS + IL.EXCLUDED}
    try:
        disk = json.loads((LIB / "manifest.json").read_text("utf-8"))
        rows = [r for r in disk if (r["repo"], r["path"]) in keys]
        assert len(rows) == len(keys), "manifest.json lacks rows of import_library.py: run it first"
    except (OSError, ValueError, AssertionError):
        _, rows, _ = IL.build()
    sj = {}
    for r in rows:
        if r["status"] == "included":
            sj[r["slug"]] = json.loads((LIB / r["slug"] / "skill.json").read_text("utf-8"))
    return rows, sj


def build() -> tuple[dict[str, bytes], list[dict], list[dict], dict[str, dict]]:
    """(files of our skills, our manifest rows, our skill.json list, per-slug status for reporting)."""
    entries = parse_picks()
    il_rows, il_sj = _il_state()
    taken = set(il_sj)
    # Evaluate in parallel, then settle slugs in a fixed order (stars desc, then path) so it is deterministic.
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        raw_results = list(ex.map(lambda e: IL.process(e) | {"entry": e}, entries))
    results = []
    order = sorted(range(len(entries)), key=lambda i: (-entries[i]["stars"], entries[i]["repo"], entries[i]["path"]))
    for i in order:
        e = entries[i]
        res = raw_results[i]
        if res["status"] == "included":
            # Re-run the extra checks on the already fetched files (no second fetch).
            res = _extra(res, taken)
            if res["status"] == "included":
                taken.add(res["slug"])
        results.append(res)
    files: dict[str, bytes] = {}
    manifest, included = [], []
    for r in results:
        e = r["entry"]
        slug = r.get("slug") or re.sub(r"[^a-z0-9-]", "-", e["path"].rstrip("/").split("/")[-1].lower())
        manifest.append({"repo": e["repo"], "path": e["path"], "ref": e["ref"], "slug": slug,
                         "status": r["status"], "reason": r["reason"]})
        if r["status"] != "included":
            continue
        m = r["meta"]
        for rel, data in r["files"].items():
            files[f"{slug}/{rel}"] = data
        files[f"{slug}/LICENSE"] = r["lic_text"].encode("utf-8")
        rels = sorted(r["files"])
        sj = {"slug": slug, "name": m["name"], "description": m["description"], "summary": e["summary"],
              "category": e["category"], "tags": e["tags"], "author": m["author"],
              "source": {"repo": e["repo"], "path": e["path"], "ref": e["ref"],
                         "url": f"https://github.com/{e['repo']}/tree/{e['ref']}/{e['path']}"},
              "license": m["license"], "imported_at": IMPORTED_AT, "stars": e["stars"],
              "stars_checked": STARS_CHECKED, "files": rels,
              "bytes": sum(len(r["files"][x]) for x in rels)}
        files[f"{slug}/skill.json"] = (json.dumps(sj, indent=2, ensure_ascii=False) + "\n").encode()
        included.append(sj)
    for repo, stars, reason in REPO_EXCLUSIONS:
        manifest.append({"repo": repo, "path": "(repository)", "ref": "(not pinned)", "slug": "",
                         "status": "excluded", "reason": reason, "stars": stars})
    # Shared files, for every skill.
    all_rows = il_rows + manifest
    all_rows.sort(key=lambda r: (r["repo"], r["path"]))
    files["manifest.json"] = (json.dumps(all_rows, indent=2, ensure_ascii=False) + "\n").encode()
    allsj = list(il_sj.values()) + included
    lines = ["# Third-party notices", "",
             "The skills in this library are third-party material. Each SKILL.md and each reference "
             "document is kept unmodified (byte for byte) from the pinned upstream commit and is used under "
             "the licence listed below; the licence text is stored beside each skill in its `LICENSE` file. "
             "Copyright remains with the respective authors. This file is generated by "
             "`backend/scripts/skills/import_more.py` for every skill (it also covers those imported by "
             "`import_library.py`); do not edit by hand.", ""]
    for sj in sorted(allsj, key=lambda s: s["slug"]):
        lines += [f"## {sj['name']} (`{sj['slug']}`)", "",
                  f"- Author: {sj['author']}", f"- Source: {sj['source']['url']}",
                  f"- Licence: {sj['license']}", ""]
    files["THIRD-PARTY-NOTICES.md"] = "\n".join(lines).encode()
    return files, manifest, included, {r["entry"]["path"]: r for r in results}


def _extra(r: dict, taken: set[str]) -> dict:
    """The post-fetch checks of `evaluate`, applied to an IL.process result."""
    e = r["entry"]

    def drop(reason: str) -> dict:
        r.update(status="excluded", reason=reason, files={})
        return r

    slug = re.sub(r"[^a-z0-9-]", "-", e["path"].rstrip("/").split("/")[-1].lower())
    if slug in taken:
        slug = f"{e['repo'].split('/')[0].lower()}-{slug}"
    if slug in taken:
        return drop(f"duplicate slug {slug}")
    if not L.SLUG_RE.match(slug):
        return drop(f"invalid slug {slug}")
    r["slug"] = slug
    skill_text = r["files"]["SKILL.md"].decode("utf-8")
    _, body = L.split_front_matter(skill_text)
    if not (200 <= len(body) <= L.MAX_BODY_CHARS):
        return drop(f"body {len(body)} chars outside 200..{L.MAX_BODY_CHARS}")
    for rel, data in r["files"].items():
        if len(data) > L.MAX_FILE_BYTES:
            return drop(f"{rel} is {len(data)} bytes, over {L.MAX_FILE_BYTES}")
        found = L.scan(data.decode("utf-8"), vetted=True)
        if found:
            return drop(f"vetted scan: {found[0]} ({rel})")
    runs = _SCRIPT_RUN.findall(skill_text)
    if len(runs) > _SCRIPT_MAX:
        return drop(f"requires running bundled scripts ({len(runs)} script invocations)")
    return r


def disk_files() -> dict[str, bytes]:
    return {str(p.relative_to(LIB)): p.read_bytes() for p in sorted(LIB.rglob("*")) if p.is_file()}


def discover() -> int:
    for repo, (stars, ref, block) in REPOS.items():
        live = int(IL.gh([f"repos/{repo}", "--jq", ".stargazers_count"]).decode().strip())
        head = IL.gh([f"repos/{repo}/commits/HEAD", "--jq", ".sha"]).decode().strip()
        try:
            lic = IL.gh([f"repos/{repo}/license", "--jq", ".license.spdx_id"]).decode().strip()
        except RuntimeError:
            lic = "(none)"
        flag = "" if head == ref else "  HEAD moved"
        print(f"{repo:42} stars {stars:>7} -> {live:>7}  licence {lic:14} picks {len(block.strip().splitlines()):>3}{flag}")
    return 0


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode == "--discover":
        return discover()
    files, manifest, included, results = build()
    mine = {sj["slug"] for sj in included}
    if mode == "--dry-run":
        for r in manifest:
            if r["status"] == "excluded" and r["slug"] != "" and r["path"] != "(repository)":
                print("EXCLUDED", r["repo"], r["path"], "->", r["reason"])
        print(f"included={len(included)} of {len(manifest) - len(REPO_EXCLUSIONS)} picks")
        return 0
    disk = disk_files() if LIB.exists() else {}
    shared = {"manifest.json", "THIRD-PARTY-NOTICES.md"}
    mine_disk = {k for k in disk if k.split("/")[0] in mine}
    # Folders of skills a previous run wrote that this run no longer includes (not import_library's).
    il_slugs = set(_il_state()[1])
    stale = {k for k in disk if "/" in k and k.split("/")[0] not in mine and k.split("/")[0] not in il_slugs}
    want = {k: v for k, v in files.items()}
    if mode == "--check":
        keys = sorted((set(want) | mine_disk | stale | shared) - (shared - set(want)))
        bad = [k for k in keys if want.get(k) != disk.get(k)]
        for k in bad:
            print("MISMATCH", k, "(missing on disk)" if k not in disk else "(unexpected)" if k not in want else "(differs)")
        print("OK: library matches pinned sources" if not bad else f"FAILED: {len(bad)} mismatches")
        return 1 if bad else 0
    for k, v in want.items():
        p = LIB / k
        if disk.get(k) != v:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(v)
    for k in stale:
        (LIB / k).unlink()
    for d in sorted((p for p in LIB.rglob("*") if p.is_dir()), key=lambda p: -len(p.parts)):
        if not any(d.iterdir()):
            d.rmdir()
    print(f"wrote {len(included)} skills ({len(want)} files incl. manifest and notices)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
