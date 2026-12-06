"""YouTube videos and Shorts as a tips source (stdlib only).

search_items()   — video + Short candidates from a search page's ytInitialData (videoRenderer and the newer
                   lockupViewModel layouts, plus shortsLockupViewModel Shorts).
channel_items()  — a watched channel's recent uploads (/videos or /shorts tab) via `yt-dlp --flat-playlist`.
transcribe()     — per video: English captions via yt-dlp (manual en/en-US/en-GB before auto en-orig/en,
                   json3 → plain text), Shorts first. No captions, or a caption HTTP 429 → audio to a temp
                   dir → whisper (as for Instagram); RATE_LIMIT_STOP caption 429s in a row → no more caption
                   requests this run, audio + whisper for the rest. Long videos get at most WHISPER_CAP whisper
                   runs per run and none over 20 min. Temp dirs are always removed. GAP seconds between
                   videos; an HTTP 429 on the audio download defers the video (retried next run, no failure
                   strike) and RATE_LIMIT_STOP of those in a row defer the rest without asking.
"""
import datetime as dt, json, os, re, subprocess, tempfile, time
from pathlib import Path

import instagram

YTDLP = "/opt/homebrew/bin/yt-dlp"
SUB_LANGS = "en,en-US,en-GB,en-orig"
MANUAL = ("en", "en-US", "en-GB")   # manual captions, best first
AUTO = ("en-orig", "en")            # auto captions: the original-language track first
TRANSCRIPT_LEN = 20000
WHISPER_CAP = 3                     # whisper runs for long videos per run (Shorts are not counted)
WHISPER_MAX_S = 20 * 60             # no whisper for videos longer than this
GAP = 5                             # seconds between videos (YouTube answers a burst with HTTP 429)
RATE_LIMIT_STOP = 2                 # this many 429s in a row: defer every remaining video, no more requests
RATE_LIMIT_RE = re.compile(r"^ERROR:.*(?:HTTP Error 429|Too Many Requests)", re.I | re.M)  # a WARNING is not it
LIST_END = 10                       # uploads listed per watched channel tab
MAX_AGE = 14 * 86400

UNITS = {"second": 1, "sec": 1, "s": 1, "minute": 60, "min": 60, "m": 60, "hour": 3600, "hr": 3600, "h": 3600,
         "day": 86400, "d": 86400, "week": 7 * 86400, "wk": 7 * 86400, "w": 7 * 86400,
         "month": 30 * 86400, "mo": 30 * 86400, "year": 365 * 86400, "yr": 365 * 86400, "y": 365 * 86400}
AGE_RE = re.compile(r"(\d+)\s*(" + "|".join(sorted(UNITS, key=len, reverse=True)) + r")s?\s+ago\b", re.I)
VIEWS_RE = re.compile(r"([\d][\d,.]*)\s*(K|M|B|thousand|million|billion)?\b", re.I)
MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
CLOCK_RE = re.compile(r"^\d{1,2}(?::\d{2}){1,2}$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


class Failed(Exception):
    """One yt-dlp step failed for this video / listing."""


class RateLimited(Failed):
    """yt-dlp failed with HTTP 429 (Too Many Requests): YouTube is throttling us, not a fault of this video."""


# ---------- parsing helpers ----------
def parse_views(text):
    """"12,345 views" / "1.2K views" / "74 thousand views" / "4K" → int; missing or "No views" → 0."""
    m = VIEWS_RE.search(text or "")
    if not m:
        return 0
    num = m.group(1).replace(",", "")
    try:
        n = float(num)
    except ValueError:
        return 0
    return int(round(n * MULT.get((m.group(2) or "").lower(), 1)))


def parse_age(text):
    """"3h ago" / "2 days ago" / "Streamed 1 week ago" → seconds, else None."""
    m = AGE_RE.search(text or "")
    return int(m.group(1)) * UNITS[m.group(2).lower()] if m else None


def parse_clock(text):
    """"8:03" / "1:02:03" → seconds, else None."""
    if not CLOCK_RE.match((text or "").strip()):
        return None
    secs = 0
    for part in text.strip().split(":"):
        secs = secs * 60 + int(part)
    return secs


def _runs(node):
    if not isinstance(node, dict):
        return ""
    if "simpleText" in node:
        return str(node["simpleText"])
    if "content" in node:
        return str(node["content"])
    return "".join(str(r.get("text", "")) for r in node.get("runs", []) if isinstance(r, dict))


def _find(node, key):
    """First value of `key` anywhere under `node` (depth-first), else None."""
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            if key in n:
                return n[key]
            stack.extend(reversed(list(n.values())))
        elif isinstance(n, list):
            stack.extend(reversed(n))
    return None


def _item(vid, short, title, channel, channel_id, views, age_text, duration, text, query, now, watched=False):
    vid = vid if isinstance(vid, str) else ""  # no id: the caller's id check drops the item
    age = parse_age(age_text)
    return {"id": "yt_" + vid, "platform": "youtube_short" if short else "youtube",
            "source": "YouTube: " + channel if channel else "YouTube", "title": title,
            "views": views, "age": age_text or None, "text": (text or "")[:300],
            "url": f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}",
            "channel": channel or None, "channel_id": channel_id or None, "watched": watched, "query": query,
            "posted": now - age if age is not None else None, "duration": duration}


