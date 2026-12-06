"""Opt-out list data/optout.json (stdlib only): creators/publishers whose content the site never shows again.

{"entries": [{"kind": "instagram" | "youtube" | "domain" | "url", "value": "...", "channel_id"?: "UC...",
              "name"?: "...", "user_id"?: "...", "added": ISO}]}
  instagram  value = username (lowercase, no @); user_id when the watchlist knew it
  youtube    value = "UC..." channel id, "@handle" (resolved once at add time: channel_id + name) or a channel name
  domain     value = host without www./m. (subdomains match too)
  url        value = one exact source (video, reel, article, Reddit thread)

Every pipeline run drops matching items before the seen check and prunes the stored tips (prune). A missing file is
an empty list; a corrupt one raises ValueError (callers fail closed, it is never overwritten).
"""
import datetime as dt, json, os, re, tempfile, urllib.parse
from collections import namedtuple
from pathlib import Path

import creators, youtube_text

KINDS = ("instagram", "youtube", "domain", "url")
CHANNEL_RE = re.compile(r"UC[A-Za-z0-9_-]{22}")
HANDLE_RE = re.compile(r"@[A-Za-z0-9._-]{3,30}")
IG_USER_RE = re.compile(r"[a-z0-9._]{1,30}")
_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
DOMAIN_RE = re.compile(rf"{_LABEL}(?:\.{_LABEL})+")
IG_NOT_USERS = {"reel", "reels", "p", "tv", "explore", "stories", "accounts", "direct", "about", "legal"}
_HOST_PREFIX = re.compile(r"^(?:www|m)\.")
_IG_NAME = re.compile(r"^\s*(?:instagram\s*[:\-]?\s*@?([A-Za-z0-9._]+)|@([A-Za-z0-9._]+)\s+(?:on|via)\s+instagram)\s*$",
                      re.I)  # "Instagram: @user", "Instagram @user", "@user on Instagram"
_YT_NAME = re.compile(r"^\s*youtube\s*[:\-]\s*(.+?)\s*$", re.I)
NAME_MAX = 100

Rules = namedtuple("Rules", "keys domains ig_users ig_ids yt_ids yt_names yt_handles")


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def empty():
    return {"entries": []}


# ---------- urls ----------
def _split(url):
    """(scheme, host without www./m., path, query) of an http(s) url, else None."""
    url = url.strip() if isinstance(url, str) else ""
    if not url or re.search(r"\s", url):
        return None
    try:
        u = urllib.parse.urlsplit(url)
        host = (u.hostname or "").lower()
    except ValueError:
        return None
    if u.scheme.lower() not in ("http", "https") or not host:
        return None
    return u.scheme.lower(), _HOST_PREFIX.sub("", host), u.path, u.query


def source_key(url):
    """What makes two links the same source: the item id for a reel/video/Reddit thread ("ig_<code>",
    "yt_<video id>", "rd_<post id>", whatever the link's form), else (host, path without trailing slashes, query):
    scheme, www./m. and the fragment don't count. None if it is no http(s) url."""
    parts = _split(url)
    if parts is None:
        return None
    _, host, path, query = parts
    m = re.fullmatch(r"/[A-Za-z0-9._]+/(?:reels?|p|tv)/([A-Za-z0-9_-]+)/?", path) if host == "instagram.com" else None
    if m:  # instagram.com/<user>/reel/<code>/: the same reel as /reel/<code>/
        return "ig_" + m.group(1)
    if host in ("instagram.com", "youtube.com", "youtu.be"):
        vid = creators.item_id_for_url(url)
        if vid:
            return vid
    if host == "reddit.com" or host.endswith(".reddit.com") or host == "redd.it":
        m = re.search(r"/comments/([a-z0-9]+)", path, re.I) or (
            re.fullmatch(r"/([a-z0-9]+)/?", path, re.I) if host == "redd.it" else None)
        if m:
            return "rd_" + m.group(1).lower()
    return host, path.rstrip("/"), query


def _ig_profile(host, path):
    """The username of an instagram.com profile link (/<user>/, /<user>/reels/, /<user>/tagged/), else None."""
    if host != "instagram.com":
        return None
    segs = [s for s in path.split("/") if s]
    if not segs or segs[0].lower() in IG_NOT_USERS or (len(segs) > 1 and segs[1].lower() not in ("reels", "tagged")):
        return None
    user = segs[0].lower()
    return user if IG_USER_RE.fullmatch(user) else None


def _ig_reel_owner(host, path):
    """The username in an instagram.com/<user>/(reel|p|tv)/<code>/ link, else None."""
    m = re.fullmatch(r"/([A-Za-z0-9._]+)/(?:reels?|p|tv)/[A-Za-z0-9_-]+/?", path) if host == "instagram.com" else None
    return m.group(1).lower() if m and m.group(1).lower() not in IG_NOT_USERS else None


