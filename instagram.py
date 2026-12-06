"""Instagram reels as a tips source (stdlib only).

collect()    — candidate reels from watched accounts (userReels) + keyword searches, via the
               api-anything CLI (logged-in session of a dedicated IG account; read-only ops).
transcribe() — per reel: mediaInfo → video_versions[0].url → curl into a temp dir → ffmpeg → whisper-cli.
               The video only ever lives in that temp dir, which is always removed.
dm_reels()   — the reels DM_SENDER shares in the session account's 1:1 chat with them (directInbox → directThread →
               mediaInfo): curated, so the pipeline skips the age/likes/GTA 6/triage/cap filters for them.
The watchlist (which accounts get polled) lives in creators.py.
"""
import datetime as dt, json, math, os, re, subprocess, tempfile, time, urllib.parse
from pathlib import Path

API = "/opt/homebrew/bin/api-anything"
CURL = "/usr/bin/curl"
FFMPEG = "/opt/homebrew/bin/ffmpeg"
WHISPER = "/opt/homebrew/bin/whisper-cli"
MODEL = Path.home() / ".claude" / "instagram" / "models" / "ggml-small.en.bin"
CHROME_PROFILE = "Chrome/Default"  # Chrome profile holding the dedicated IG account login
LOGIN_NOTICE = "Instagram needs you — open the scraper.s Chrome profile, check instagram.com"

KEYWORDS = ["gta 6 tips", "gta 6 tricks", "gta 6 secrets", "gta 6 glitch", "gta vi guide"]
GAP = 2.0                 # seconds between api-anything calls (at least)
MAX_AGE = 14 * 86400      # reels older than this are skipped
MIN_LIKES = 1000          # engagement floor for accounts we don't watch
TRANSCRIPT_LEN = 8000
CAPTION_LEN = 2500
STOP_CLASSES = {"auth", "blocked", "rate"}  # stop Instagram for this run
LOGIN_CLASSES = {"auth", "blocked"}         # ...and the session needs the user


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


class Stop(Exception):
    """api-anything said auth / blocked / rate: no more Instagram calls this run."""

    def __init__(self, cls, reason=""):
        super().__init__(f"{cls}: {reason}".strip(": "))
        self.cls = cls

    @property
    def login_needed(self):
        return self.cls in LOGIN_CLASSES


class CallError(Exception):
    """One api-anything call failed (anything that is not a Stop)."""


_run_state = {"relogin_tried": False}


def new_run(relogin=True):
    """Start of a pipeline run: the one session re-import per run is available again
    (relogin=False, e.g. a --no-llm dry run: never touch the stored session)."""
    _run_state["relogin_tried"] = not relogin


def relogin():
    """Re-import the IG session from its Chrome profile (no typing, no password). True on exit 0."""
    argv = [API, "login", "instagram", "--profile", CHROME_PROFILE]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=180)
    except (OSError, subprocess.SubprocessError) as e:
        log(f"instagram: session re-import failed: {e}")
        return False
    log(f"instagram: session re-import exit {r.returncode}: {(r.stdout or r.stderr or '').strip()[-200:]}")
    return r.returncode == 0


def call(op, **args):
    """`api-anything call instagram <op> k=v ...` → its `data`. Raises Stop / CallError.
    The first auth/blocked answer of a run re-imports the session once and retries the call once."""
    try:
        return _call(op, **args)
    except Stop as e:
        if not e.login_needed or _run_state["relogin_tried"]:
            raise
        _run_state["relogin_tried"] = True
        log(f"instagram {op}: {e}; re-importing the session and retrying once")
        relogin()
        time.sleep(GAP)
        return _call(op, **args)


