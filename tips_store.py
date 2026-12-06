"""Cumulative tips library in data/tips.json (pure stdlib, no network).

Shape: {"updated": ISO, "tips": [{id, title, body, category, spoiler, hint, unverified,
steps, steps_source: {name, url} | null, enrich_tried: ISO | null, chapter: 1-30 | null, missable: bool,
sources: [{name, url}], first_seen, last_seen}]}. Duplicates never add a second tip:
they add unseen source urls and move last_seen.
"""
import datetime as dt, hashlib, json, os, re, tempfile
from pathlib import Path
from urllib.parse import urlsplit

CATEGORIES = ("money", "combat", "driving", "exploration", "settings", "glitches", "advice")
TIP_KEYS = {"id", "title", "body", "category", "spoiler", "hint", "unverified", "steps", "steps_source",
            "enrich_tried", "chapter", "missable", "sources", "first_seen", "last_seen"}
OPTIONAL_KEYS = {"steps", "steps_source", "enrich_tried", "chapter", "missable"}  # absent in older files; load() fills
CHAPTER_MIN, CHAPTER_MAX = 1, 30  # "chapter": the earliest story chapter a tip applies from (only when named)
STEPS_MIN, STEPS_MAX, STEP_LEN = 2, 12, 300
PLACEHOLDERS = {"", "null", "none", "n a", "na", "nil", "no", "false"}  # normalized "no hint" filler
SOURCE_NAME_LEN, SOURCE_URL_LEN = 80, 500  # steps_source / cited page caps
BODY_MAX = 1000  # an enrichment body longer than this is rejected (1-4 sentences)
_MARKUP = re.compile(r"https?://|www\.|\]\(|\*\*|__|`|^#", re.I)  # an enrichment body is plain text, no links


def iso(when=None):
    """UTC ISO-8601 with a trailing Z, second precision (sorts lexicographically)."""
    when = when or dt.datetime.now(dt.timezone.utc)
    return when.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def normalize(title):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", title.lower()).split())


def make_id(title):
    return "t-" + hashlib.sha1(normalize(title).encode("utf-8")).hexdigest()[:8]


def empty():
    return {"updated": None, "tips": []}


def normalize_store(data):
    """Pure: a copy of a parsed store with optional keys filled (steps, steps_source, enrich_tried, chapter → null,
    missable → false on older files; bad values the same)."""
    out = dict(data)
    out["tips"] = [_normalize_tip(t) if isinstance(t, dict) else t for t in data["tips"]]
    return out


_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


def _normalize_tip(t):
    steps = t.get("steps")
    tried = t.get("enrich_tried")
    return {**t, "steps": steps, "steps_source": _steps_source(t.get("steps_source")) if steps else None,
            "enrich_tried": tried if isinstance(tried, str) and _ISO.fullmatch(tried) else None,
            "chapter": chapter(t.get("chapter")), "missable": t.get("missable") is True}


def chapter(v):
    """A story chapter: an int CHAPTER_MIN..CHAPTER_MAX (not a bool, float or string), else None."""
    return v if type(v) is int and CHAPTER_MIN <= v <= CHAPTER_MAX else None


def load(path):
    """Missing file → empty store. A corrupt file raises (never silently overwritten)."""
    path = Path(path)
    if not path.exists():
        return empty()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tips"), list):
        raise ValueError(f"{path}: not a tips store")
    ids = set()
    for t in data["tips"]:
        if (not isinstance(t, dict) or not (TIP_KEYS - OPTIONAL_KEYS) <= t.keys() or not isinstance(t["sources"], list)
                or not all(isinstance(s, dict) and "url" in s for s in t["sources"]) or t["id"] in ids):
            raise ValueError(f"{path}: malformed or duplicate tip {str(t)[:120]}")
        ids.add(t["id"])
    return normalize_store(data)


def _text(v):
    return " ".join(v.split()) if isinstance(v, str) else ""


def _truthy(v):
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1")
    return v is True or (isinstance(v, (int, float)) and v != 0)


def _steps(v):
    """Ordered how-to list: 2..12 non-empty strings (whitespace collapsed, each cut to 300 chars);
    anything else is None."""
    if not isinstance(v, list):
        return None
    steps = [_text(x)[:STEP_LEN].strip() for x in v]
    steps = [x for x in steps if x]
    return steps if STEPS_MIN <= len(steps) <= STEPS_MAX else None


_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_NETLOC = re.compile(rf"{_LABEL}(?:\.{_LABEL})*(?::\d{{1,5}})?", re.I)  # a plain host (no userinfo, no IPv6)


def _safe_url(v):
    """An http(s) url of one token, ≤500 chars, with a plain host name; else None."""
    url = _text(v)
    m = re.fullmatch(r"https?://([^/?#]*)\S*", url, re.I)
    if len(url) > SOURCE_URL_LEN or not m or not _NETLOC.fullmatch(m.group(1)):
        return None
    return url