def _yt_channel(host, path):
    """("channel", "UC...") | ("handle", "@name") of a youtube.com channel link, else None."""
    if host != "youtube.com":
        return None
    m = re.match(r"^/channel/([^/?#]+)", path)
    if m:
        return ("channel", m.group(1)) if CHANNEL_RE.fullmatch(m.group(1)) else None
    m = re.match(r"^/(@[^/?#]+)", path)
    if m and HANDLE_RE.fullmatch(urllib.parse.unquote(m.group(1))):
        return "handle", urllib.parse.unquote(m.group(1)).lower()
    return None


def _host_in(host, domains):
    return any(host == d or host.endswith("." + d) for d in domains)


# ---------- entries ----------
def _unquote(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        v = v[1:-1].strip()
    return v


def url_entry(url, site_ok=False):
    """An exact-source entry for this http(s) url (no account or channel reading). A site's home page is refused
    (that is what domain: is for) unless `site_ok` (a takedown blocks the exact links a tip cited). Raises ValueError."""
    url = url.strip() if isinstance(url, str) else ""
    parts = _split(url)
    if parts is None or source_key(url) is None:
        raise ValueError("not an http(s) url")
    if not site_ok and parts[2].strip("/") == "" and not parts[3]:
        raise ValueError(f"a whole site: use domain:{parts[1]}")
    return {"kind": "url", "value": url}


def parse_entry(text):
    """One --optout argument → an entry {kind, value[, channel_id, name, resolve]} ("resolve": a YouTube @handle or
    channel id whose channel id + name are still to be looked up, see resolve_channel). Raises ValueError."""
    s = text.strip() if isinstance(text, str) else ""
    if not s:
        raise ValueError("empty entry")
    m = re.match(r"^(instagram|youtube|domain|url):(?!//)(.*)$", s, re.I | re.S)
    if m:
        kind, v = m.group(1).lower(), _unquote(m.group(2))
        if kind == "url":
            return _reddit_ok(url_entry(v))
        if kind == "domain":
            parts = _split(v) if "://" in v else None
            host = parts[1] if parts else _HOST_PREFIX.sub("", v.lower().strip("/"))
            if not DOMAIN_RE.fullmatch(host):
                raise ValueError(f"not a domain: {v!r}")
            return {"kind": "domain", "value": host}
        if _split(v):
            entry = parse_entry(v)
            if entry["kind"] != kind:
                raise ValueError(f"not a {kind} account or channel link: {v}")
            return entry
        if kind == "instagram":
            user = v.lstrip("@").lower()
            if not IG_USER_RE.fullmatch(user):
                raise ValueError(f"not an Instagram username: {v!r}")
            return {"kind": "instagram", "value": user}
        if CHANNEL_RE.fullmatch(v):
            return {"kind": "youtube", "value": v, "channel_id": v, "resolve": True}
        if v.startswith("@"):
            if not HANDLE_RE.fullmatch(v):
                raise ValueError(f"not a YouTube handle: {v!r}")
            return {"kind": "youtube", "value": v.lower(), "resolve": True}
        name = " ".join(v.split())
        if not name or len(name) > NAME_MAX:
            raise ValueError(f"not a YouTube channel name: {v!r}")
        return {"kind": "youtube", "value": name, "name": name}
    parts = _split(s)
    if parts is None:
        raise ValueError("not instagram:/youtube:/domain:/url: or an http(s) url")
    _, host, path, _ = parts
    user = _ig_profile(host, path)
    if user:
        return {"kind": "instagram", "value": user}
    chan = _yt_channel(host, path)
    if chan and chan[0] == "channel":
        return {"kind": "youtube", "value": chan[1], "channel_id": chan[1], "resolve": True}
    if chan:
        return {"kind": "youtube", "value": chan[1], "resolve": True}
    if host == "youtube.com" and re.match(r"^/(?:c|user)/", path):
        raise ValueError("use the channel's youtube.com/@handle or youtube.com/channel/UC… link")
    return _reddit_ok(url_entry(s))


def _reddit_ok(entry):
    """Reddit is opted out by thread only (no authors are collected): any other Reddit link would block nothing."""
    parts = _split(entry["value"])
    host = parts[1] if parts else ""
    if (host == "reddit.com" or host.endswith(".reddit.com") or host == "redd.it") and \
            not str(source_key(entry["value"])).startswith("rd_"):
        if re.match(r"^/r/[^/]+/s/", parts[2]):
            raise ValueError("a Reddit share link: open it and use the thread's /comments/ link")
        raise ValueError("only a Reddit thread (/comments/…) link can be opted out")
    return entry


def resolve_channel(value):
    """A YouTube "@handle" or "UC..." channel id → (channel_id, channel name or None) via a yt-dlp listing of its
    videos tab, or of its shorts tab when that fails (a Shorts-only channel has no videos tab). Raises
    youtube_text.Failed."""
    try:
        out = youtube_text._ytdlp(resolve_argv(value)[1:], 120)
    except youtube_text.Failed:
        out = youtube_text._ytdlp(resolve_argv(value, "shorts")[1:], 120)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as e:
        raise youtube_text.Failed(f"yt-dlp answer not JSON: {e}")
    data = data if isinstance(data, dict) else {}
    cid = next((c for c in (data.get("channel_id"), data.get("id")) if isinstance(c, str) and CHANNEL_RE.fullmatch(c)),
               None)
    name = next((n.strip() for n in (data.get("channel"), data.get("uploader")) if isinstance(n, str) and n.strip()),
                None)
    if not cid:
        raise youtube_text.Failed(f"no channel id for {value}")
    if CHANNEL_RE.fullmatch(value) and cid != value:
        raise youtube_text.Failed(f"yt-dlp answered for another channel ({cid})")
    return cid, name


def resolve_argv(value, tab="videos"):
    """The yt-dlp call that looks a channel up (one tab, one entry listed)."""
    path = value if value.startswith("@") else "channel/" + value
    return [youtube_text.YTDLP, "--flat-playlist", "--playlist-end", "1", "-J", "--socket-timeout", "30",
            f"https://www.youtube.com/{path}/{tab}"]


def identity(entry):
    """Two entries with the same identity are duplicates."""
    if entry["kind"] == "youtube":
        if entry.get("channel_id"):
            return "youtube", "id", entry["channel_id"]
        return "youtube", "name", entry["value"].casefold()
    if entry["kind"] == "url":
        return "url", source_key(entry["value"])
    return entry["kind"], entry["value"]


# ---------- file ----------
def _check(e):
    """A stored entry as written by save(); anything else raises ValueError."""
    if not isinstance(e, dict) or e.get("kind") not in KINDS or not isinstance(e.get("value"), str) or not e["value"]:
        raise ValueError(f"bad entry {str(e)[:120]}")
    for k in ("channel_id", "name", "user_id", "added"):
        if k in e and not isinstance(e[k], str):
            raise ValueError(f"bad {k} in {str(e)[:120]}")
    kind, v = e["kind"], e["value"]
    ok = {"instagram": lambda: IG_USER_RE.fullmatch(v),
          "domain": lambda: DOMAIN_RE.fullmatch(v),
          "url": lambda: source_key(v) is not None,
          "youtube": lambda: v.strip() and (not e.get("channel_id") or CHANNEL_RE.fullmatch(e["channel_id"]))}[kind]()
    if not ok:
        raise ValueError(f"bad {kind} entry {str(e)[:120]}")


def load(path):
    """The opt-out list. Missing file → empty. A corrupt or invalid file raises ValueError (never overwritten)."""
    path = Path(path)
    if not path.exists():
        return empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"{path}: not JSON ({e})")
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValueError(f"{path}: no entries list")
    for e in data["entries"]:
        _check(e)
    return {"entries": data["entries"]}


