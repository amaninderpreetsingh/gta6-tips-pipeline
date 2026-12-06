"""Creator watchlist for the video sources (stdlib only): data/creators.json.

{"creators": {"instagram:<username>" | "youtube:<channel_id>": entry}, "queries": {"<platform>:<query>": {sent, accepted}}}
entry = {platform, handle, id, status, added, status_changed, checked, tips_accepted, tip_videos, last_tip, since_tip}
(tip_videos: videos with ≥1 accepted tip; entries written before it existed count it from 0.)

A creator with accepted tips from 2 distinct videos becomes "watching" (its recent uploads are polled every run);
a watched creator is dropped after 30 days or 10 checked videos without an accepted tip. The old
Instagram-only data/ig_accounts.json is migrated once (kept as ig_accounts.json.bak).
"""
import datetime as dt, json, os, re, tempfile
from pathlib import Path

PROMOTE_VIDEOS = 2        # candidate/dropped → watching once this many distinct videos earned an accepted tip
DROP_DAYS = 30            # watching → dropped after this long without an accepted tip...
DROP_CHECKED = 10         # ...or this many checked videos without one

REEL_RE = re.compile(r"instagram\.com/(?:reels?|p|tv)/([A-Za-z0-9_-]+)", re.I)
YT_RE = re.compile(r"(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})",
                   re.I)


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _iso(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(s):
    try:
        return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def empty():
    return {"creators": {}, "queries": {}}


# ---------- file ----------
def _from_legacy(accounts):
    """data/ig_accounts.json {"accounts": {username: {...}}} → creators entries."""
    out = {}
    for user, a in accounts.items():
        out["instagram:" + user] = {
            "platform": "instagram", "handle": user, "id": a.get("user_id"), "status": a.get("status"),
            "added": a.get("added"), "status_changed": a.get("status_changed"),
            "checked": _int(a.get("reels_checked")) or 0, "tips_accepted": _int(a.get("tips_accepted")) or 0,
            "last_tip": a.get("last_tip"), "since_tip": _int(a.get("reels_since_tip")) or 0}
    return out


def _read(path, key):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    part = data[key]
    if not isinstance(part, dict) or not all(isinstance(a, dict) for a in part.values()):
        raise ValueError(f"{key} is not {{name: {{...}}}}")
    return data


def load(path, legacy=None, migrate=True):
    """The watchlist. Missing or corrupt file → empty (logged; the next save rewrites it). When `path` does
    not exist yet but `legacy` (ig_accounts.json) does, its accounts are taken over; with `migrate`, that is
    saved to `path` at once and the old file renamed to <name>.bak (a dry run passes migrate=False)."""
    path = Path(path)
    if not path.exists():
        if legacy and Path(legacy).exists():
            try:
                accounts = _read(legacy, "accounts")["accounts"]
            except (OSError, ValueError, KeyError, TypeError) as e:
                log(f"watchlist: {legacy} unreadable ({e}), starting empty")
                return empty()
            data = {"creators": _from_legacy(accounts), "queries": {}}
            if migrate:
                try:
                    save(path, data)
                    Path(legacy).replace(str(legacy) + ".bak")
                    log(f"watchlist: migrated {len(accounts)} Instagram accounts from {Path(legacy).name} "
                        f"into {path.name}")
                except OSError as e:  # the run goes on with the accounts in memory; migration retries next run
                    log(f"watchlist: migration from {Path(legacy).name} failed ({e}); using it as is")
            return data
        log("watchlist: no file yet, starting empty")
        return empty()
    try:
        data = _read(path, "creators")
        queries = data.get("queries", {})
        if not isinstance(queries, dict) or not all(isinstance(q, dict) for q in queries.values()):
            raise ValueError("queries is not {query: {...}}")
    except (OSError, ValueError, KeyError, TypeError) as e:
        log(f"watchlist: {path} unreadable ({e}), starting empty")
        return empty()
    return {"creators": data["creators"], "queries": queries}


def save(path, data):
    """Atomic write: temp file in the same dir, fsync, os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"creators": data["creators"], "queries": data["queries"]}, f,
                      ensure_ascii=False, indent=1, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# ---------- lookups ----------
def family(item):
    """"instagram" | "youtube" (Shorts included), from the item id."""
    return "instagram" if item["id"].startswith("ig_") else "youtube"


def key(item):
    """The creator key of a video item, or None when its creator is unknown."""
    if item["id"].startswith("ig_"):
        return "instagram:" + item["username"] if item.get("username") else None
    return "youtube:" + item["channel_id"] if item.get("channel_id") else None


def watching(data, platform):
    """{key: entry} of the watched creators of one platform that can be polled (they have an id)."""
    return {k: a for k, a in data["creators"].items()
            if isinstance(a, dict) and a.get("platform") == platform and a.get("status") == "watching" and a.get("id")}


def ig_accounts(data):
    """The Instagram part in the shape instagram.collect() takes: {username: {status, user_id}}."""
    return {a.get("handle") or k.split(":", 1)[1]: {"status": a.get("status"), "user_id": a.get("id")}
            for k, a in data["creators"].items() if isinstance(a, dict) and a.get("platform") == "instagram"}


def hit_rate(data, item):
    """Accepted tips per checked video of the item's creator (0 when unknown)."""
    a = data["creators"].get(key(item) or "")
    if not isinstance(a, dict):
        return 0.0
    checked = _int(a.get("checked")) or 0
    # one video can give several tips: clamp so the rate stays a 0..1 share
    return round(min((_int(a.get("tips_accepted")) or 0) / checked, 1.0), 3) if checked else 0.0


def item_id_for_url(url):
    """A tip source url → the video item id it cites ("ig_<code>" / "yt_<video id>"), else None."""
    m = REEL_RE.search(url or "")
    if m:
        return "ig_" + m.group(1)
    m = YT_RE.search(url or "")
    return "yt_" + m.group(1) if m else None


# ---------- update after a merge ----------
def _label(k, a):
    platform, ident = k.split(":", 1)
    return f"{platform} @{ident}" if platform == "instagram" else f"{platform} {a.get('handle') or ident} ({ident})"


def update(data, sent, tips, now, polled=frozenset()):
    """After a merge. `sent`: the video items that went to Claude; `tips`: the valid tips it returned (each
    with "sources"); `polled`: keys of watched creators whose uploads were listed this run (only those can go
    stale by time: an outage must not drop anyone). Mutates `data` (creators + per-query yield); returns the
    status-change log lines."""
    stamp, changes, creators = _iso(now), [], data["creators"]
    for i in sent:
        if _query(i):
            qs = data["queries"].setdefault(_query(i), {"sent": 0, "accepted": 0})
            qs["sent"] = (_int(qs.get("sent")) or 0) + 1
        k = key(i)
        if not k:
            continue
        platform = family(i)
        ident = i.get("user_id") if platform == "instagram" else i.get("channel_id")
        a = creators.get(k)
        if not isinstance(a, dict):
            a = creators[k] = {"platform": platform, "handle": None, "id": None, "status": "candidate",
                               "added": stamp, "status_changed": stamp, "checked": 0, "tips_accepted": 0,
                               "tip_videos": 0, "last_tip": None, "since_tip": 0}
        a["handle"] = (i.get("username") if platform == "instagram" else i.get("channel")) or a.get("handle")
        if ident:
            a["id"] = str(ident)
        a["checked"] = (_int(a.get("checked")) or 0) + 1
        a["since_tip"] = (_int(a.get("since_tip")) or 0) + 1
    tipped = {}  # creator key -> ids of this run's videos with ≥1 accepted tip
    for cited in _cited(sent, tips):
        for k in {key(i) for i in cited} - {None}:  # one accepted tip per tip per creator
            a = creators[k]
            a["tips_accepted"] = (_int(a.get("tips_accepted")) or 0) + 1
            a["last_tip"], a["since_tip"] = stamp, 0
        for i in cited:
            if key(i):
                tipped.setdefault(key(i), set()).add(i["id"])
        for q in {_query(i) for i in cited} - {None}:  # ...and per query
            qs = data["queries"][q]
            qs["accepted"] = (_int(qs.get("accepted")) or 0) + 1
    for k, ids in tipped.items():  # once per video, however many tips it gave
        creators[k]["tip_videos"] = (_int(creators[k].get("tip_videos")) or 0) + len(ids)
    for k, a in creators.items():
        if not isinstance(a, dict):
            continue
        old = a.get("status")
        # Only a creator with an id can be polled (and so ever judged stale): no id, no promotion.
        if old in ("candidate", "dropped") and a.get("id") and (_int(a.get("tip_videos")) or 0) >= PROMOTE_VIDEOS:
            new = "watching"
        elif old == "watching":
            known = [x for x in (_ts(a.get("last_tip")), _ts(a.get("status_changed")), _ts(a.get("added")))
                     if x is not None]
            if not known:  # hand-made entry without dates: its 30 days start now
                a["status_changed"], known = stamp, [now]
            stale = k in polled and now - max(known) >= DROP_DAYS * 86400
            new = "dropped" if stale or (_int(a.get("since_tip")) or 0) >= DROP_CHECKED else old
        else:
            new = old
        if new != old:
            a["status"], a["status_changed"], a["since_tip"] = new, stamp, 0
            if new == "dropped":  # coming back takes accepted tips from 2 fresh videos
                a["tips_accepted"], a["checked"], a["tip_videos"] = 0, 0, 0
            changes.append(f"watchlist: {_label(k, a)} {old}→{new}")
    return changes


def _query(i):
    return f"{family(i)}:{i['query']}" if i.get("query") else None


def _cited(sent, tips):
    """Per tip: the sent video items its sources cite."""
    by_id = {i["id"]: i for i in sent}
    for t in tips:
        ids = {item_id_for_url(s.get("url")) for s in t.get("sources") or [] if isinstance(s, dict)}
        yield [by_id[x] for x in sorted(ids - {None}) if x in by_id]


def yield_line(sent, tips):
    """This run's per-query yield as one log line: query → sent → tips accepted (None without tagged items)."""
    runs = {}
    for i in sent:
        if _query(i):
            runs.setdefault(_query(i), [0, 0])[0] += 1
    for cited in _cited(sent, tips):
        for q in {_query(i) for i in cited} - {None}:
            runs[q][1] += 1
    if not runs:
        return None
    return "query yield (sent → tips): " + "; ".join(f"{q} {s} → {a}" for q, (s, a) in sorted(runs.items()))