def _video_renderer(v, query, now):
    vid = v.get("videoId")
    url = str(_find(v.get("navigationEndpoint"), "url") or "")
    owner = v.get("ownerText") or v.get("longBylineText") or {}
    snippet = "".join(_runs(s.get("snippetText")) for s in v.get("detailedMetadataSnippets", []) if isinstance(s, dict))
    return _item(vid, url.startswith("/shorts/"), _runs(v.get("title")), _runs(owner), _find(owner, "browseId"),
                 parse_views(_runs(v.get("viewCountText"))), _runs(v.get("publishedTimeText")),
                 parse_clock(_runs(v.get("lengthText"))), snippet, query, now)


def _lockup(v, query, now):
    """The newer search layout: lockupViewModel{contentId, metadata.lockupMetadataViewModel{title, metadataRows}}."""
    meta = (v.get("metadata") or {}).get("lockupMetadataViewModel") or {}
    channel = channel_id = age = desc = ""
    views = 0
    for row in _find(meta, "metadataRows") or []:
        if not isinstance(row, dict):
            continue
        kind = str((row.get("lockupContentMetadataRowExtension") or {}).get("contentType") or "")
        for part in row.get("metadataParts") or []:
            if not isinstance(part, dict):
                continue
            text = _runs(part.get("text")) or _runs((part.get("avatarStack") or {}).get("avatarStackViewModel", {})
                                                    .get("text"))
            label = str(part.get("accessibilityLabel") or "")
            if kind.endswith("DESCRIPTION"):
                desc = desc or text
            elif _find(part, "browseId") and not channel_id:
                channel, channel_id = text, _find(part, "browseId")
            elif re.search(r"\bviews?$", label.strip(), re.I) or re.fullmatch(r"\S+ views?", text.strip(), re.I):
                views = parse_views(label or text)
            elif not age and parse_age(label or text) is not None:
                age = text or label
    duration = None
    for badge in _all(v.get("contentImage"), "thumbnailBadgeViewModel"):
        duration = duration or parse_clock(str(badge.get("text") or ""))
    short = any(str(c.get("url") or "").startswith("/shorts/") for c in _all(v, "webCommandMetadata"))
    return _item(v.get("contentId"), short, _runs(meta.get("title")), channel, channel_id, views, age, duration,
                 desc, query, now)


def _short(v, query, now):
    vid = _find(v.get("onTap"), "videoId") or str(v.get("entityId") or "").replace("shorts-shelf-item-", "", 1)
    over = v.get("overlayMetadata") or {}
    return _item(vid, True, _runs(over.get("primaryText")), "", "", parse_views(_runs(over.get("secondaryText"))),
                 "", None, "", query, now)


def _all(node, key):
    out, stack = [], [node]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            if isinstance(n.get(key), dict):
                out.append(n[key])
            stack.extend(n.values())
        elif isinstance(n, list):
            stack.extend(n)
    return out


def search_items(data, query, now, relevant):
    """ytInitialData of a search page → {item id: item} for videos and Shorts whose title passes `relevant`."""
    found, stack = {}, [data]
    while stack:
        n = stack.pop()
        if isinstance(n, dict):
            item = None
            try:  # one odd node (a null where a dict is expected) only loses that item, not the page
                if isinstance(n.get("videoRenderer"), dict):
                    item = _video_renderer(n["videoRenderer"], query, now)
                elif isinstance(n.get("lockupViewModel"), dict) and \
                        n["lockupViewModel"].get("contentType") == "LOCKUP_CONTENT_TYPE_VIDEO":
                    item = _lockup(n["lockupViewModel"], query, now)
                elif isinstance(n.get("shortsLockupViewModel"), dict):
                    item = _short(n["shortsLockupViewModel"], query, now)
                else:
                    stack.extend(n.values())
            except (AttributeError, TypeError, ValueError) as e:
                log(f"youtube search: skipped an unreadable result ({e})")
                continue
            if item and VIDEO_ID_RE.match(item["id"][3:]) and item["title"] and relevant(item["title"]):
                found.setdefault(item["id"], item)
        elif isinstance(n, list):
            stack.extend(n)
    return found