def _steps_source(v):
    """{name, url} with a safe http(s) url (see _safe_url), else None; name (≤80 chars, no link or
    markdown, else None) falls back to the host."""
    if not isinstance(v, dict):
        return None
    url = _safe_url(v.get("url"))
    if url is None:
        return None
    name = _text(v.get("name"))
    if _MARKUP.search(name):  # same plain-text rule as steps/body: a link or markdown in the name rejects it all
        return None
    host = url.split("/")[2]  # fallback name: the host without a leading www. (which _MARKUP would reject on reload)
    return {"name": (name or (host[4:] if host.lower().startswith("www.") else host))[:SOURCE_NAME_LEN].strip(),
            "url": url}


def _page_key(url):
    """Same page for dedupe: host case and a leading www., scheme and trailing slashes don't count."""
    try:
        parts = urlsplit(url)
    except ValueError:  # an odd stored url (e.g. "https://[x") is only ever equal to itself
        return url
    host = parts.netloc.lower()
    return (host[4:] if host.startswith("www.") else host, parts.path.rstrip("/"), parts.query)


def _strict_steps(v):
    """Enrichment steps: 2..12 strings of ≤300 chars after whitespace collapse; anything else (a non-string,
    an empty or over-long step, a link or markdown in one) rejects the whole list → None."""
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        return None
    steps = [_text(x) for x in v]
    if (not all(steps) or any(len(x) > STEP_LEN or _MARKUP.search(x) for x in steps)
            or not STEPS_MIN <= len(steps) <= STEPS_MAX):
        return None
    return steps


def apply_enrichment(tip, result, now, refuse=None):
    """Apply one web-enrichment result to a stored `tip` (mutated) → (got_steps, got_body). Always sets
    enrich_tried = now. Nothing is taken without a safe cited page (source_url/source_name). Steps (with
    steps_source = the cited page) replace the tip's when it had none or the new list is longer; the body is
    replaced only by a longer plain-text one (≤BODY_MAX, no links or markdown). When anything was taken the cited
    page joins the tip's sources (deduped by page). Title, id, category, spoiler, hint and the other fields never
    change; a spoiler tip is never changed at all, and no tip is unless the result says "spoiler": false (web
    text is untrusted: a missing or truthy flag takes nothing). A cited page `refuse({name, url})` is true for (opted
    out, by its url or the name it is cited under) takes nothing either."""
    tip["enrich_tried"] = now
    if tip.get("spoiler") or not isinstance(result, dict):
        return False, False
    flag = result.get("spoiler")
    if not (flag is False or (isinstance(flag, str) and flag.strip().lower() == "false")):  # 0 == False: not enough
        return False, False
    src = _steps_source({"name": result.get("source_name"), "url": result.get("source_url")})
    if src is None or (refuse and refuse(src)):
        return False, False
    steps = _strict_steps(result.get("steps"))
    got_steps = steps is not None and (not tip.get("steps") or len(steps) > len(tip["steps"]))
    body = _text(result.get("body"))
    got_body = len(tip.get("body") or "") < len(body) <= BODY_MAX and not _MARKUP.search(body)
    if got_steps:
        tip["steps"], tip["steps_source"] = steps, dict(src)
    if got_body:
        tip["body"] = body
    if (got_steps or got_body) and _page_key(src["url"]) not in {_page_key(s["url"]) for s in tip["sources"]}:
        tip["sources"].append(dict(src))
    return got_steps, got_body


def clean_tip(raw, allow_steps_source=False):
    """One Claude tip → contract tip (plus "same_as"), or None if it is invalid. A raw steps_source is
    ignored unless allow_steps_source (only the enrichment pass sets it; extraction reads untrusted text)."""
    if not isinstance(raw, dict):
        return None
    title = _text(raw.get("title")).rstrip(".").strip()
    body = _text(raw.get("body"))
    category = _text(raw.get("category")).lower()
    hint = _text(raw.get("hint")) or None
    if hint and normalize(hint) in PLACEHOLDERS:
        hint = None
    # Claude's output is untrusted: any truthy-looking flag, or a hint at all, redacts (errs safe).
    spoiler = _truthy(raw.get("spoiler")) or hint is not None
    if not title or not normalize(title) or not body or category not in CATEGORIES:
        return None
    if spoiler and not hint:
        return None
    sources, urls = [], set()
    raw_sources = raw.get("sources")
    for s in raw_sources if isinstance(raw_sources, list) else []:
        if not isinstance(s, dict):
            continue
        url = _text(s.get("url"))
        if not re.fullmatch(r"https?://[^\s/]+\S*", url, re.I) or url in urls:
            continue
        urls.add(url)
        sources.append({"name": _text(s.get("name")) or url.split("/")[2], "url": url})
    if not sources:
        return None
    same_as = raw.get("same_as")
    steps = _steps(raw.get("steps"))
    return {"id": make_id(title), "title": title, "body": body, "category": category,
            "spoiler": spoiler, "hint": hint if spoiler else None,
            "unverified": _truthy(raw.get("unverified")), "steps": steps,
            "steps_source": _steps_source(raw.get("steps_source")) if steps and allow_steps_source else None,
            "enrich_tried": None, "chapter": chapter(raw.get("chapter")), "missable": raw.get("missable") is True,
            "sources": sources,
            "same_as": same_as if isinstance(same_as, str) and same_as else None}