def _call(op, **args):
    argv = [API, "call", "instagram", op] + [f"{k}={v}" for k, v in args.items()]
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=180, errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        raise CallError(f"{op}: {e}")
    out = None
    for line in reversed((r.stdout or "").strip().splitlines()):  # one JSON line; tolerate noise before it
        try:
            out = json.loads(line)
            break
        except json.JSONDecodeError:
            continue
    if not isinstance(out, dict):
        raise CallError(f"{op}: exit {r.returncode}, no JSON: {(r.stderr or r.stdout or '').strip()[-200:]}")
    cls = str(out.get("class") or "").lower()
    if cls in STOP_CLASSES:
        raise Stop(cls, str(out.get("reason") or "")[:200])
    if out.get("ok") is not True:
        raise CallError(f"{op}: {cls or 'error'} {str(out.get('reason') or '')[:200]}")
    return out.get("data")


def rows(data):
    """`data` as a list of dicts: a list (nested lists flattened) or {columns, rows}."""
    if isinstance(data, dict):
        if isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
            cols = data["columns"]
            return [dict(zip(cols, r)) for r in data["rows"] if isinstance(r, list)]
        return [data]
    out, stack = [], [data] if isinstance(data, list) else []
    while stack:
        n = stack.pop(0)
        if isinstance(n, dict):
            out.append(n)
        elif isinstance(n, list):
            stack[:0] = n
    return out


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):  # int(float("inf")) overflows
        return None


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None  # "Infinity"/"NaN" parse as floats: unknown


def _item(r, username, user_id, watched, query):
    code = str(r.get("code") or "")
    caption = r.get("caption") if isinstance(r.get("caption"), str) else ""
    first = next((ln.strip() for ln in caption.splitlines() if ln.strip()), "")
    return {"id": "ig_" + code, "platform": "instagram", "source": f"Instagram: @{username}",
            "title": first[:120] or f"Instagram reel by @{username}",
            "text": caption[:CAPTION_LEN], "url": f"https://www.instagram.com/reel/{code}/",
            "score": _int(r.get("like_count")), "comments": _int(r.get("comment_count")),
            "plays": _int(r.get("play_count")),
            "username": username, "user_id": str(user_id) if user_id not in (None, "") else None,
            "watched": watched, "query": query, "posted": _int(r.get("taken_at")),
            "duration": _num(r.get("video_duration"))}


def _is_video(r):
    # userReels rows carry no media_type: everything on a reels tab is a reel.
    if "media_type" not in r and "product_type" not in r:
        return True
    return str(r.get("media_type")) == "2" or r.get("product_type") == "clips"


def collect(seen_ids, accounts, now, relevant, sleep=None):
    """Candidate reels (no download) → (items, polled). `accounts` is the watchlist's
    {username: entry}; only "watching" ones are polled, and `polled` names those whose userReels
    call answered. `relevant(caption)` filters non-watched reels (GTA 6 only). Ranked watched
    first, then likes. Raises Stop when Instagram wants a login / throttles."""
    sleep = sleep or time.sleep
    watching = {u: a for u, a in accounts.items()
                if isinstance(a, dict) and a.get("status") == "watching" and a.get("user_id")}
    calls = [("userReels", {"user_id": a["user_id"]}, u) for u, a in watching.items()]
    calls += [("keywordSearch", {"q": q}, None) for q in KEYWORDS]  # each reel records its query, or "watch"
    found, polled = {}, set()
    for n, (op, args, user) in enumerate(calls):
        if n:
            sleep(GAP)
        try:
            data = call(op, **args)
        except CallError as e:
            log(f"instagram {op} {args}: {e}")
            continue
        if user:
            polled.add(user)
        kept = 0
        for r in rows(data):
            username = user or str(r.get("username") or "")
            code = str(r.get("code") or "")
            if not username or not re.fullmatch(r"[A-Za-z0-9_-]+", code) or not _is_video(r):
                continue
            taken = _int(r.get("taken_at"))
            if taken is None or now - taken > MAX_AGE:
                continue
            watched = username in watching
            caption = r.get("caption") if isinstance(r.get("caption"), str) else ""
            likes = _int(r.get("like_count")) or 0
            if not watched and (not relevant(caption) or likes < MIN_LIKES):
                continue
            if "ig_" + code in seen_ids:
                continue
            uid = watching[username]["user_id"] if watched else r.get("user_id")
            item = _item(r, username, uid, watched, "watch" if user else args["q"])
            prev = found.get(code)
            if prev:  # same reel from a search and a watched account: keep what each knows
                item = {**item, **{k: v for k, v in prev.items() if v is not None}}
                item["watched"] = prev["watched"] or watched
            found[code] = item
            kept += 1
        log(f"instagram {op} {list(args.values())[0]}: {kept} candidates")
    out = sorted(found.values(), key=lambda i: (not i["watched"], -(i["score"] or 0)))
    log(f"instagram: {len(out)} candidate reels")
    return out, polled