# ---------- yt-dlp ----------
def _ytdlp(args, timeout):
    try:
        r = subprocess.run([YTDLP] + args, capture_output=True, text=True, timeout=timeout, errors="replace")
    except (OSError, subprocess.SubprocessError) as e:
        raise Failed(f"yt-dlp: {e}")
    if r.returncode != 0:  # a 429 ERROR line anywhere in stderr: later lines can push it out of the tail
        raise (RateLimited if RATE_LIMIT_RE.search(r.stderr or "") else Failed)(
            f"yt-dlp exit {r.returncode}: {(r.stderr or '').strip()[-200:]}")
    return r.stdout or ""


def channel_items(channel_id, channel, tab, now, relevant):
    """Latest LIST_END uploads of a watched channel's "videos" or "shorts" tab → items (title passes `relevant`,
    not older than 14 days when the date is known: the shorts tab gives none). Raises Failed."""
    out = _ytdlp(["--flat-playlist", "--playlist-end", str(LIST_END), "-J", "--socket-timeout", "30",
                  "--extractor-args", "youtubetab:approximate_date",
                  f"https://www.youtube.com/channel/{channel_id}/{tab}"], 120)
    try:
        data = json.loads(out)
    except json.JSONDecodeError as e:
        raise Failed(f"yt-dlp listing not JSON: {e}")
    name = (data.get("channel") or channel or "") if isinstance(data, dict) else channel
    items = []
    for e in (data.get("entries") or []) if isinstance(data, dict) else []:
        if not isinstance(e, dict) or not VIDEO_ID_RE.match(str(e.get("id") or "")):
            continue
        title, ts = str(e.get("title") or ""), e.get("timestamp")
        if not title or not relevant(title):
            continue
        if isinstance(ts, (int, float)) and now - ts > MAX_AGE:
            continue
        dur = e.get("duration")
        it = _item(e["id"], tab == "shorts", title, name, channel_id,
                   int(e["view_count"]) if isinstance(e.get("view_count"), (int, float)) else 0, "",
                   int(dur) if isinstance(dur, (int, float)) else None, "", "watch", now, watched=True)
        it["posted"] = int(ts) if isinstance(ts, (int, float)) else None
        items.append(it)
    return items


def json3_text(data, limit=TRANSCRIPT_LEN):
    """json3 captions → one line of plain text (segments joined, whitespace collapsed), at most `limit` chars."""
    parts = []
    for ev in data.get("events") or [] if isinstance(data, dict) else []:
        for seg in (ev.get("segs") or []) if isinstance(ev, dict) else []:
            if isinstance(seg, dict) and isinstance(seg.get("utf8"), str):
                parts.append(seg["utf8"])
    return " ".join("".join(parts).split())[:limit]