CONFIRM_OUTLETS = 2  # a later run seeing a tip in this many different outlets confirms it


_HOST_PREFIX = re.compile(r"^(?:www|m|old|new|mobile|amp)\.")
_SUB_IN_PATH = re.compile(r"^/r/([A-Za-z0-9_]+)", re.I)
_SUB_IN_NAME = re.compile(r"\br/([A-Za-z0-9_]+)", re.I)
_YT_PREFIX = re.compile(r"^\s*youtube\s*[:\-]\s*", re.I)


def outlet(source):
    """Which outlet a source is, from its URL (Claude names sources freely, so "r/GTA6",
    "Game8 via r/GTA6" and "Reddit" can all be the same subreddit). Reddit counts per
    subreddit, YouTube per channel, everything else per site. Returns None when the outlet
    can't be told reliably (a Reddit link with no known subreddit, a YouTube link with no
    channel): such a source never counts toward confirming a tip."""
    url = source.get("url") or ""
    name = (source.get("name") or "").strip()
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return name.lower() or None
    host = _HOST_PREFIX.sub("", host)
    if host == "reddit.com" or host.endswith(".reddit.com") or host == "redd.it":
        m = _SUB_IN_PATH.match(parts.path) or _SUB_IN_NAME.search(name)
        return f"r/{m.group(1).lower()}" if m else None
    if host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com"):
        channel = _YT_PREFIX.sub("", name).strip().lower()
        unknown = not channel or channel in ("youtube", "youtube.com", "www.youtube.com", "youtu.be")
        return None if unknown else f"youtube:{channel}"
    return host or (name.lower() or None)


def outlets(sources):
    """Distinct outlets behind a tip (see outlet())."""
    return {o for o in (outlet(s) for s in sources) if o}


def merge(store, new_tips, now, allow_steps_source=False):
    """Merge raw Claude tips into `store` (mutated and returned). `now` is an ISO string.
    Returns (store, added, updated); invalid tips are dropped."""
    by_id = {t["id"]: t for t in store["tips"]}
    added_ids, updated_ids = set(), set()
    for raw in new_tips:
        tip = clean_tip(raw, allow_steps_source)
        if tip is None:
            continue
        same_as = tip.pop("same_as")
        target = by_id.get(same_as) or by_id.get(tip["id"])
        if target is None:
            tip["first_seen"] = tip["last_seen"] = now
            store["tips"].append(tip)
            by_id[tip["id"]] = tip
            added_ids.add(tip["id"])
            continue
        before = json.dumps(target, sort_keys=True)
        known = {s["url"] for s in target["sources"]}
        had = outlets(target["sources"])
        fresh = [s for s in tip["sources"] if s["url"] not in known]
        target["sources"] += fresh
        if target.get("steps") is None and tip["steps"] is not None:  # keep existing, fill only when empty
            target["steps"], target["steps_source"] = tip["steps"], tip["steps_source"]
        # a chapter once set stays (else the new one fills it); missable once true stays
        target["chapter"] = chapter(target.get("chapter")) or tip["chapter"]
        target["missable"] = target.get("missable") is True or tip["missable"]
        # Confirmation over time: a later run (not a duplicate in this same batch) finds the
        # tip in an outlet it didn't have, and it now spans enough different outlets.
        now_in = outlets(target["sources"])
        if (target["unverified"] and target["id"] not in added_ids
                and now_in - had and len(now_in) >= CONFIRM_OUTLETS):
            target["unverified"] = False
        if tip["spoiler"] and not target["spoiler"]:  # redaction is sticky: never un-spoiler a tip
            target["spoiler"], target["hint"] = True, tip["hint"]
        target["first_seen"] = min(target["first_seen"], now)
        target["last_seen"] = max(target["last_seen"], now)
        if target["id"] not in added_ids and json.dumps(target, sort_keys=True) != before:
            updated_ids.add(target["id"])
    return store, len(added_ids), len(updated_ids)


def save(path, store, now):
    """Atomic write: temp file in the same dir, fsync, os.replace. Newest first_seen first."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    store["updated"] = now
    store["tips"].sort(key=lambda t: t["id"])
    store["tips"].sort(key=lambda t: t["first_seen"], reverse=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False, indent=1)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