def _video_url(data, code):
    """mediaInfo answers with a clips feed: [{node: {media: {code, video_versions: [{url}, ...]}}, cursor}, ...],
    normally led by the requested reel. Only the edge whose code matches counts."""
    for r in rows(data):
        node = r.get("node")
        media = node.get("media") if isinstance(node, dict) else None
        if not isinstance(media, dict) or media.get("code") != code:
            continue
        versions = media.get("video_versions")
        first = versions[0] if isinstance(versions, list) and versions else None
        url = first.get("url") if isinstance(first, dict) else None
        return url if isinstance(url, str) and url.startswith("https://") else None
    return None


def _run(argv, timeout):
    r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, errors="replace")
    if r.returncode != 0:
        raise CallError(f"{Path(argv[0]).name} exit {r.returncode}: {(r.stderr or '').strip()[-200:]}")
    return r.stdout or ""


def whisper(wav):
    """16 kHz mono wav → whisper-cli text (raw stdout). Raises CallError / OSError / SubprocessError."""
    return _run([WHISPER, "-m", str(MODEL), "-nt", "-np", "-f", wav], 600)


def transcribe(items, sleep=None):
    """Download + transcribe each reel; returns (done, stop, failed). `done` are the items that now
    carry "transcript"; a failed reel is left out (so it is not marked seen) and its id listed in `failed`.
    On a Stop the remaining reels are skipped and `stop` is that Stop, else None. Videos never
    outlive their temp dir."""
    sleep = sleep or time.sleep
    done, failed = [], []
    for n, item in enumerate(items):
        code = item["id"][len("ig_"):]
        sleep(GAP)
        try:
            with tempfile.TemporaryDirectory(prefix="gta6-ig-") as tmp:
                url = _video_url(call("mediaInfo", code=code), code)
                if not url:
                    raise CallError("mediaInfo: no video url for this reel")
                video, wav = os.path.join(tmp, "reel.mp4"), os.path.join(tmp, "reel.wav")
                _run([CURL, "-sSfL", "--max-time", "90", "-o", video, url], 120)
                _run([FFMPEG, "-nostdin", "-loglevel", "error", "-y", "-i", video,
                      "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav], 180)
                text = whisper(wav)
        except Stop as e:
            log(f"instagram: stopped at reel {code} ({e}); {len(items) - n} left for next run")
            return done, e, failed
        except (CallError, OSError, subprocess.SubprocessError) as e:
            log(f"instagram reel {code} failed, retry next run: {e}")
            failed.append(item["id"])
            continue
        done.append({**item, "transcript": " ".join(text.split())[:TRANSCRIPT_LEN]})
    log(f"instagram: {len(done)}/{len(items)} reels transcribed")
    return done, None, failed


DM_SENDER = "curator_account"  # reels this account shares by DM with the session's account are curated tips
DM_QUERY = "dm:" + DM_SENDER
DM_MAX = 20                  # DM reels taken per run (oldest first, so a backlog drains in order)
DM_LINK_RE = re.compile(r"^(?:/[A-Za-z0-9._]+)?/(?:reels?|p|tv)/(?!audio(?:/|$))([A-Za-z0-9_-]+)")


def _dm_code(url):
    """A shared instagram.com /reel/ /reels/ /p/ /tv/ link → its code, else None."""
    if not isinstance(url, str):
        return None
    try:
        u = urllib.parse.urlsplit(url.strip())
        host = re.sub(r"^(?:www|m)\.", "", (u.hostname or "").lower())
    except ValueError:
        return None
    m = DM_LINK_RE.match(u.path) if host == "instagram.com" and u.scheme.lower() in ("http", "https") else None
    return m.group(1) if m else None


def media(code):
    """The mediaInfo media dict of reel `code`, or None (mediaInfo answers with a clips feed). Raises Stop / CallError."""
    for r in rows(call("mediaInfo", code=code)):
        m = r.get("node", {}).get("media") if isinstance(r.get("node"), dict) else None
        if isinstance(m, dict) and m.get("code") == code:
            return m
    return None


def media_item(m, username, query):
    """A mediaInfo media dict → a reel item credited to its owner (`username` when the media names none)."""
    owner = m.get("user") if isinstance(m.get("user"), dict) else {}
    cap = m.get("caption")
    row = {**m, "caption": cap.get("text") if isinstance(cap, dict) else cap}
    return _item(row, str(owner.get("username") or username), owner.get("pk") or owner.get("id"), False, query)


def dm_reels(seen_ids, fetch=True, keep=None, sleep=None):
    """The reels DM_SENDER shared in the session account's 1:1 chat with them → (items, shared): items are the
    not-seen ones (no download), oldest first, at most DM_MAX; shared is every shared reel's id. Only that sender's own messages count (not ours, not other chats or groups).
    `keep(item)` False drops a reel before its mediaInfo call (opt-outs; it takes no slot). fetch=False (a dry
    run): no mediaInfo, the items carry only what the DM says. Raises Stop; any other failure is logged and
    gives fewer (or no) reels; a reel whose mediaInfo fails is returned as the DM tells it (transcribe then fails
    it into the failure budget, so a deleted reel is given up after FAIL_LIMIT runs, not retried forever)."""
    sleep = sleep or time.sleep
    sleep(GAP)  # the run's earlier Instagram calls came just before
    try:
        inbox = rows(call("directInbox"))
    except CallError as e:
        log(f"instagram dm: directInbox failed: {e}")
        return [], set()
    thread = next((t for t in inbox if t.get("usernames") == [DM_SENDER] and t.get("thread_key")
                   and str(t.get("is_group")).lower() not in ("true", "1")), None)
    if thread is None:
        log(f"instagram dm: no chat with @{DM_SENDER}")
        return [], set()
    ids = thread.get("user_fbids")
    fbids = {str(x) for x in (ids if isinstance(ids, list) else [ids]) if x not in (None, "")}
    if not fbids:  # no sender to match: every share would be skipped without a word
        log(f"instagram dm: the chat with @{DM_SENDER} lists no user_fbids; no shares taken")
        return [], set()
    sleep(GAP)
    try:
        msgs = rows(call("directThread", thread_key=thread["thread_key"]))
    except CallError as e:
        log(f"instagram dm: directThread failed: {e}")
        return [], set()
    shared, todo = {}, []  # code -> creator username, oldest share first
    for m in sorted(msgs, key=lambda m: _int(m.get("timestamp_ms")) or 0):
        code = _dm_code(m.get("target_url"))
        if code is None or str(m.get("sender_fbid")) not in fbids or code in shared:
            continue
        shared[code] = str(m.get("shared_from") or "") or "instagram"
        if "ig_" + code not in seen_ids:
            todo.append(code)
    items, tried = [], 0
    for code in todo:
        if tried >= DM_MAX:
            break
        item = _item({"code": code}, shared[code], None, False, DM_QUERY)
        if keep and not keep(item):
            log(f"instagram dm reel {code}: opted out ({item['source']}); skipped")
            continue
        tried += 1
        if fetch:
            sleep(GAP)
            try:
                m = media(code)
                if m is None:
                    raise CallError("mediaInfo: reel not found")
                item = media_item(m, shared[code], DM_QUERY)
            except CallError as e:  # taken as the DM tells it: transcribe's failure budget gives it up in time
                log(f"instagram dm reel {code}: lookup failed ({e}); taken from the DM")
        items.append(item)
    log(f"instagram dm @{DM_SENDER}: {len(items)} new reels (of {len(shared)} shared)")
    return items, {"ig_" + c for c in shared}

