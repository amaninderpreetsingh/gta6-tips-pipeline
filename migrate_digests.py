#!/usr/bin/env python3
"""One-time migration: old markdown digests (digests/YYYY-MM-DD_HHMM.md) → data/tips.json.

Each digest goes to Claude (same headless call as gta6_tips.py) for structured tips, merged
with first_seen = the digest's timestamp (local time in the filename → UTC). Oldest first.
Idempotent: migrated digest names are recorded in <out>.migrated.json and skipped next time,
and duplicates merge into existing tips anyway.

Run: python3 migrate_digests.py [--digests DIR] [--out data/tips.json] [--dry-run]
"""
import argparse, datetime as dt, json, re, sys
from pathlib import Path

import gta6_tips, tips_store

HOME = Path(__file__).resolve().parent
NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}_\d{4})\.md$")

MIGRATE_PROMPT = """You are converting an old markdown GTA 6 tips digest into entries for a GTA 6 tips library.
Below DATA is the digest. Turn every real tip in it into one entry; keep each tip's source links as sources
(a "## Worth watching" list is not tips: skip it). Each <details> item under "## Spoilers" is a spoiler tip:
"spoiler": true, and its <summary> text (without the "Spoiler:" prefix) is the "hint". A tip marked
"(unverified)" gets "unverified": true. Map old headings to the closest category below.

""" + gta6_tips.RULES


def digest_time(name):
    """'2026-11-18_1106.md' (local wall-clock time) → '2026-11-18T19:06:00Z' (UTC)."""
    local = dt.datetime.strptime(NAME_RE.match(name).group(1), "%Y-%m-%d_%H%M")
    return tips_store.iso(local.astimezone())


def done_path(out):
    return out.with_name(out.name + ".migrated.json")


def migrate(digests, out, dry_run=False, log=print):
    """Returns (added, updated, migrated_names), or None if Claude failed on a digest. Digests
    finished before a failure are saved (unless dry_run), so a retry only redoes the rest."""
    store = tips_store.load(out)
    done_file = done_path(out)
    done = set(json.loads(done_file.read_text())) if out.exists() and done_file.exists() else set()
    files = sorted(p for p in Path(digests).glob("*.md") if NAME_RE.match(p.name))
    added = updated = 0
    names = []

    def write():
        if names and not dry_run:
            tips_store.save(out, store, tips_store.iso())
            done_file.write_text(json.dumps(sorted(done | set(names))) + "\n")

    try:
        for p in files:
            if p.name in done:
                log(f"{p.name}: already migrated, skipped")
                continue
            tips = gta6_tips.claude_json(MIGRATE_PROMPT, p.read_text(encoding="utf-8"), store)
            if tips is None:
                log(f"{p.name}: Claude failed — stopped; {len(names)} earlier digests kept, rerun to continue")
                return None
            store, a, u = tips_store.merge(store, tips, digest_time(p.name))
            log(f"{p.name}: {len(tips)} from Claude, {a} added, {u} updated")
            added, updated = added + a, updated + u
            names.append(p.name)
    finally:  # keep finished digests even on failure, exception or Ctrl-C
        write()
    return added, updated, names


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--digests", type=Path, default=HOME / "digests")
    ap.add_argument("--out", type=Path, default=HOME / "data" / "tips.json")
    ap.add_argument("--dry-run", action="store_true", help="ask Claude and print counts, write nothing")
    a = ap.parse_args(argv)
    res = migrate(a.digests, a.out, a.dry_run)
    if res is None:
        return 1
    added, updated, names = res
    print(f"{'dry run: ' if a.dry_run else ''}{len(names)} digests, {added} tips added, {updated} updated"
          + ("" if a.dry_run or not names else f" → {a.out}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
