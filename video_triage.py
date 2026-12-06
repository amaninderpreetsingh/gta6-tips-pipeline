"""Smart filter for video candidates (Instagram reels, YouTube videos and Shorts), stdlib only.

Runs before anything is downloaded or captioned:
1. rules (free): junk markers in the title/caption, duration outside 15 s .. 20 min → rejected;
   the rest get a rule score = positive markers + engagement velocity (+ like-rate) + creator hit rate.
2. one cheap Claude call (`ask`) over the top SEND_MAX by rule score, metadata only; it returns the ids
   likely to hold concrete GTA 6 tips, best first. Failure / invalid output → rule-score order.
3. per-platform caps on what is kept.
Rejected items (rules or triage) are to be marked seen; deferred ones (over a cap, or beyond SEND_MAX) are not.
"""
import datetime as dt, json, math, re
from collections import namedtuple

CAPS = {"instagram": 30, "youtube": 6, "youtube_short": 15}
SEND_MAX = 60
MIN_S, MAX_S = 15, 20 * 60
TEXT_LEN = 300

JUNK_RE = re.compile(
    r"\btrailers?\b|\breact(?:s|ion|ions|ing)?\b|\bleak(?:s|ed)?\b|\brumou?rs?\b|\bnews\b|\bcountdown\b|"
    r"\brelease\s+date\b|\bprice\b|\bpre-?orders?\b|\bgiveaways?\b|\bmemes?\b|\bfunny\b|\bfails\b|\bedit\b", re.I)
# "comment GTA for the link" / 'Comment "MONEY"': comment bait is "comment" + a shouted or quoted word
# (plain "comment below" is not).
COMMENT_RE = re.compile(r"\b[Cc][Oo][Mm][Mm][Ee][Nn][Tt]\s+(?:[\"'“‘]\s*\w+|[A-Z0-9]{2,}\b)")
POSITIVE = ["tip", "trick", "guide", "how to", "secret", "hidden", "glitch", "money", "settings", "best",
            "beginner", "mistake", "things you", "easter egg"]
POSITIVE_RE = {p: re.compile(r"\b" + re.escape(p).replace(r"\ ", r"\s+") + r"(?:s|es)?\b", re.I) for p in POSITIVE}

PROMPT = """You triage short-video candidates for a GTA 6 tips library. Each row of DATA is
[id, platform, title/caption, likes, views, age_h, duration_s, creator_hit_rate]
(creator_hit_rate = accepted tips per earlier video of that creator, capped at 1; null = unknown).
Pick the videos likely to contain concrete, actionable GTA 6 tips, tricks, money methods, settings, hidden
features or step-by-step guides. Leave out trailers, news, reactions, hype, stunts/clips with no tip, memes,
giveaways and promo. Output ONE JSON object and nothing else: {"keep": ["<id>", ...]}, best first.

DATA:
"""

Result = namedtuple("Result", "selected rejected deferred counts")


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def platform(item):
    return item.get("platform") or ("instagram" if item["id"].startswith("ig_") else "youtube")


def num(v):
    """A real, finite number, else None (inf/NaN from upstream JSON count as unknown)."""
    try:
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None
    except OverflowError:  # an int too large for a float
        return None


def _text(item):
    return " ".join(str(item.get(k) or "") for k in ("title", "text"))


HASHTAG_RE = re.compile(r"#\w+")


def junk(item):
    """The rule that rejects this item, or None. Junk markers count in the title only (an Instagram title is the
    caption's first line: "follow for daily news" further down is no reason to drop a tip), and hashtags never
    count (tip reels tag #funny #trailer too). Comment bait counts anywhere in the caption."""
    m = JUNK_RE.search(HASHTAG_RE.sub(" ", str(item.get("title") or "")))
    if m:
        return f"junk marker {m.group(0).lower()!r}"
    if COMMENT_RE.search(HASHTAG_RE.sub(" ", _text(item))):
        return "comment bait"
    d = num(item.get("duration"))
    if d is not None and (d < MIN_S or d > MAX_S):
        return f"duration {int(d)} s"
    return None


def _n(v):
    v = num(v)
    return v if v is not None and v > 0 else 0


def age_h(item, now):
    posted = num(item.get("posted"))
    if posted is None:
        return None
    return max(0.0, (now - posted) / 3600)