def _captions(vid, url, tmp):
    """Fetch the captions + info json into `tmp` → (text or "", info dict). A non-zero exit (e.g. a 429 on one
    of the caption tracks) still counts when a caption track was written, even with no info json (yt-dlp writes
    the tracks first; the info is then {}); with none, it raises Failed."""
    try:
        _ytdlp(["--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", SUB_LANGS,
                "--sub-format", "json3", "--write-info-json", "-o", os.path.join(tmp, "%(id)s"),
                "--no-playlist", "--socket-timeout", "30", url], 120)
        error = None
    except Failed as e:
        error = e
    try:
        info = json.loads(Path(tmp, vid + ".info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    info = info if isinstance(info, dict) else {}
    manual = info.get("subtitles") if isinstance(info.get("subtitles"), dict) else {}
    # yt-dlp names manual and auto tracks alike (<id>.en.json3); the info json says which is which.
    order = [lang for lang in MANUAL if lang in manual] + [lang for lang in AUTO + MANUAL if lang not in manual]
    for lang in dict.fromkeys(order):
        p = Path(tmp, f"{vid}.{lang}.json3")
        if p.exists():
            try:
                text = json3_text(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
            if text:
                if error:
                    log(f"youtube {vid}: yt-dlp reported {error}; using the captions it wrote")
                return text, info
    if error:  # no usable track: a failed download, not "this video has no captions"
        raise error
    return "", info


def _audio(vid, url, tmp, with_info=False):
    """Download the audio as a 16 kHz mono wav into `tmp` → (wav path, info dict). Without with_info the info is {}
    and no wav raises Failed. with_info (a video whose captions step gave no info): the same request writes the
    upload date / duration / channel at pre_process, before yt-dlp's match filter, and the filter downloads nothing
    for a live stream or anything not known to be at most WHISPER_MAX_S long; then the wav path is None."""
    # its own file: yt-dlp appends to it, and the captions step may have left <id>.info.json behind
    info_file = os.path.join(tmp, vid + ".audio.info.json")
    extra = ["--match-filter", f"duration <= {WHISPER_MAX_S} & !is_live", "--print-to-file",
             "pre_process:%(.{duration,timestamp,upload_date,channel,channel_id,is_live})j",
             info_file] if with_info else []
    _ytdlp(["-x", "--audio-format", "wav", "--postprocessor-args", "-ar 16000 -ac 1",
            "--ffmpeg-location", instagram.FFMPEG] + extra +
           ["-o", os.path.join(tmp, "%(id)s.%(ext)s"), "--no-playlist", "--socket-timeout", "30", url], 600)
    wav = os.path.join(tmp, vid + ".wav")
    if not with_info:
        if not os.path.exists(wav):
            raise Failed("yt-dlp wrote no wav")
        return wav, {}
    try:
        info = json.loads(Path(info_file).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        info = {}
    return (wav if os.path.exists(wav) else None), info if isinstance(info, dict) else {}


def _whisper_text(wav):
    text = " ".join(instagram.whisper(wav).split())
    if not text:
        raise Failed("whisper heard nothing")
    return text


def _duration(info, item):
    """Length in seconds from yt-dlp's info, else the item's own, else None."""
    d = info.get("duration")
    return d if isinstance(d, (int, float)) and not isinstance(d, bool) else item.get("duration")


def _too_old(vid, info, now):
    posted = upload_ts(info)
    if posted is not None and now - posted > MAX_AGE:
        log(f"youtube {vid}: uploaded {int((now - posted) // 86400)} days ago; skipped")
        return True
    return False


def _too_long(vid, duration, fallback=False):
    """Too long for whisper. After a caption 429 (`fallback`) the video may still have captions: deferred, so a
    later run can ask for them; otherwise it has none: skipped."""
    if isinstance(duration, (int, float)) and duration > WHISPER_MAX_S:
        log(f"youtube {vid}: needs whisper, {int(duration) // 60} min is too long for it; " +
            ("deferred (captions rate-limited, retried next run)" if fallback else "skipped"))
        return True
    return False


def upload_ts(info):
    """The upload time from yt-dlp's info json (timestamp, else upload_date YYYYMMDD), or None."""
    ts = info.get("timestamp")
    if isinstance(ts, (int, float)) and not isinstance(ts, bool):
        return ts
    try:
        return dt.datetime.strptime(str(info.get("upload_date")), "%Y%m%d").replace(
            tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def transcribe(items, whisper_cap=WHISPER_CAP, now=None, sleep=None):
    """Captions (or whisper) for each video, Shorts first (each group in input order), GAP seconds apart
    → (done, failed, skipped, deferred, limited).
    A caption request answered with HTTP 429 sends that video straight to audio + whisper (its audio request also
    writes the info json, so the age / length / cap rules still apply, and downloads nothing for a live stream or
    an unknown length: failed); after RATE_LIMIT_STOP caption 429s in a row
    no more captions are asked for this run and every remaining video goes the same way.
    done: items now carrying "transcript" (plus channel/duration from yt-dlp when they lacked them).
    failed: ids of videos where a step failed (dropped from the batch, not seen).
    skipped: ids that never will qualify (mark seen): older than 14 days by yt-dlp's upload date (undated
      Shorts from a watched channel's tab would otherwise come back once their seen entry expires), or
      needing whisper and too long for it.
    deferred: ids needing whisper once the whisper cap is used up (over cap: not seen), and ids too long for whisper
      reached only through a caption 429 (their captions are asked for again next run; not seen, no strike).
    limited: ids rate-limited by YouTube on the audio download — an HTTP 429 there, and after RATE_LIMIT_STOP of
      them in a row every remaining id, never requested (not seen, no strike; not proof that YouTube answered)."""
    now = now if now is not None else dt.datetime.now(dt.timezone.utc).timestamp()
    sleep = sleep or time.sleep
    items = [i for i in items if i.get("platform") == "youtube_short"] + \
            [i for i in items if i.get("platform") != "youtube_short"]
    done, failed, skipped, deferred, limited = [], [], [], [], []
    whispered = streak = caption_streak = 0
    skip_captions = False
    via = {"captions": 0, "whisper": 0, "whisper after 429": 0}
    for n, item in enumerate(items):
        vid, short = item["id"][3:], item.get("platform") == "youtube_short"
        if streak >= RATE_LIMIT_STOP:
            rest = [i["id"] for i in items[n:]]
            log(f"youtube: {streak} HTTP 429s in a row; no more requests this run")
            limited += rest
            break
        if n:
            sleep(GAP)
        streak += 1  # reset below unless this video ends in a 429
        slot = False  # this video holds a long-video whisper slot that no whisper has used yet
        try:
            with tempfile.TemporaryDirectory(prefix="gta6-yt-") as tmp:
                text, info, how = "", {}, "whisper after 429"
                if not skip_captions:
                    try:
                        text, info = _captions(vid, item["url"], tmp)
                    except RateLimited as e:
                        caption_streak += 1
                        log(f"youtube {vid}: captions rate-limited, trying audio + whisper: {e}")
                        if caption_streak >= RATE_LIMIT_STOP:
                            skip_captions = True
                            log(f"youtube: {caption_streak} caption 429s in a row; no more caption requests this "
                                f"run, audio + whisper for every remaining video")
                    except Failed:
                        caption_streak = 0
                        raise
                    else:
                        caption_streak = 0
                        how = "captions" if text else "whisper"
                fallback = how == "whisper after 429"  # no info json yet: the audio request writes it
                if _too_old(vid, info, now):
                    skipped.append(item["id"])
                    streak = 0
                    continue
                if not text:
                    duration = _duration(info, item)
                    if not fallback and not isinstance(duration, (int, float)):
                        raise Failed("no captions and no known duration")
                    if _too_long(vid, duration, fallback):
                        (deferred if fallback else skipped).append(item["id"])
                        streak = 0
                        continue
                    if not short and whispered >= whisper_cap:
                        deferred.append(item["id"])
                        streak = 0
                        continue
                    if not short:
                        whispered, slot = whispered + 1, True
                    wav, audio_info = _audio(vid, item["url"], tmp, with_info=fallback)
                    if fallback:
                        info, duration = audio_info, _duration(audio_info, item)
                        old = _too_old(vid, info, now)
                        if old or _too_long(vid, duration, fallback):
                            (skipped if old else deferred).append(item["id"])
                            whispered -= slot  # no whisper ran: the slot is not used up
                            streak = 0
                            continue
                        if wav is None or not isinstance(duration, (int, float)):
                            raise Failed("no audio downloaded: a live stream or no known length")
                    slot = False  # whisper runs: the slot is used, even if whisper fails
                    text = _whisper_text(wav)[:TRANSCRIPT_LEN]
        except RateLimited as e:  # the audio download (a caption 429 falls back to audio above)
            log(f"youtube {vid}: rate-limited, deferred to the next run: {e}")
            limited.append(item["id"])
            whispered -= slot  # no whisper ran: the slot is not used up
            continue
        except (Failed, instagram.CallError, OSError, subprocess.SubprocessError) as e:
            log(f"youtube {vid} failed, retry next run: {e}")
            failed.append(item["id"])
            whispered -= slot  # failed before whisper ran: the slot is not used up
            streak = 0
            continue
        streak = 0
        via[how] += 1
        out = {**item, "transcript": text}
        channel, channel_id = info.get("channel"), info.get("channel_id")  # only strings are taken from yt-dlp
        if not out.get("channel") and isinstance(channel, str) and channel:
            out["channel"], out["source"] = channel, "YouTube: " + channel
        if not out.get("channel_id") and isinstance(channel_id, str) and channel_id:
            out["channel_id"] = channel_id
        title = info.get("title")  # --catchup items arrive without one ("25 GTA 6 tips" names the list size)
        if not out.get("title") and isinstance(title, str) and title.strip():
            out["title"] = title.strip()
        duration, posted = _duration(info, item), upload_ts(info)
        if out.get("duration") is None and isinstance(duration, (int, float)):
            out["duration"] = duration
        if out.get("posted") is None and posted is not None:
            out["posted"] = int(posted)
        log(f"youtube {vid}: {how}, {len(text)} chars")
        done.append(out)
    if limited:
        log(f"youtube: rate-limited (429), deferring {len(limited)} videos")
    log(f"youtube: {len(done)}/{len(items)} videos transcribed — {via['captions']} via captions, "
        f"{via['whisper']} via whisper (no captions), {via['whisper after 429']} via whisper after a caption 429 "
        f"({whispered} long via whisper); {len(failed)} failed, {len(skipped)} skipped (too old or too long), "
        f"{len(deferred)} over the whisper cap, {len(limited)} rate-limited")
    return done, failed, skipped, deferred, limited