def save(path, data):
    """Atomic write: temp file in the same dir, fsync, os.replace."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"entries": data["entries"]}, f, ensure_ascii=False, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def add(data, entries, added):
    """`entries` not already in `data` (by identity, nor twice among themselves) → (new data, the added ones).
    Pure: `data` is not changed."""
    seen = {identity(e) for e in data["entries"]}
    fresh = []
    for e in entries:
        e = {k: v for k, v in e.items() if k != "resolve" and v is not None}
        if identity(e) in seen:
            continue
        seen.add(identity(e))
        fresh.append({**e, "added": added})
    return {"entries": list(data["entries"]) + fresh}, fresh


# ---------- matching ----------
def rules(data):
    keys, domains, ig_users, ig_ids, yt_ids, yt_names, yt_handles = (set() for _ in range(7))
    for e in data["entries"]:
        kind, v = e["kind"], e["value"]
        if kind == "url":
            keys.add(source_key(v))
        elif kind == "domain":
            domains.add(v)
        elif kind == "instagram":
            ig_users.add(v.casefold())
            if e.get("user_id"):
                ig_ids.add(e["user_id"])
        else:
            if e.get("channel_id"):
                yt_ids.add(e["channel_id"])
            if e.get("name"):
                yt_names.add(e["name"].casefold())
            if v.startswith("@"):
                yt_handles.add(v.casefold())
            elif CHANNEL_RE.fullmatch(v):  # a hand-written channel entry may lack "channel_id"
                yt_ids.add(v)
            else:
                yt_names.add(v.casefold())
    keys.discard(None)
    return Rules(keys, domains, ig_users, ig_ids, yt_ids, yt_names, yt_handles)


def any_rules(r):
    return any(r)


def url_matches(r, url):
    """`url` is opted out: that exact source, a blocked domain, or the profile/channel link of a blocked account."""
    parts = _split(url)
    if parts is None:
        return False
    _, host, path, _ = parts
    if source_key(url) in r.keys or _host_in(host, r.domains):
        return True
    user, chan = _ig_profile(host, path) or _ig_reel_owner(host, path), _yt_channel(host, path)
    return bool((user and user in r.ig_users) or (chan and chan[1] in (r.yt_ids if chan[0] == "channel" else r.yt_handles)))


def name_matches(r, name):
    """A source name in the pipeline's own shapes: "Instagram: @user", "YouTube: <channel>"."""
    if not isinstance(name, str):
        return False
    m = _IG_NAME.match(name)
    if m:
        return (m.group(1) or m.group(2)).casefold() in r.ig_users
    m = _YT_NAME.match(name)
    return bool(m) and m.group(1).casefold() in r.yt_names