def engagement(item, now):
    """log1p((likes + 3·comments + 0.05·plays_or_views) / max(age_h, 2)) + like-rate (likes/plays, max 0.1)."""
    likes, comments = _n(item.get("score")), _n(item.get("comments"))
    plays = _n(item.get("plays")) or _n(item.get("views"))
    age = age_h(item, now)  # unknown (Shorts from search) → counted as a day old
    e = math.log1p((likes + 3 * comments + 0.05 * plays) / max(age if age is not None else 24.0, 2.0))
    if plays:
        e += min(likes / plays, 0.1)
    return e


def markers(item):
    text = _text(item)
    return sum(1 for r in POSITIVE_RE.values() if r.search(text))


def rule_score(item, now, hit_rate=0.0):
    return markers(item) + engagement(item, now) + 3 * (num(hit_rate) or 0.0)


def _row(item, now, hit_rate):
    age, d, rate = age_h(item, now), num(item.get("duration")), num(hit_rate)
    return [item["id"], platform(item), " ".join(_text(item).split())[:TEXT_LEN],
            num(item.get("score")), num(item.get("plays")) or num(item.get("views")),
            round(age, 1) if age is not None else None,
            int(d) if d is not None else None,
            rate if item.get("watched") or rate else None]


def parse_keep(text, sent_ids):
    """Claude's reply → the kept ids (known, unique, in its order), or None when the reply is invalid."""
    if not text:
        return None
    dec, i = json.JSONDecoder(), text.find("{")
    while i >= 0:
        try:
            data, _ = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("keep"), list):
            keep = data["keep"]
            if not all(isinstance(x, str) for x in keep):
                return None
            known = [x for x in dict.fromkeys(keep) if x in sent_ids]
            # Nothing kept, or only ids we never sent: not trusted (it would mark every sent video seen).
            return known or None
        i = text.find("{", i + 1)
    return None


def triage(items, now, hit_rate=lambda item: 0.0, ask=None, caps=CAPS):
    """items → Result(selected, rejected, deferred, counts). selected: kept items in order (triage's, or rule
    score on fallback), capped per platform. rejected: ids to mark seen. deferred: ids left for a later run.
    `ask(prompt)` → Claude's reply or None; ask=None skips the call (a dry run) and uses rule order."""
    rejected, kept = [], []
    for item in items:
        why = junk(item)
        if why:
            rejected.append(item["id"])
        else:
            kept.append(item)
    rates = {i["id"]: hit_rate(i) for i in kept}
    kept.sort(key=lambda i: -rule_score(i, now, rates[i["id"]]))
    sent, deferred = kept[:SEND_MAX], [i["id"] for i in kept[SEND_MAX:]]
    order = None
    if sent and ask is not None:
        rows = [_row(i, now, rates[i["id"]]) for i in sent]
        try:
            reply = ask(PROMPT + json.dumps(rows, ensure_ascii=False))
        except Exception as e:  # the filter must never take the run down
            log(f"video triage call failed: {e}")
            reply = None
        order = parse_keep(reply, {i["id"] for i in sent})
        if order is None:
            log("video triage: Claude failed or gave invalid output; using rule-score order")
    by_id = {i["id"]: i for i in sent}
    if order is None:
        chosen = sent
    else:
        chosen = [by_id[x] for x in order]
        rejected += [i["id"] for i in sent if i["id"] not in set(order)]
    selected, used = [], {}
    for item in chosen:
        p = platform(item)
        used[p] = used.get(p, 0) + 1
        if used[p] <= caps.get(p, 0):
            selected.append(item)
        else:
            deferred.append(item["id"])
    counts = {"candidates": len(items), "rule_kept": len(kept), "triage_kept": len(chosen),
              "selected": len(selected), "triage": "claude" if order is not None else "rules"}
    log(f"video triage: {counts['candidates']} candidates → {counts['rule_kept']} rule-kept → "
        f"{counts['triage_kept']} triage-kept ({counts['triage']}) → {counts['selected']} within caps "
        f"({', '.join(f'{p} {min(n, caps.get(p, 0))}/{caps.get(p, 0)}' for p, n in sorted(used.items()))})")
    return Result(selected, rejected, deferred, counts)