def source_matches(r, source):
    """A stored tip source {name, url} is opted out."""
    return isinstance(source, dict) and (url_matches(r, source.get("url")) or name_matches(r, source.get("name")))


def item_matches(r, item):
    """A collected item (Reddit post, article, YouTube video, Instagram reel) is opted out."""
    if item.get("id") in r.keys or url_matches(r, item.get("url")) or name_matches(r, item.get("source")):
        return True
    if str(item.get("id", "")).startswith("ig_"):
        user, uid = item.get("username"), item.get("user_id")
        return bool((isinstance(user, str) and user.casefold() in r.ig_users) or (uid and str(uid) in r.ig_ids))
    if str(item.get("id", "")).startswith("yt_"):
        cid, chan = item.get("channel_id"), item.get("channel")
        return bool((cid and cid in r.yt_ids) or (isinstance(chan, str) and chan.casefold() in r.yt_names))
    return False


def filter_items(r, items):
    """→ (kept items, dropped items)."""
    kept, dropped = [], []
    for i in items:
        (dropped if item_matches(r, i) else kept).append(i)
    return kept, dropped


def creator_matches(r, k, a):
    """A creators.json watchlist entry (key "instagram:<user>" | "youtube:<channel id>") is opted out."""
    platform, ident = k.split(":", 1) if ":" in k else ("", k)
    a = a if isinstance(a, dict) else {}
    ids = {str(x) for x in (ident, a.get("id")) if x}
    handle = a.get("handle") if isinstance(a.get("handle"), str) else ""
    if platform == "instagram":
        return bool(ident.casefold() in r.ig_users or handle.casefold() in r.ig_users or ids & r.ig_ids)
    if platform == "youtube":
        return bool(ids & r.yt_ids or (handle and handle.casefold() in r.yt_names | r.yt_handles))
    return False


def prune_creators(r, watch):
    """Drop opted-out creators from the watchlist `watch` (mutated) → their keys."""
    gone = [k for k, a in watch["creators"].items() if creator_matches(r, k, a)]
    for k in gone:
        del watch["creators"][k]
    return gone


def enriched_from(r, tip):
    """The tip's steps_source (enrichment's cited page) is opted out."""
    return bool(tip.get("steps_source")) and source_matches(r, tip["steps_source"])


def prune(store, r, drop_ids=()):
    """Stored tips without opted-out content → (new store, removed tip ids, stripped count). A tip whose every source
    is opted out (or whose id is in `drop_ids`) is removed, and so is one whose steps_source (the page enrichment
    took its steps, and maybe its body, from) is opted out: nothing records which text came from that page. Other
    tips lose the matching sources (stripped = tips changed that way). Pure: `store` is not changed."""
    out = json.loads(json.dumps(store))
    kept, removed, stripped = [], [], 0
    for t in out["tips"]:
        sources = [s for s in t["sources"] if not source_matches(r, s)]
        enriched_from_out = enriched_from(r, t)
        if t["id"] in drop_ids or (t["sources"] and not sources) or enriched_from_out:  # no source ever: not ours
            removed.append(t["id"])
            continue
        stripped += len(sources) != len(t["sources"])
        t["sources"] = sources
        kept.append(t)
    out["tips"] = kept
    return out, removed, stripped
