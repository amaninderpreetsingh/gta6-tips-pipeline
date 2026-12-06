#!/usr/bin/env python3
"""GTA 6 tips: pulls Reddit (via Arctic Shift archive API), Bing News, YouTube videos + Shorts and
Instagram reels (plus the reels @curator_account shares by DM, which skip the filters and triage), keeps only items
not seen before, triages the videos (video_triage.py) and gets
transcripts for the kept ones (captions via yt-dlp, else local whisper), asks headless Claude for
structured tips (JSON), merges them into the cumulative data/tips.json, publishes the site and
posts a macOS notification. After the save, up to 15 thin tips are enriched from the web (enrich.py).

Run: python3 gta6_tips.py [--no-llm] [--hours 72]
     python3 gta6_tips.py --enrich-backfill   (one-time: enrich every eligible tip, no scraping, then publish)
     python3 gta6_tips.py --catchup URL [URL ...]   (re-read these sources one call each, no scraping, then publish)
     python3 gta6_tips.py --tag-chapters   (one-time: tag every stored tip's chapter/missable, no scraping, then publish)
     python3 gta6_tips.py --optout ENTRY [ENTRY ...]   (opt a creator/site/source out: remove its tips, block it, publish)
     python3 gta6_tips.py --takedown TIP_ID [TIP_ID ...]   (remove these tips, block their sources, publish)
Stdlib only. State in state.json (seen ids, pruned after 14 days; fail_counts for videos that failed).
"""
import argparse, datetime as dt, fcntl, html, json, os, re, subprocess, sys, tempfile, time
import urllib.parse, xml.etree.ElementTree as ET
from pathlib import Path

import creators, enrich, instagram, optout, tips_store, video_triage, youtube_text

HOME = Path(__file__).resolve().parent
TIPS = HOME / "data" / "tips.json"
CREATORS = HOME / "data" / "creators.json"
IG_ACCOUNTS = HOME / "data" / "ig_accounts.json"  # pre-creators.json watchlist, migrated once
OPTOUT = HOME / "data" / "optout.json"  # opted-out creators/sites/sources (optout.py): never collected, pruned from tips
STATE = HOME / "state.json"
FAIL_LIMIT = 3  # a video that failed this many runs is marked seen (given up on)
VIDEO_FAIL_NOTICE = "Video transcripts: all {tried} failed — see run.log"
CHUNK_CHARS = 40_000  # max JSON chars of Reddit/news items per tips call (small chunks: no item gets skimmed)
CHUNK_ITEMS = 30  # max Reddit/news items per tips call
MAX_CHUNKS = 8  # Reddit/news tips calls per run; items beyond them stay unseen
MAX_DENSE = 10  # "dense" items (long articles, list titles) per run that get a tips call of their own
DENSE_TEXT = 4000  # an article with at least this much full text is dense
ARTICLE_LIMIT = 15  # articles per run whose full text is fetched (node/articles.mjs keeps 30,000 chars of each)
REDDIT_TEXT = 6000  # chars of a Reddit post's text sent to Claude
VIDEO_CHARS = 90_000  # max JSON chars per video call (videos get their own calls, so each gets full attention)
VIDEOS_PER_CALL = 3
MAX_VIDEO_CALLS = 12  # video tips calls per run; triage's picks beyond 12 x 3 are deferred before any download
INTERNAL = ("platform", "query", "posted", "watched", "user_id", "channel_id", "channel")  # not sent to Claude
TOKEN_FILE = HOME / ".claude_token"  # optional: output of `claude setup-token`
CLAUDE = "/opt/homebrew/bin/claude"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
ARCTIC = "https://arctic-shift.photon-reddit.com/api"

SUBS = ["GTA6", "GTA", "gtaglitches"]
SUB_FILTER = {"GTA6"}  # every keyword post here counts; other subs must mention GTA 6/VI
KEYWORDS = ["tip", "trick", "hack", "glitch", "guide", "advice", "PSA", "secret",
            "hidden", "money", "easter egg", "settings", "did you know", "how to",
            "best way", "don't miss", "cheat"]
NEWS_QUERIES = ['"GTA 6" tips', '"GTA 6" tricks OR secrets OR hidden',
                '"GTA 6" guide OR "how to"', '"GTA 6" money OR glitch OR cheats',
                '"GTA 6" settings OR "best way"']
YT_QUERIES = ["GTA 6 tips and tricks", "GTA 6 secrets", "GTA 6 money glitch",
              "GTA 6 things you didn't know", "GTA 6 best settings"]
# GTA 6 only. Must name GTA 6/VI explicitly ("Vice City" alone could be the 2002 game).
GTA6_RE = re.compile(r"\bgta\s*-?\s*(6|vi)\b|grand theft auto\s*(6|vi)\b", re.I)
# GTA 6 has no online mode; anything about GTA Online / GTA 5 is out (outside r/GTA6).
OTHER_RE = re.compile(r"\bgta\s*-?\s*(online|5|v|iv|4)\b|\bgtao\b|grand theft auto\s*(online|5|v|iv)\b|\bgta\s*\$|\bshark card", re.I)


def is_gta6(text):
    return bool(GTA6_RE.search(text)) and not OTHER_RE.search(text)


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def get(url, tries=3, pause=4.0):
    # curl, not urllib: python.org Python on this Mac has no CA bundle installed.
    for i in range(tries):
        r = subprocess.run(["/usr/bin/curl", "-sSL", "--max-time", "40", "-A", UA,
                            "-H", "Accept-Language: en-US", "-w", "\n%{http_code}", url],
                           capture_output=True, text=True, errors="replace")
        body, _, code = r.stdout.rpartition("\n")
        if r.returncode == 0 and code == "200" and '"error":"Timeout' not in body[:200]:
            return body
        log(f"  retry {i+1}/{tries} [{code or r.returncode}] {url[:90]} {r.stderr.strip()[:120]}")
        time.sleep(pause * (i + 1))
    return None


# ---------- Reddit ----------
KW_RE = re.compile("|".join(re.escape(k) for k in KEYWORDS) +
                   r"|exploit|fps|performance|unlock|best |avoid|don'?t forget|beginner|pro tip", re.I)
NODE = "/opt/homebrew/bin/node"


def arctic_recent(sub, hours):
    """All posts in `sub` newer than `hours`, newest first, paged by created_utc.
    (Arctic Shift's keyword search times out under load; plain date paging doesn't.)"""
    after, before, out = int(time.time() - hours * 3600), None, []
    for _ in range(60):
        q = {"subreddit": sub, "after": after, "limit": 100, "sort": "desc",
             "fields": "id,title,selftext,score,num_comments,created_utc,subreddit,link_flair_text"}
        if before:
            q["before"] = before
        body = get(f"{ARCTIC}/posts/search?" + urllib.parse.urlencode(q))
        time.sleep(1)
        try:
            data = json.loads(body or "{}").get("data") or []
        except json.JSONDecodeError:
            data = []
        if not data:
            if body is None:
                log(f"  arctic r/{sub}: gave up after {len(out)} posts (API timeouts)")
            break
        out += data
        before = data[-1]["created_utc"]
        if len(data) < 100:
            break
    return out


def playwright_reddit():
    """r/GTA6 top/hot with live scores + top comments via the logged-in browser profile.
    Returns (posts, blocked)."""
    tmp = HOME / ".pw_out.json"
    tmp.unlink(missing_ok=True)
    try:
        r = subprocess.run([NODE, str(HOME / "node" / "reddit_pw.mjs"), "fetch", str(tmp)],
                           capture_output=True, text=True, timeout=600, cwd=str(HOME / "node"))
    except Exception as e:
        log("playwright failed:", e)
        return [], False
    log("playwright:", (r.stdout or r.stderr).strip()[-300:])
    if r.returncode == 2:
        return [], True
    if r.returncode != 0 or not tmp.exists():
        return [], False
    return json.loads(tmp.read_text()), False


def reddit(hours):
    posts = {}
    for sub in SUBS:
        n = 0
        for p in arctic_recent(sub, hours):
            text = p["title"] + " " + (p.get("selftext") or "")
            if p.get("selftext") in ("[removed]", "[deleted]") or not KW_RE.search(text):
                continue
            if sub not in SUB_FILTER and not is_gta6(text):
                continue
            posts[p["id"]] = p
            n += 1
        log(f"arctic r/{sub}: {n} tip-like posts")
    pw, blocked = playwright_reddit()
    for p in pw:  # live data wins: real scores, full text, top comments
        posts[p["id"]] = {**posts.get(p["id"], {}), **{k: v for k, v in p.items() if v not in (None, "")},
                          "link_flair_text": p.get("flair"), "live": True}
    log(f"reddit: {len(posts)} posts ({len(pw)} live)")
    items = [{
        "id": "rd_" + p["id"], "source": f"r/{p.get('subreddit', 'GTA6')}", "title": p["title"],
        "text": (p.get("selftext") or "")[:REDDIT_TEXT],
        "score": p.get("score") if p.get("live") else None,  # archive scores are stale
        "comments": p.get("num_comments") if p.get("live") else None,
        "flair": p.get("link_flair_text"),
        "url": "https://www.reddit.com" + (p.get("permalink") or f"/comments/{p['id']}"),
        "top_comments": p.get("top_comments", []),
    } for p in posts.values()]
    return items, blocked


# ---------- News (Bing News RSS: gives real article URLs, unlike Google News) ----------
def news():
    items = {}
    for q in NEWS_QUERIES:
        url = "https://www.bing.com/news/search?" + urllib.parse.urlencode(
            {"q": q, "format": "rss", "qft": 'interval="7"', "mkt": "en-US"})  # past week
        body = get(url)
        time.sleep(1)
        if not body:
            continue
        try:
            root = ET.fromstring(body)
        except ET.ParseError:
            continue
        for it in root.iter("item"):
            title, link = it.findtext("title") or "", it.findtext("link") or ""
            if not is_gta6(title):
                continue
            link = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
            desc = re.sub("<[^>]+>", " ", html.unescape(it.findtext("description") or ""))
            items[link] = {"id": "nw_" + title.lower()[:120],
                           "source": urllib.parse.urlparse(link).netloc.removeprefix("www."),
                           "title": title, "text": desc.strip()[:400], "url": link,
                           "published": it.findtext("pubDate")}
    log(f"news: {len(items)} articles")
    return list(items.values())


def fetch_articles(urls):
    """node/articles.mjs → {url: readable text} ("" or missing for a page that failed); {} if the helper failed."""
    if not urls:
        return {}
    try:  # in/out files of this call only: a dry run or --catchup never clobbers a running job's
        with tempfile.TemporaryDirectory(prefix="gta6-art-") as tmp:
            src, dst = Path(tmp) / "in.json", Path(tmp) / "out.json"
            src.write_text(json.dumps(urls))
            r = subprocess.run([NODE, str(HOME / "node" / "articles.mjs"), str(src), str(dst)],  # ≤32 s a page
                               capture_output=True, text=True, timeout=60 + 40 * len(urls), cwd=str(HOME / "node"))
            log("articles:", (r.stdout or r.stderr).strip()[-200:])
            texts = json.loads(dst.read_text()) if dst.exists() else {}
    except Exception as e:
        log("articles failed:", e)
        return {}
    return texts if isinstance(texts, dict) else {}


def add_article_text(items, limit=ARTICLE_LIMIT):
    """Full text for the newest tip-like articles (headlines alone hide the tips)."""
    picks = [i for i in items if i["id"].startswith("nw_") and KW_RE.search(i["title"])][:limit]
    texts = fetch_articles([i["url"] for i in picks])
    for i in picks:
        if isinstance(texts.get(i["url"]), str) and texts[i["url"]]:
            i["text"] = texts[i["url"]]


# ---------- YouTube: search (uploaded this week) + watched channels ----------
def youtube(now=None):
    """Videos and Shorts from the search pages (youtube_text.search_items parses both page layouts)."""
    now = now or time.time()
    found = {}
    for q in YT_QUERIES:
        url = "https://www.youtube.com/results?" + urllib.parse.urlencode(
            {"search_query": q, "sp": "EgIIAw=="})  # filter: this week, videos
        body = get(url)
        time.sleep(1)
        m = body and re.search(r"var ytInitialData = (\{.*?\});</script>", body)
        if not m:
            continue
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        for vid, item in youtube_text.search_items(data, q, now, is_gta6).items():
            found.setdefault(vid, item)  # first query that found it gets the credit
    shorts = sum(1 for i in found.values() if i["platform"] == "youtube_short")
    log(f"youtube: {len(found) - shorts} videos, {shorts} shorts")
    return list(found.values())


def youtube_watch(data, now):
    """Recent uploads (videos + Shorts tabs) of the watched YouTube channels → (items, polled creator keys).
    A channel counts as polled when at least one of its tabs could be listed."""
    items, polled = [], set()
    for k, a in creators.watching(data, "youtube").items():
        for tab in ("videos", "shorts"):
            try:
                got = youtube_text.channel_items(a["id"], a.get("handle"), tab, now, is_gta6)
            except youtube_text.Failed as e:
                log(f"youtube channel {a.get('handle')} {tab}: {e}")
                continue
            polled.add(k)
            items += got
    if polled:
        log(f"youtube watchlist: {len(items)} uploads from {len(polled)} channels")
    return items, polled


def merge_youtube(search, watched):
    """One item per video: a watched channel's listing wins (watched, query "watch"), search fills gaps."""
    out = {i["id"]: i for i in search}
    for w in watched:
        prev = out.get(w["id"], {})
        # a listing without a view count says 0: that is "unknown", not a real 0 over the search's number
        out[w["id"]] = {**prev, **{k: v for k, v in w.items()
                                   if k not in prev or (v not in (None, "") and not (k == "views" and v == 0))}}
    return list(out.values())


# ---------- tips (structured JSON from Claude) ----------
# Story progress, shared by the tips prompt and --tag-chapters ({src}: what Claude reads the chapter from).
CHAPTER_RULE = """- chapter: an integer 1-30, the earliest story chapter the tip applies from, ONLY when the {src} explicitly names a
  chapter ("from Chapter 3", "after Chapter 2"); never guess it from mission names, story events or how early
  something seems. Otherwise "chapter": null.
- missable: true only when the {src} says something is lost, disappears or can't be gone back for once a chapter
  ends (or a similar point of no return). Otherwise "missable": false.
"""

RULES = """Rules:
- Output ONE JSON object and nothing else (no markdown, no code fences, no preamble):
  {"tips":[{"title":"...","body":"...","category":"...","spoiler":false,"hint":null,"unverified":false,
  "steps":null,"chapter":null,"missable":false,"sources":[{"name":"...","url":"https://..."}],"same_as":null}]}
- Be specific: a player must be able to act on the tip without the source. Every tip states the where and how
  the source gives: menu path, button or input, exact location, prerequisites (what to unlock, own or do
  first), amounts, prices, times and counts. Never invent details the source doesn't give (no guessed menu
  names, buttons, places or numbers); leave out what it doesn't say.
- title: the 2-8 word gist of the tip, no trailing period. body: 1-4 plain sentences stating the actual tip
  with its concrete where/how (not "a user shares a tip"), no markdown, no links. Pull the substance from post
  text, top_comments and transcripts.
- steps: REQUIRED whenever the tip is something the player does and the source gives at least 2 concrete
  actions (any source: post, article, video, reel): a list of 2-12 imperative steps in the order the source
  gives them, each at most 25 words, each naming the menu, button, place, item or amount the source gives
  (e.g. "Open <menu>, go to <submenu> and set <option> to <value>"). Otherwise "steps": null
  (a fact, an opinion, or a single action). Never invent a step the source doesn't give. The body stays
  1-4 sentences either way.
- A video, reel or post with several tips yields one tip per distinct tip, each with its own steps; never fold
  them into one vague gist.
- Example (only the fields that differ are shown; a real tip has every field above, sources included;
  placeholders in <>, use only what the source really says).
  Bad: {"title":"Call Joey to fix your car","body":"Call Joey to fix your car.","steps":null}
  Good: {"title":"Get your car fixed by phone","body":"Calling <contact> sends a mechanic to repair your car
  where it stands. It costs <amount from the source> and needs <prerequisite from the source>.",
  "steps":["Open the phone with <button from the source>","Go to <app from the source> and pick <contact>",
  "Choose <option from the source> and wait for the mechanic"]}
- Instagram reels (source "Instagram: @user"): "transcript" is a speech-to-text of the reel (expect misheard
  words), "text" is its caption, "score" its likes, "plays" its views. Tips spoken in the reel count as much as
  ones in the caption. Ignore "comment X for the link", follow/like/share asks, giveaways and other promo.
- YouTube videos and Shorts (source "YouTube: <channel>"): "transcript" is the video's captions or a
  speech-to-text of it (expect misheard words), "text" a description snippet, "views" its view count. Spoken tips
  count as much as written ones. Ignore sponsor reads, subscribe/like/bell asks and other channel promo. A
  spoken walkthrough is a real procedure, so the steps rule applies to it.
- category: exactly one of money | combat | driving | exploration | settings | glitches | advice
  (exploration = hidden stuff, secrets, easter eggs; settings = settings and performance; advice = general
  advice, fitness/stats, travel and anything else useful).
- sources: at least one {"name","url"} with a real http(s) url taken from the data (name like "GameSpot",
  "r/GTA6", "YouTube: <channel>", "Instagram: @user"). A tip with no source url is dropped.
- GTA 6 ONLY. Drop anything about GTA 5, GTA Online, or any older GTA. GTA 6 has no online mode,
  so drop online/multiplayer/Shark Card content and anything that is really about another game.
- SPOILERS: story/mission/character/ending/plot reveals get "spoiler": true and a "hint" that is a SPOILER-FREE
  description of what it is about (e.g. "a mid-game mission choice"); the hint must not reveal anything,
  and a spoiler tip's title must not reveal it either (the reveal goes only in the body).
  Gameplay mechanics/locations that don't reveal story are NOT spoilers ("spoiler": false, "hint": null).
""" + CHAPTER_RULE.format(src="source") + """- Voice: write like a player jotting notes for a friend. Plain, short, specific. No hype words, no em dashes,
  no "game-changer".
- "unverified": true for unverified or likely-fake claims. Prefer high-score / heavily-commented posts.
- Merge duplicates. Drop memes, hype, complaints, news with no tip, and ANY question unless an answer in
  top_comments gives the tip (then state the answer as the tip).
- EXISTING lists the tips already in the library as [id, title, category]. If a tip is the same tip as an
  existing one, set "same_as" to that id (keep its sources so they get added); otherwise "same_as": null.
- If nothing useful, output {"tips":[]}.
"""

PROMPT = """You are adding to a GTA 6 tips library for one player. Below is JSON of NEW posts, articles and
videos collected in the last few hours (Reddit, news, YouTube, Instagram reels). Extract only genuinely
useful content: tips, tricks, hacks, glitches/exploits, money methods, settings/performance advice, hidden
features, secrets/easter eggs, and solid beginner/advanced advice.
Each tip's source urls are the "url" field of the DATA item(s) the tip came from, exactly as given; never a
link quoted in a post, caption, description or comment (any other url is dropped).

""" + RULES

# Added to the prompt of a dense call (one source on its own) and of its retry.
DENSE_N = ("- This call's DATA is ONE source, and it presents {n} tips. Output every distinct tip it gives, one tip "
           "each (all {n} if they are real tips); never stop early and never fold several into one.\n")
DENSE_ANY = ("- This call's DATA is ONE long source with many tips. Output every distinct tip it gives, one tip each; "
             "never stop early and never fold several into one.\n")
RETRY = ("- RETRY: this source presents {n} tips, but only these {k} were found in it so far: {titles}. Output only "
         "the missing ones: every distinct tip of the source that is not in that list ({{\"tips\":[]}} if none).\n")
# A title announcing a list: a number 5-99 with tips/tricks/... among the next 3 words ("10 Hidden GTA 6 Tips"),
# not across a sentence break ("After 12 hours: tips"). A lookahead, so every number is tried ("Trailer 2: 10 details").
LIST_WORDS = "tips|tricks|things|secrets|settings|hacks|mistakes|features|ways|details"
# A word starts and ends with a letter/digit and a gap holds none, so they never compete for the same chars: a run
# of dashes or quotes costs linear time, not exponential backtracking.
_GAP = r"[^\w:;.!?|]+"
_WORD = r"\w+(?:['’-]\w+)*"
LIST_RE = re.compile(r"(?<![\w$£€.,])(?=(\d{1,2})\+?(?![\w.,%$])(?:" + _GAP + _WORD + r"){0,2}?" + _GAP +
                     r"(?:" + LIST_WORDS + r")\b)", re.I)
MAX_RETRIES = 10  # C5 retries per normal run (a --catchup run allows one per url)


def list_count(text):
    """The N of the first "N tips"-style list announced in `text` (5-99; the 6 of "GTA 6" never counts), else None."""
    for m in LIST_RE.finditer(GTA6_RE.sub(" ", text if isinstance(text, str) else "")):
        if 5 <= int(m.group(1)) <= 99:
            return int(m.group(1))
    return None


def announced(item):
    """How many tips the source says it presents: from its title, else the first 300 chars of its text, else of its
    transcript; None when it says no number."""
    for field in ("title", "text", "transcript"):
        v = item.get(field)
        n = list_count(v if field == "title" else v[:300] if isinstance(v, str) else None)
        if n:
            return n
    return None


def is_dense(item):
    """An article with ≥DENSE_TEXT chars of full text, or any item whose title announces a list."""
    long_article = item["id"].startswith("nw_") and len(item.get("text") or "") >= DENSE_TEXT
    return long_article or list_count(item.get("title")) is not None


def dense_prompt(item):
    """The tips prompt for one source on its own: it names the N the source announced, when it did."""
    n = announced(item)
    return PROMPT + (DENSE_N.format(n=n) if n else DENSE_ANY)


def run_claude(payload, model="sonnet", timeout=900):
    """Headless `claude -p` (tools off). Returns stdout, or None on failure."""
    env = {"HOME": str(Path.home()), "USER": os.environ.get("USER", ""), "LOGNAME": os.environ.get("USER", ""),
           "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    if TOKEN_FILE.exists():
        env["CLAUDE_CODE_OAUTH_TOKEN"] = TOKEN_FILE.read_text().strip()
    try:
        r = subprocess.run([CLAUDE, "-p", "--model", model, "--tools", "", "--strict-mcp-config",
                            "--no-session-persistence"],
                           input=payload, capture_output=True, text=True, timeout=timeout, env=env, cwd=str(HOME))
    except Exception as e:
        log("claude failed:", e)
        return None
    out = (r.stdout or "").strip()
    if r.returncode != 0 or not out:
        log("claude failed:", r.returncode, (r.stderr or out)[-500:])
        return None
    return out


def salvage(text, key="tips"):
    """Claude's reply → {key: [...]}, stripping code fences and leading/trailing prose. None if unparseable."""
    if not text:
        return None
    dec, i = json.JSONDecoder(), text.find("{")
    while i >= 0:  # first '{' that starts a {key: [...]} object wins; prose/fences around it are ignored
        try:
            data, _ = dec.raw_decode(text, i)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and isinstance(data.get(key), list):
            return data
        i = text.find("{", i + 1)
    return None


def claude_json(head, data, store):
    """Ask Claude for structured tips about `data`, showing it the existing library compactly.
    Returns the raw tip list, or None when Claude fails, its reply is unsalvageable, or it
    returned tips of which none is valid (schema drift must not burn the batch)."""
    existing = json.dumps([[t["id"], t["title"], t["category"]] for t in store["tips"]], ensure_ascii=False)
    out = run_claude(head + "\nEXISTING:\n" + existing + "\n\nDATA:\n" + data)
    if out is None:
        return None
    parsed = salvage(out)
    if parsed is None:
        log("claude failed: unparseable JSON:", out[:300])
        return None
    tips = parsed["tips"]
    if tips and not any(tips_store.clean_tip(t) for t in tips):
        log(f"claude failed: all {len(tips)} tips invalid (schema drift?):", out[:300])
        return None
    return tips


def wire(items):
    """The JSON Claude gets for these items (bookkeeping fields stripped)."""
    return json.dumps([{k: v for k, v in i.items() if k not in INTERNAL} for i in items], ensure_ascii=False)


def claude_tips(items, store):
    return claude_json(PROMPT, wire(items), store)


def _url_key(url):
    """Scheme (http/https), a leading www. and trailing slashes on the path don't make a different url; the host
    is case-insensitive, the rest is not (Reddit/YouTube ids are case-sensitive). None if it is no http(s) url."""
    url = url.strip() if isinstance(url, str) else ""
    if not url or re.search(r"\s", url):
        return None
    try:
        u = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = u.netloc.lower()
    if u.scheme.lower() not in ("http", "https") or not host:
        return None
    return (host[4:] if host.startswith("www.") else host, u.path.rstrip("/"), u.query, u.fragment)


def own_sources(tips, items, store):
    """Keep only the tip sources Claude took from `items` (the chunk it was given) or that the tip it merges
    into already has, so caption/description promo links never reach the site → (tips, dropped sources,
    dropped tips). A kept source gets the url as the item (or the existing source) spells it, so a variant
    is neither an http downgrade nor a second link to the same page. A tip left with no source is dropped;
    other invalid tips are left to tips_store."""
    allowed = {}
    for i in items:
        allowed.setdefault(_url_key(i.get("url")), i.get("url"))
    allowed.pop(None, None)
    by_id = {t["id"]: t for t in store["tips"]}
    out, lost, gone = [], 0, 0
    for tip in tips:
        clean = tips_store.clean_tip(tip)
        if clean is None:  # invalid anyway: tips_store.merge drops it
            out.append(tip)
            continue
        target = by_id.get(clean["same_as"]) or by_id.get(clean["id"])  # the tip merge() would add it to
        ok = dict(allowed)
        for src in target["sources"] if target else ():
            ok[_url_key(src.get("url"))] = src.get("url")  # already on the tip: its spelling wins
        kept = {}
        for src in clean["sources"]:  # valid, distinct urls
            key = _url_key(src["url"])
            if key in ok:
                kept.setdefault(key, {**src, "url": ok[key]})
            else:
                lost += 1
        if kept:
            out.append({**tip, "sources": list(kept.values())})
        else:
            gone += 1
    return out, lost, gone


def chunk_batch(items, limit=CHUNK_CHARS, most=MAX_CHUNKS, per=None):
    """Split the batch into ≤`most` chunks whose wire() JSON is ≤`limit` chars each (and ≤`per` items each,
    if given) → (chunks, rest). Videos are placed first, each into the least-filled chunk, so they spread out;
    then the rest in batch order (highest signal first), so `rest` (what did not fit in `most` chunks) is the
    lowest signal. Each chunk keeps batch order. An item over `limit` on its own gets a chunk to itself."""
    if not items:
        return [], []
    size = [len(wire([i])) - 2 for i in items]  # one item without the list brackets; ", " joins items
    order = sorted(range(len(items)), key=lambda n: not is_video(items[n]))
    need = max(-(-(sum(size) + 2 * len(items)) // limit), -(-len(items) // per) if per else 1)
    k = max(1, min(most, need))
    while True:
        bins, load, rest = [[] for _ in range(k)], [2] * k, []
        for n in order:
            fits = [b for b in range(k) if (not bins[b] or load[b] + 2 + size[n] <= limit)
                    and (per is None or len(bins[b]) < per)]
            if not fits:
                rest.append(n)
                continue
            b = min(fits, key=lambda b: load[b])
            load[b] += size[n] + (2 if bins[b] else 0)
            bins[b].append(n)
        if not rest or k >= most:
            return [[items[n] for n in sorted(b)] for b in bins if b], [items[n] for n in sorted(rest)]
        k += 1


def fit_video(item):
    """The video with its transcript cut so its wire() JSON is ≤ VIDEO_CHARS / VIDEOS_PER_CALL: then any
    VIDEOS_PER_CALL videos fit one call, so the ≤MAX_VIDEO_CALLS x VIDEOS_PER_CALL sent per run never leave a
    transcribed video over (it would be fetched again every run). The item itself if it already fits."""
    cap, text = VIDEO_CHARS // VIDEOS_PER_CALL, item.get("transcript")
    if len(wire([item])) <= cap or not isinstance(text, str):
        return item
    lo, hi = 0, len(text)  # longest prefix that fits (escaped chars take more than one wire char)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if len(wire([{**item, "transcript": text[:mid]}])) <= cap else (lo, mid - 1)
    return {**item, "transcript": text[:lo]}


def plan_calls(batch):
    """The run's tips calls → ([(kind, items)], rest): the first MAX_DENSE dense items (batch order) each in a
    "dense call" of its own, then the other Reddit/news in ≤MAX_CHUNKS "chunk"s of ≤CHUNK_ITEMS items and
    ≤CHUNK_CHARS, then the other videos in their own ≤MAX_VIDEO_CALLS "video call"s of ≤VIDEOS_PER_CALL videos and
    ≤VIDEO_CHARS. Kinds never mix; `rest` is what did not fit (the lowest signal of each kind) and stays unseen."""
    dense = [i for i in batch if is_dense(i)][:MAX_DENSE]
    alone = {id(i) for i in dense}
    batch = [i for i in batch if id(i) not in alone]
    chunks, rest = chunk_batch([i for i in batch if not is_video(i)], CHUNK_CHARS, MAX_CHUNKS, CHUNK_ITEMS)
    vcalls, vrest = chunk_batch([i for i in batch if is_video(i)], VIDEO_CHARS, MAX_VIDEO_CALLS, VIDEOS_PER_CALL)
    return ([("dense call", [i]) for i in dense] + [("chunk", c) for c in chunks] +
            [("video call", c) for c in vcalls]), rest + vrest


def _cites(tip, url):
    key = _url_key(url)
    return key is not None and any(_url_key(s.get("url")) == key for s in tip["sources"])


def retry_due(item, got):
    """C5: the source announced N≥5 tips and fewer than ceil(N/2) of `got` cite its url (new or same_as alike)
    → (N, titles found), else None."""
    n = announced(item)
    if not n:
        return None
    found = [t["title"] for t in (tips_store.clean_tip(x) for x in got) if t and _cites(t, item.get("url"))]
    return (n, found) if len(found) < -(-n // 2) else None


def retry_missing(item, n, found, view, stamp):
    """Ask once more for the source alone, naming N and the titles found, for only the missing ones; the answer is
    merged into `view` → its tips, or None when the call failed."""
    head = f"{item.get('url')}: {n} announced, {len(found)} found → retry → "
    titles = json.dumps(found, ensure_ascii=False)
    extra = claude_json(dense_prompt(item) + RETRY.format(n=n, k=len(found), titles=titles), wire([item]), view)
    if extra is None:
        log(head + "failed")
        return None
    extra, _, _ = own_sources(extra, [item], view)
    tips_store.merge(view, extra, stamp)
    log(head + str(sum(1 for t in (tips_store.clean_tip(x) for x in extra) if t and _cites(t, item.get("url")))))
    return extra


def run_calls(calls, view, stamp, max_retries=MAX_RETRIES):
    """Send the planned tips calls, each asked against `view` (mutated: the store merged so far, so EXISTING and
    same_as dedupe cover earlier calls) → (tips, sent, failed, text_failed, retry_failed). After each call each of
    its items that retry_due() picks is retried, up to `max_retries` (in call order; the rest are logged). A failed
    call's items stay out of `sent`; `text_failed`: a failed call held Reddit/news items. Logs one line per call
    and the run's total."""
    tips, sent, failed, text_failed, retries, retry_failed, over = [], [], 0, False, 0, 0, 0
    for kind in ("dense call", "chunk", "video call"):
        mine = [c for k, c in calls if k == kind]
        for n, chunk in enumerate(mine, 1):
            what = "videos" if all(map(is_video, chunk)) else "items"
            head = f"claude {kind} {n}/{len(mine)}: {len(chunk)} {what}, {round(len(wire(chunk)) / 1000)}k chars"
            got = claude_json(dense_prompt(chunk[0]) if kind == "dense call" else PROMPT, wire(chunk), view)
            if got is None:
                failed += 1
                text_failed = text_failed or not all(map(is_video, chunk))
                log(head + " → failed; its items stay unseen")
                continue
            got, lost, gone = own_sources(got, chunk, view)
            if lost:
                log(f"claude {kind} {n}: dropped {lost} tip sources not in the data ({gone} tips left with none)")
            tips_store.merge(view, got, stamp)
            tips, sent = tips + got, sent + chunk
            log(head + f" → {len(got)} tips")
            for item in chunk:
                due = retry_due(item, got)
                if due is None:
                    continue
                if retries >= max_retries:
                    over += 1
                    continue
                retries += 1
                extra = retry_missing(item, *due, view, stamp)
                if extra is None:
                    retry_failed += 1
                else:
                    tips += extra
    if over:
        log(f"claude: {over} more retries due over the {max_retries} per-run limit; not sent")
    count = {k: sum(kind == k for kind, _ in calls) for k in ("dense call", "chunk", "video call")}
    log(f"claude: {len(calls) + retries} tips calls ({count['dense call']} dense, {count['chunk']} text chunks, "
        f"{count['video call']} video calls, {retries} retries), {failed + retry_failed} failed")
    return tips, sent, failed, text_failed, retry_failed


def triage_ask(prompt):
    """The video triage call: one cheap haiku request, same runner/token as the tips call."""
    return run_claude(prompt, model="haiku", timeout=300)


def is_video(item):
    return item["id"].startswith(("ig_", "yt_"))


def count_failures(state, failed, now, curated=frozenset()):
    """Failure budget: +1 per failed video; the ones at FAIL_LIMIT are returned (to be marked seen). A `curated`
    (DM) video's entry carries "dm": its strikes never expire (the chat keeps it, however rarely runs happen)."""
    fc, give_up = state["fail_counts"], []
    for x in failed:
        entry = fc.get(x) or {"n": 0, "first": now}
        n = entry["n"] + 1
        if n >= FAIL_LIMIT:
            fc.pop(x, None)
            give_up.append(x)
            log(f"video {x}: failed {n} runs, giving up (marked seen)")
        else:
            fc[x] = {"n": n, "first": entry["first"], **({"dm": True} if x in curated else {})}
    return give_up


def transcribe_videos(selected, state, no_llm, now, curated=frozenset()):
    """Transcripts for the triaged videos → (done, mark_seen, stop). Failures are counted in the failure
    budget and stay out (not seen) until they hit FAIL_LIMIT, except on a platform where every attempt
    failed (an outage): those add no strikes — but a `curated` (DM) video always takes its strike, else a deleted
    or photo-only share would be retried forever. YouTube 429s are neither failures nor answers: those videos stay
    out (not seen, no strike). One notice when every tried video failed."""
    if no_llm:  # a dry run fetches nothing: the selection is only logged
        return selected, [], None
    ig = [i for i in selected if i["id"].startswith("ig_")]
    yt = [i for i in selected if i["id"].startswith("yt_")]
    done, failed, struck, mark_seen, stop = [], [], [], [], None

    def strikes(platform, d, f, answered=()):
        """`answered`: videos the platform did answer for (skipped/over the whisper cap) — proof it was up."""
        if f and not d and not answered:
            kept = [x for x in f if x in curated]
            log(f"{platform}: all {len(f)} video attempts failed (outage?); "
                f"{f'only the {len(kept)} DM reels struck' if kept else 'no strikes added'}")
            return kept
        return f

    if ig:
        try:
            d, stop, f = instagram.transcribe(ig)
        except Exception as e:
            log("instagram transcribe failed:", e)
            d, f = [], [i["id"] for i in ig]
        done, failed, struck = done + d, failed + f, struck + strikes("instagram", d, f)
    if yt:
        try:
            d, f, skipped, deferred, _rate_limited = youtube_text.transcribe(yt, now=now)  # not seen, no strike
            mark_seen += skipped
        except Exception as e:
            log("youtube transcribe failed:", e)
            d, f, skipped, deferred = [], [i["id"] for i in yt], [], []
        done, failed, struck = done + d, failed + f, struck + strikes("youtube", d, f, skipped + deferred)
    for i in done:
        state["fail_counts"].pop(i["id"], None)
    mark_seen += count_failures(state, struck, now, curated)
    if failed and not done:
        notify("GTA 6 Tips", VIDEO_FAIL_NOTICE.format(tried=len(failed)))
    return done, mark_seen, stop


def notify(title, msg):
    msg = msg.replace('"', "'")
    subprocess.run(["osascript", "-e", f'display notification "{msg}" with title "{title}" sound name "Glass"'],
                   capture_output=True)


def publish_site():
    """Build + push the site. True on success; on failure log, notify and return False."""
    try:
        import site_render
        ok = site_render.publish(log)
    except Exception as e:
        log("site publish failed:", e)
        ok = False
    if not ok:
        log("site publish failed")
        notify("GTA 6 Tips", "site publish failed — see run.log")
    return bool(ok)


def refuser(rules):
    """For enrich.run: a source {name, url} that is opted out is never used (None when nothing is)."""
    return (lambda s: optout.source_matches(rules, s)) if optout.any_rules(rules) else None


def enrich_after_save(stamp, refuse=None):
    """Up to enrich.RUN_LIMIT thin tips (this run's new ones first) get web-sourced steps/body. Never fails the
    run: the tips are already saved and still get published."""
    try:
        enrich.run(TIPS, stamp, log, limit=enrich.RUN_LIMIT, fresh=stamp, refuse=refuse)
    except Exception as e:
        log(f"enrich failed: {e!r}; the saved tips are kept and published")


def prune_saved(rules, label):
    """Prune tips.json as saved (before a job sends or publishes anything) → whether it changed.
    An unreadable store is logged and left alone."""
    if not optout.any_rules(rules):
        return False
    try:
        store, changed = prune_store(tips_store.load(TIPS), rules, label)
    except (OSError, ValueError) as e:
        log("tips.json unreadable:", e)
        return False
    if changed:
        tips_store.save(TIPS, store, tips_store.iso())
    return changed


def enrich_backfill(no_llm, data=None):
    """--enrich-backfill: every eligible tip, enrich.PARALLEL at a time, saved after each batch (resumable via
    enrich_tried), then one publish. No scraping, state.json untouched. Opted-out content is pruned before anything
    is sent, and enrichment never uses an opted-out page (enrich.run refuse=)."""
    rules = optout.rules(data or optout.empty())
    if not no_llm:
        prune_saved(rules, "optout")
    try:
        todo = enrich.pick(tips_store.load(TIPS))
    except (OSError, ValueError) as e:
        log("tips.json unreadable:", e)
        return 1
    if no_llm:
        log(f"--no-llm: {len(todo)} tips eligible for enrichment, none sent; tips.json unchanged")
        return 0
    log(f"enrich backfill: {len(todo)} eligible tips, {enrich.PARALLEL} at a time")
    ok = True
    try:
        res = enrich.run(TIPS, None, log, label="enrich backfill", refuse=refuser(rules))  # None: each batch stamped with its own time
        if res.get("stopped"):  # C15 (an outage, or a usage limit after some calls answered)
            log("enrich backfill: stopped early (outage) — rerun to resume")
            ok = False
    except Exception as e:  # the batches saved so far stay saved and still go out
        log(f"enrich backfill failed: {e!r}; run it again to resume")
        ok = False
    return 0 if publish_site() and ok else 1


TAG_BATCH = 40  # stored tips per --tag-chapters call
TAG_PROMPT = """You tag the tips of a GTA 6 tips library with where they sit in the story. Below is JSON of tips
[{"id","title","body","steps"}]; some hold story spoilers (they are only tagged here, nothing is shown).
For each tip:
""" + CHAPTER_RULE.format(src="tip") + """Output ONE JSON object and nothing else (no markdown, no code fences, no preamble):
{"tags":[{"id":"t-...","chapter":null,"missable":false}]}
Use each id exactly as given. A tip with "chapter": null and "missable": false may be left out; if no tip names a
chapter or a point of no return, output {"tags":[]}.

TIPS:
"""
# The numbers a tip's own text names as chapters: "Chapter 3", "Ch. 3", "ch3" (one number), and a list or range only
# after the plural ("chapters 2 and 3", "Chapters 4-6": the ends). "ch 5" (a channel) or "Chapter 3, 5 safes" never
# name the 5.
CHAPTER_NAMED = re.compile(r"\bchapters\s*(\d{1,2}(?:\s*(?:,|&|-|–|to|and|or)\s*\d{1,2})*)\b"
                           r"|\b(?:chapter|ch\.|ch(?=\d))\s*(\d{1,2})\b", re.I)


def named_chapters(tip):
    """The chapter numbers the tip's title, body and steps name (only its strings count)."""
    steps = tip.get("steps") if isinstance(tip.get("steps"), list) else []
    text = " ".join(x for x in (tip.get("title"), tip.get("body"), *steps) if isinstance(x, str))
    return {int(n) for m in CHAPTER_NAMED.finditer(text) for n in re.findall(r"\d+", m.group(1) or m.group(2))}


def apply_tags(batch, reply, label):
    """One --tag-chapters reply applied to the stored tips of its `batch` (mutated) → (tips changed, chapters dropped),
    or None when the reply is a failure: no {"tags": [...]} in it, or tags of which none names a tip of this batch
    (nothing is changed then). An entry for any other id is ignored. Values are validated like the store's (a chapter
    is an int 1-30, missable only a real true), and a chapter is taken only when the tip's own text names that number
    as a chapter (Claude sees nothing else, so any other chapter is a guess: dropped, and counted when it would have
    been taken). Same rule as a merge: a chapter once set stays, missable once true stays, so a rerun never undoes a
    tag."""
    parsed = salvage(reply, "tags")
    if parsed is None:
        log(f"{label}: unparseable reply:", reply[:300])
        return None
    by_id = {t["id"]: t for t in batch}
    tags = [e for e in parsed["tags"] if isinstance(e, dict) and isinstance(e.get("id"), str) and e["id"] in by_id]
    if parsed["tags"] and not tags:
        log(f"{label}: none of {len(parsed['tags'])} tags names a tip of the batch:", reply[:300])
        return None
    changed, dropped = set(), 0
    for e in tags:
        t = by_id[e["id"]]
        ch = tips_store.chapter(e.get("chapter"))
        if ch is not None and ch not in named_chapters(t):
            dropped += t["chapter"] is None  # a guess that would have been taken
            ch = None
        if t["chapter"] is None and ch is not None:
            t["chapter"] = ch
            changed.add(t["id"])
        if e.get("missable") is True and not t["missable"]:
            t["missable"] = True
            changed.add(t["id"])
    return len(changed), dropped


def tag_chapters(no_llm, data=None):
    """--tag-chapters: every stored tip (spoilers included: only tagged) goes to Claude TAG_BATCH at a time with its id,
    title, body and steps; the reply sets chapter/missable (apply_tags). Saved after each batch, then one publish. No
    scraping, state.json untouched. A failed batch is logged and skipped (its tips unchanged) → exit 1 at the end.
    --no-llm: only says what would be sent. Opted-out content is pruned first (never sent; the publish carries it)."""
    pruned = not no_llm and prune_saved(optout.rules(data or optout.empty()), "optout")
    try:
        store = tips_store.load(TIPS)
    except (OSError, ValueError) as e:
        log("tips.json unreadable:", e)
        return 1
    tips = store["tips"]
    batches = [tips[i:i + TAG_BATCH] for i in range(0, len(tips), TAG_BATCH)]
    if no_llm:
        log(f"--no-llm: {len(tips)} tips would go to Claude in {len(batches)} batches of ≤{TAG_BATCH}; nothing sent, "
            "tips.json unchanged")
        return 0
    if not batches:
        log("tag chapters: no tips; nothing sent")
        return 0 if not pruned or publish_site() else 1
    failed = saved = changed = dropped = 0
    # as last saved (what goes out), not this run's unsaved changes
    with_chapter, missable = sum(t["chapter"] is not None for t in tips), sum(t["missable"] for t in tips)
    ok = True
    try:
        for n, batch in enumerate(batches, 1):
            label = f"tag chapters: batch {n}/{len(batches)}"
            wire_tips = [{"id": t["id"], "title": t["title"], "body": t["body"], "steps": t["steps"]} for t in batch]
            reply = run_claude(TAG_PROMPT + json.dumps(wire_tips, ensure_ascii=False))
            if reply is None:
                log(f"{label}: the claude call failed")
            got = None if reply is None else apply_tags(batch, reply, label)
            if got is None:
                failed += 1
                log(f"{label} failed; its tips are unchanged")
                continue
            tips_store.save(TIPS, store, tips_store.iso())
            saved += 1
            changed, dropped = changed + got[0], dropped + got[1]
            with_chapter, missable = sum(t["chapter"] is not None for t in tips), sum(t["missable"] for t in tips)
            log(f"{label} saved, {got[0]} tips tagged")
    except Exception as e:  # the batches saved so far stay saved and still go out
        log(f"tag chapters failed: {e!r}; the batches saved so far are kept")
        ok = False
    log(f"tag chapters: {changed} tips tagged, {dropped} chapters dropped (the tip names no such chapter), "
        f"{failed}/{len(batches)} batches failed; {with_chapter} tips with a chapter, {missable} missable")
    if not saved:
        log("tag chapters: every batch failed; nothing saved" if ok else "tag chapters: nothing saved")
        if pruned:  # the opt-out removals were saved: they still go out
            publish_site()
        return 1
    return 0 if publish_site() and ok and not failed else 1


def url_kind(url):
    """--catchup: which fetcher reads `url` → ("youtube", id, short) | ("instagram", code, None) | ("article", url,
    None) | ("bad", url, None) for no http(s) url. Only the host and path decide; any other page is an article."""
    try:
        u = urllib.parse.urlsplit(url.strip())
        host = re.sub(r"^(?:www|m)\.", "", (u.hostname or "").lower())
    except ValueError:  # e.g. an unclosed IPv6 bracket
        return "bad", url, None
    if u.scheme.lower() not in ("http", "https") or not host:
        return "bad", url, None
    path = u.path
    if host == "youtube.com" and path.rstrip("/") == "/watch":
        return "youtube", (urllib.parse.parse_qs(u.query).get("v") or [""])[0], False
    m = re.match(r"^/(shorts|live|embed)/([^/?#]+)", path) if host == "youtube.com" else None
    if m:
        return "youtube", m.group(2), m.group(1) == "shorts"
    if host == "youtu.be":
        return "youtube", path.strip("/").split("/")[0], False
    m = re.match(r"^(?:/[A-Za-z0-9._]+)?/(?:reels?|p)/([A-Za-z0-9_-]+)", path) if host == "instagram.com" else None
    if m:
        return "instagram", m.group(1), None
    return "article", url, None


def catchup_items(urls, rules=None):
    """--catchup: each url's text with the existing fetchers (articles.mjs, youtube_text.transcribe,
    instagram mediaInfo + transcribe) → (items, failed urls). A url that fails is logged and left out."""
    items, failed, yt, arts, ig_stop = {}, [], [], [], None
    for url in urls:
        kind, key, short = url_kind(url)
        if kind == "bad":
            log(f"catchup {url}: not an http(s) url; skipped")
            failed.append(url)
        elif kind == "youtube" and youtube_text.VIDEO_ID_RE.match(key or ""):
            if any(i["id"] == "yt_" + key for i in yt):
                continue
            yt.append({"id": "yt_" + key, "platform": "youtube_short" if short else "youtube", "source": "YouTube",
                       "title": "", "text": "", "url": f"https://www.youtube.com/shorts/{key}" if short
                       else f"https://www.youtube.com/watch?v={key}", "channel": None, "channel_id": None,
                       "watched": False, "query": "catchup", "posted": None, "duration": None, "asked": url})
        elif kind == "youtube":
            log(f"catchup {url}: no YouTube video id; skipped")
            failed.append(url)
        elif kind == "instagram" and ig_stop:
            log(f"catchup {url}: instagram stopped for this run ({ig_stop}); skipped")
            failed.append(url)
        elif kind == "instagram":
            try:
                media = instagram.media(key)
                if media is None:
                    raise instagram.CallError("mediaInfo: reel not found")
                item = instagram.media_item(media, "instagram", "catchup")
                if rules and optout.item_matches(rules, item):
                    log(f"catchup {url}: opted out ({item['source']}); skipped")
                    continue
                done, stop, _ = instagram.transcribe([item])
                if stop:
                    raise stop
                if not done:
                    raise instagram.CallError("no transcript")
                items[done[0]["id"]] = {**done[0], "asked": url}
            except (instagram.Stop, instagram.CallError, OSError, subprocess.SubprocessError) as e:
                log(f"catchup {url}: instagram failed: {e}")
                failed.append(url)
                ig_stop = e if isinstance(e, instagram.Stop) else None
        else:
            arts.append(url)
    if yt:  # an old video is wanted here: no age cutoff (now=0), every long video may use whisper
        try:
            done, *_ = youtube_text.transcribe(yt, whisper_cap=len(yt), now=0)
        except Exception as e:
            log(f"catchup: youtube transcribe failed: {e!r}")
            done = []
        got = {i["id"] for i in done}
        items.update({i["id"]: i for i in done})
        for i in yt:
            if i["id"] not in got:
                log(f"catchup {i['asked']}: no transcript")
                failed.append(i["asked"])
    texts = fetch_articles(arts)
    for url in arts:
        text = texts.get(url)
        if not isinstance(text, str) or not text.strip():
            log(f"catchup {url}: no article text")
            failed.append(url)
            continue
        host = (urllib.parse.urlsplit(url).hostname or "").removeprefix("www.")
        title = text.strip().splitlines()[0][:200]  # articles.mjs puts the headline first
        aid = "nw_" + title.lower()[:120]  # news()'s id, so the feed sees it as seen when its headline matches
        if aid in items:  # another url with the same first line (e.g. an h1 that is the site's name)
            log(f"catchup {url}: same headline as {items[aid]['url']}; kept apart under its url")
            aid = "nw_" + url
        items[aid] = {"id": aid, "source": host, "title": title, "text": text, "url": url, "asked": url}
    return [{k: v for k, v in i.items() if k != "asked"} for i in items.values()], failed


def catchup(urls, no_llm, data=None):
    """--catchup URL ...: re-read these sources (no feed scraping), each in a dense call of its own (+ its C5 retry),
    merged into tips.json, these urls marked seen in state.json (nothing else there changes), one publish.
    An opted-out url (or, once fetched, a reel/video of an opted-out account) is skipped with a log line.
    --no-llm: only says what would be fetched and sent. Exit 1 when any url or call failed, or publish failed."""
    rules = optout.rules(data or optout.empty())
    urls = list(dict.fromkeys(urls))
    for url in [u for u in urls if optout.url_matches(rules, u)]:
        log(f"catchup {url}: opted out; skipped")
        urls.remove(url)
    if not urls:
        log("catchup: every url is opted out; nothing fetched or sent")
        if not no_llm and prune_saved(rules, "optout"):  # the stored ones still go
            return 0 if publish_site() else 1
        return 0
    if no_llm:
        for url in urls:
            log(f"catchup: would fetch {url_kind(url)[0]} {url} → 1 dense call")
        log(f"--no-llm: {len(urls)} urls, nothing fetched or sent; tips.json and state unchanged")
        return 0
    pruned = prune_saved(rules, "optout")  # nothing opted out goes to Claude as an existing tip either
    try:
        store = tips_store.load(TIPS)
        state = json.loads(STATE.read_text()) if STATE.exists() else {"seen": {}}
        if not isinstance(state, dict) or not isinstance(state.setdefault("seen", {}), dict):
            raise ValueError("state.json: no seen map")
    except (OSError, ValueError) as e:
        log("tips.json or state.json unreadable:", e)
        return 1
    instagram.new_run()
    items, bad = catchup_items(urls, rules)
    items, dropped = optout.filter_items(rules, items)  # a YouTube video's channel is known only once fetched
    for i in dropped:
        log(f"catchup {i['url']}: opted out ({i['source']}); skipped")
    if not items and not bad:
        log("catchup: every url is opted out; nothing sent")
        return 0 if not pruned or publish_site() else 1  # the removals saved above still go out
    if not items:
        log(f"catchup: none of the {len(urls)} urls could be read; nothing sent")
        if pruned:
            publish_site()
        return 1
    now = time.time()
    stamp = tips_store.iso(dt.datetime.fromtimestamp(now, dt.timezone.utc))
    items = [fit_video(i) if is_video(i) else i for i in items]
    calls = [("dense call", [i]) for i in items]
    tips, sent, failed, _, retry_failed = run_calls(calls, json.loads(json.dumps(store)), stamp, len(calls))
    if failed == len(calls):
        log("catchup: every Claude call failed; nothing saved")
        if pruned:
            publish_site()
        return 1
    store, added, updated = tips_store.merge(store, tips, stamp)
    store, _ = prune_store(store, rules, "optout")
    tips_store.save(TIPS, store, stamp)
    log(f"catchup: {len(sent)}/{len(urls)} urls sent, {len(tips)} tips from Claude, {added} added, {updated} updated, "
        f"{len(store['tips'])} total")
    for i in sent:
        state["seen"][i["id"]] = now
    STATE.write_text(json.dumps(state))
    published = publish_site()
    return 0 if published and not bad and not failed and not retry_failed else 1


def read_optout():
    """data/optout.json → its data, or None when it is corrupt (logged + notified: the caller stops, fail closed)."""
    try:
        return optout.load(OPTOUT)
    except (OSError, ValueError) as e:
        log(f"optout.json unreadable: {e}; nothing collected or changed")
        notify("GTA 6 Tips", "optout.json unreadable — nothing run, see run.log")
        return None


def prune_store(store, rules, label):
    """optout.prune with a log line → (store, changed)."""
    before = {t["id"]: t for t in store["tips"]}
    store, removed, stripped = optout.prune(store, rules)
    for x in removed:
        if optout.enriched_from(rules, before[x]):
            log(f"{label}: tip {x} removed: enriched from opted-out page {before[x]['steps_source']['url']}")
    if removed or stripped:
        log(f"{label}: {len(removed)} tips removed, {stripped} stripped of opted-out sources")
    return store, bool(removed or stripped)


def apply_optout(data, entries, drop_ids, no_llm, label):
    """--optout / --takedown: add `entries` to optout.json, remove the `drop_ids` tips and every tip whose sources are
    all opted out, strip opted-out sources (and a matching steps_source with its steps) from the rest, drop opted-out
    creators from the watchlist, then publish once. --no-llm: print the plan, write nothing."""
    try:
        store = tips_store.load(TIPS)
    except (OSError, ValueError) as e:
        log("tips.json unreadable:", e)
        return 1
    unknown = [x for x in drop_ids if x not in {t["id"] for t in store["tips"]}]
    if unknown:
        log(f"{label}: unknown tip id {', '.join(unknown)}; nothing changed")
        return 1
    if drop_ids:  # each source url of a taken-down tip becomes an exact-source entry, unless another tip cites it
        entries, cited = [], {}
        for t in store["tips"]:
            if t["id"] not in drop_ids:
                for s in t["sources"] + ([t["steps_source"]] if t.get("steps_source") else []):
                    cited.setdefault(optout.source_key(s.get("url")), set()).add(t["id"])
        for s in (s for t in store["tips"] if t["id"] in drop_ids for s in t["sources"]):
            others = cited.get(optout.source_key(s["url"])) if optout.source_key(s["url"]) else None
            if others:  # a megathread or guide page other tips stand on: blocking it is a separate --optout
                log(f"{label}: source {s['url']} shared with {', '.join(sorted(others))}, not blocked — "
                    f"use --optout {s['url']} to block")
                continue
            try:
                entries.append(optout.url_entry(s["url"], site_ok=True))
            except ValueError as e:  # an odd stored link: the tip still goes, the link can't be blocked
                log(f"{label}: source {s['url']!r} not blocked: {e}")
    new_data, fresh = optout.add(data, entries, tips_store.iso())
    rules = optout.rules(new_data)
    pruned, removed, stripped = optout.prune(store, rules, drop_ids)
    watch = creators.load(CREATORS) if CREATORS.exists() else creators.empty()  # no migration from here
    gone = optout.prune_creators(rules, watch)
    titles = {t["id"]: t["title"] for t in store["tips"]}
    for e in fresh:
        log(f"{label}: + {e['kind']} {e['value']}" + "".join(f" {k}={e[k]}" for k in ("channel_id", "name") if k in e))
    for x in removed:
        why = " (removed: enriched from opted-out page)" if optout.enriched_from(
            rules, next(t for t in store["tips"] if t["id"] == x)) else ""
        log(f"{label}: - tip {x} {titles[x]}{why}")
    before = {t["id"]: t for t in store["tips"]}
    for t in pruned["tips"]:  # other tips that lose an opted-out source (a takedown's shared sources stay)
        if t != before[t["id"]]:
            log(f"{label}: ~ tip {t['id']} {t['title']} (opted-out sources stripped)")
    log(f"{label}: {len(fresh)} new entries ({len(entries) - len(fresh)} already listed), {len(removed)} tips removed, "
        f"{stripped} stripped, {len(gone)} watched creators dropped{(' (' + ', '.join(gone) + ')') if gone else ''}")
    if no_llm:
        log("--no-llm: nothing written or published; optout.json, tips.json and creators.json unchanged")
        return 0
    if fresh:
        optout.save(OPTOUT, new_data)
    if removed or stripped:
        tips_store.save(TIPS, pruned, tips_store.iso())
    if gone:
        creators.save(CREATORS, watch)
    return 0 if publish_site() else 1


def optout_cmd(args, data, no_llm):
    """--optout ENTRY ...: every entry is checked before anything else (one bad → exit 1, nothing written); a YouTube
    @handle or channel id is looked up once with yt-dlp (its channel id + name are stored), unless the watchlist
    already knows the channel's name."""
    entries = []
    for arg in args:
        try:
            entries.append(optout.parse_entry(arg))
        except ValueError as e:
            log(f"optout: invalid entry {arg!r}: {e}; nothing changed")
            return 1
    watch = creators.load(CREATORS) if CREATORS.exists() else creators.empty()
    for e in entries:
        known = watch["creators"].get(f"{e['kind']}:{e.get('channel_id') or e['value']}")
        if e["kind"] == "instagram" and isinstance(known, dict) and known.get("id"):
            e["user_id"] = str(known["id"])
        if not e.get("resolve"):
            continue
        if e.get("channel_id") and isinstance(known, dict) and isinstance(known.get("handle"), str) and known["handle"]:
            e["name"] = known["handle"]  # the watchlist's channel name: no lookup needed
            continue
        if no_llm:
            log(f"optout: would look up {e['value']} with yt-dlp: {' '.join(optout.resolve_argv(e['value']))} "
                "(tips and watched creators matched by its channel id or name are not counted below)")
            continue
        try:
            e["channel_id"], name = optout.resolve_channel(e["value"])
        except youtube_text.Failed as err:
            log(f"optout: could not look up YouTube {e['value']}: {err}; nothing changed")
            return 1
        if name:
            e["name"] = name
    return apply_optout(data, entries, (), no_llm, "optout")


def takedown_cmd(ids, data, no_llm):
    """--takedown TIP_ID ...: those tips go, each of their source urls that no other tip cites is opted out (exact
    source), then as --optout."""
    return apply_optout(data, [], list(dict.fromkeys(ids)), no_llm, "takedown")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-llm", action="store_true",
                    help="collect only: log what would go to Claude, change nothing")
    ap.add_argument("--hours", type=float, help="Reddit look-back window (default: since last run + 1h, max 72)")
    one_off = ap.add_mutually_exclusive_group()
    one_off.add_argument("--enrich-backfill", action="store_true",
                         help="no scraping: enrich every eligible tip from the web (resumable), then publish once")
    one_off.add_argument("--catchup", nargs="+", metavar="URL",
                         help="no scraping: re-read these sources, one dense call each, merge, publish once")
    one_off.add_argument("--tag-chapters", action="store_true",
                         help="no scraping: tag every stored tip's chapter/missable with Claude, then publish once")
    one_off.add_argument("--optout", nargs="+", metavar="ENTRY",
                         help="opt out instagram:@user | youtube:UC…/@handle/\"Name\" | domain:site.com | a profile, "
                              "channel or source URL: remove their tips, block them from now on, publish once")
    one_off.add_argument("--takedown", nargs="+", metavar="TIP_ID",
                         help="remove these tips, block each of their source urls no other tip cites, publish once")
    a = ap.parse_args()
    one_off_flag = a.enrich_backfill or a.catchup or a.tag_chapters or a.optout or a.takedown

    def job(no_llm):
        data = read_optout()  # every job honours it (and prunes before it publishes); corrupt → stop
        if data is None:
            return 1
        if a.tag_chapters:
            return tag_chapters(no_llm, data)
        if a.enrich_backfill:
            return enrich_backfill(no_llm, data)
        if a.optout:
            return optout_cmd(a.optout, data, no_llm)
        if a.takedown:
            return takedown_cmd(a.takedown, data, no_llm)
        return catchup(a.catchup, no_llm, data) if a.catchup else collect_and_merge(a, data)

    if a.no_llm:  # a dry run writes nothing, so it never waits for or blocks a real run
        return job(True)
    lock = run_lock()
    if lock is None:
        log("another gta6_tips.py run (a normal run, --enrich-backfill, --catchup, --tag-chapters, --optout or "
            "--takedown) holds the lock; not starting")
        return 1 if one_off_flag else 0
    try:
        return job(False)
    finally:
        lock.close()


def run_lock():
    """One writer of tips.json at a time: the 12h job and --enrich-backfill each save a store they loaded
    minutes earlier, so overlapping runs would overwrite each other. → the held lock file, or None if taken."""
    TIPS.parent.mkdir(parents=True, exist_ok=True)
    f = open(TIPS.parent / ".run.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def collect_and_merge(a, data=None):
    rules = optout.rules(data or optout.empty())
    state = json.loads(STATE.read_text()) if STATE.exists() else {"seen": {}}
    now = time.time()
    state["seen"] = {k: v for k, v in state["seen"].items() if now - v < 14 * 86400}
    # Failure budget {id: {"n": failed runs, "first": first failure}}: pruned like seen (14 days).
    fc = state.get("fail_counts") if isinstance(state.get("fail_counts"), dict) else {}
    state["fail_counts"] = {k: v for k, v in fc.items() if isinstance(v, dict) and isinstance(v.get("n"), int)
                            and isinstance(v.get("first"), (int, float))
                            and (now - v["first"] < 14 * 86400 or v.get("dm") is True)
                            and k not in state["seen"]}
    # DM reels taken (sent, given up or opted out): never pruned, since the chat keeps every old share.
    dm_seen = {x for x in state["dm_seen"] if isinstance(x, str)} if isinstance(state.get("dm_seen"), list) else set()

    hours = a.hours or min(72, (now - state.get("last_run", now - 23 * 3600)) / 3600 + 1)
    log(f"reddit window: {hours:.1f}h")
    items, blocked = [], False
    try:
        r_items, blocked = reddit(hours)
        items += r_items
    except Exception as e:
        log("reddit failed:", e)
    try:
        items += news()
    except Exception as e:
        log("source failed:", e)
    # Watchlist (both platforms). A dry run reads an un-migrated ig_accounts.json without converting it.
    watch = creators.load(CREATORS, IG_ACCOUNTS, migrate=not a.no_llm)
    gone = optout.prune_creators(rules, watch)  # an opted-out creator is not polled (and leaves creators.json)
    if gone:
        log(f"optout: {len(gone)} watched creators not polled ({', '.join(gone)})")
    yt_search, yt_watched, yt_polled = [], [], set()
    try:
        yt_search = youtube(now)
    except Exception as e:
        log("source failed:", e)
    try:
        yt_watched, yt_polled = youtube_watch(watch, now)
    except Exception as e:
        log("youtube watchlist failed:", e)
    items += merge_youtube(yt_search, yt_watched)
    instagram.new_run(relogin=not a.no_llm)
    ig_stop, ig_polled = None, set()
    try:
        ig_items, ig_polled = instagram.collect(set(state["seen"]), creators.ig_accounts(watch), now, is_gta6)
        items += ig_items
    except instagram.Stop as e:
        ig_stop = e
    except Exception as e:
        log("instagram failed:", e)
    # Reels the curator shares by DM are curated: no age/likes/GTA 6/triage/cap filters (opt-outs and seen still apply).
    dm, dm_shared = [], set()
    if not ig_stop:
        try:
            dm, dm_shared = instagram.dm_reels(set(state["seen"]) | dm_seen, fetch=not a.no_llm,
                                    keep=lambda i: not optout.item_matches(rules, i))
        except instagram.Stop as e:  # no more Instagram calls this run: its reels from collect wait too
            ig_stop, ig_polled = e, set()
            items = [i for i in items if not i["id"].startswith("ig_")]
        except Exception as e:
            log("instagram dm failed:", e)
    dm_ids = {i["id"] for i in dm}
    # A DM reel also collected: one item that skips triage. What collect knows wins (its creator/caption are the
    # reel's own; a DM item whose lookup failed knows only the DM's shared_from), the DM fills the gaps.
    also = {i["id"]: i for i in items if i["id"] in dm_ids}
    dm = [{**i, **{k: v for k, v in also.get(i["id"], {}).items() if v not in (None, "")},
           "query": i["query"], "watched": bool(also.get(i["id"], {}).get("watched"))} for i in dm]
    items = [i for i in items if i["id"] not in dm_ids] + dm

    def save_state():
        """state.json, with this run's seen DM reels (and shares seen by another path) added to dm_seen."""
        state["dm_seen"] = sorted(dm_seen | {x for x in dm_ids | dm_shared if x in state["seen"]})
        STATE.write_text(json.dumps(state))
    if blocked:
        notify("GTA 6 Tips", "Reddit wants a captcha — run ~/GTA6-Tips/login.sh")
    items, dropped = optout.filter_items(rules, items)  # before the seen check: never fetched, triaged or sent
    if dropped:
        log(f"optout: {len(dropped)} opted-out items dropped")
    new = [i for i in items if i["id"] not in state["seen"]]
    log(f"total {len(items)}, new {len(new)}")
    add_article_text(new)

    # Videos: rules → one cheap triage call → caps, all before any download or caption fetch. Rejected
    # videos are marked seen; ones over a cap, and any that fail, come back next run.
    dm_new = [i for i in new if i["id"] in dm_ids]  # skip triage and its caps, go first
    videos = [i for i in new if is_video(i) and i["id"] not in dm_ids]
    new = [i for i in new if not is_video(i)]
    mark_seen, done, fails_before = [], [], json.dumps(state["fail_counts"], sort_keys=True)
    mark_seen += [i["id"] for i in dropped if i["id"] in dm_ids]  # else an opted-out share is looked up every run
    tri = None
    if videos:
        try:
            tri = video_triage.triage(videos, now, hit_rate=lambda i: creators.hit_rate(watch, i),
                                      ask=None if a.no_llm else triage_ask)
        except Exception as e:  # a filter bug must not take the other sources down: no video is seen or struck
            log(f"video triage failed: {e!r}; all {len(videos)} videos deferred to a later run")
            notify("GTA 6 Tips", "Video triage failed — no videos this run, see run.log")
    send_max = MAX_VIDEO_CALLS * VIDEOS_PER_CALL - len(dm_new)  # DM reels (≤ DM_MAX) are sent first
    if tri and len(tri.selected) > send_max:  # never fetch what the video calls can't send: lowest rank waits
        log(f"videos: {len(tri.selected) - send_max} over the {send_max} per-run send limit"
            f"{f' (after {len(dm_new)} DM reels)' if dm_new else ''} deferred to a later run")
        tri = tri._replace(selected=tri.selected[:send_max], counts={**tri.counts, "selected": send_max},
                           deferred=tri.deferred + [i["id"] for i in tri.selected[send_max:]])
    selected = dm_new + (tri.selected if tri else [])
    if tri or dm_new:
        done, gave_up, stop = transcribe_videos(selected, state, a.no_llm, now, curated=dm_ids)
        mark_seen += (tri.rejected if tri else []) + gave_up
        done, late = optout.filter_items(rules, done)  # channel learned from the video itself: never sent
        if late:  # seen, so it is not fetched again next run
            log(f"optout: {len(late)} transcribed videos of opted-out creators dropped, not sent")
            mark_seen += [i["id"] for i in late]
        ig_stop = ig_stop or stop
        counts = tri.counts if tri else {"candidates": 0, "rule_kept": 0, "triage_kept": 0}
        log(f"videos: {f'{len(dm_new)} DM reels + ' if dm_new else ''}{counts['candidates']} candidates → "
            f"{counts['rule_kept']} rule-kept → {counts['triage_kept']} triage-kept → "
            f"{len(done) if not a.no_llm else 0} transcribed{' (--no-llm: none fetched)' if a.no_llm else ''}")
    if ig_stop:
        log(f"instagram stopped for this run: {ig_stop}")
        if ig_stop.login_needed:
            notify("GTA 6 Tips", instagram.LOGIN_NOTICE)

    pruned = False  # stored tips lose opted-out content on every run, quiet ones included (then published)
    if optout.any_rules(rules):
        try:
            store, pruned = prune_store(tips_store.load(TIPS), rules, "optout")
        except (OSError, ValueError) as e:
            log("tips.json unreadable:", e)
        if pruned and a.no_llm:
            log("--no-llm: opted-out tips not removed; tips.json unchanged")
        elif pruned:
            tips_store.save(TIPS, store, tips_store.iso())
    if not new and not done:
        log("nothing new")
        if a.no_llm:
            return
        for x in mark_seen:
            state["seen"][x] = now
        state["last_run"] = now
        save_state()
        if gone:
            try:
                creators.save(CREATORS, watch)
            except OSError as e:
                log("watchlist update failed:", e)
        # Retry a build/push that failed on an earlier run (publish is a no-op when nothing changed).
        return 0 if publish_site() else 1
    # Keep the prompt bounded: highest-signal first. Transcribed videos (capped) go in triage order, so the
    # video calls' leftovers are the lowest-ranked; the rest fill up to 250.
    if selected:  # DM reels first, then triage order
        rank = {i["id"]: n for n, i in enumerate(selected)}
        done.sort(key=lambda i: rank.get(i["id"], len(rank)))
    done = [fit_video(i) for i in done]
    new.sort(key=lambda i: (-(i.get("score") or 0), -(i.get("comments") or 0)))
    batch = done + new[:max(0, 250 - len(done))]
    # One tips call per Reddit/news chunk and per few videos: a timeout or overflow costs that call only.
    calls, rest = plan_calls(batch)
    n_text = sum(kind == "chunk" for kind, _ in calls)
    n_dense = sum(kind == "dense call" for kind, _ in calls)
    if a.no_llm:
        for i in batch:
            log(f"  {i['source']}: {i['title'][:100]}")
        log(f"--no-llm: {len(batch)} items in {n_dense} dense calls + {n_text} text chunks + "
            f"{len(calls) - n_text - n_dense} video calls not sent"
            f"{f' (+{len(rest)} over the call limits)' if rest else ''}; tips.json and state unchanged")
        return
    over = [f"{n} {what} over {most} {calls_of}" for n, what, most, calls_of in (
        (sum(not is_video(i) for i in rest), "items", MAX_CHUNKS, "text chunks"),
        (sum(map(is_video, rest)), "videos", MAX_VIDEO_CALLS, "video calls")) if n]
    if over:
        log(f"claude: {' and '.join(over)} not sent; they stay unseen")

    def keep_video_bookkeeping():
        """A failed tips call leaves the batch unseen and last_run as is, but this run's video failure
        counts and given-up/rejected videos are still saved (else a 3-strike video never gets there)."""
        if mark_seen or json.dumps(state["fail_counts"], sort_keys=True) != fails_before or (
                {x for x in dm_shared if x in state["seen"]} - dm_seen):
            for x in mark_seen:
                state["seen"][x] = now
            save_state()

    try:
        store = tips_store.load(TIPS)
    except (OSError, ValueError) as e:
        log("tips.json unreadable:", e)
        notify("GTA 6 Tips", "tips.json unreadable — nothing saved")
        keep_video_bookkeeping()
        return 1
    # Each call is asked against a scratch copy merged so far, so EXISTING (and same_as dedupe) covers earlier
    # calls; the real store gets ONE merge of every call's tips, so a duplicate from a later call stays a
    # same-batch duplicate (it neither confirms an unverified tip nor counts as an update).
    stamp = tips_store.iso(dt.datetime.fromtimestamp(now, dt.timezone.utc))
    tips, sent, failed, text_failed, _ = run_calls(calls, json.loads(json.dumps(store)), stamp)
    if failed == len(calls):
        notify("GTA 6 Tips", "Claude failed — nothing saved, will retry next run")
        keep_video_bookkeeping()
        if gone:
            try:
                creators.save(CREATORS, watch)
            except OSError as e:
                log("watchlist update failed:", e)
        if pruned:  # the opt-out removals were saved: they still go out
            publish_site()
        return 1
    store, added, updated = tips_store.merge(store, tips, stamp)
    store, _ = prune_store(store, rules, "optout")
    tips_store.save(TIPS, store, stamp)
    log(f"tips.json: {len(tips)} from Claude, {added} added, {updated} updated, {len(store['tips'])} total")
    if failed:
        notify("GTA 6 Tips", f"Claude failed on {failed} of {len(calls)} calls — rest saved")

    for i in sent:  # a failed call's items, and the ones over the call limits, stay unseen
        state["seen"][i["id"]] = now
    for x in mark_seen:
        state["seen"][x] = now
    # A failed text chunk keeps the Reddit window reaching back to its posts (leftovers over MAX_CHUNKS are the
    # lowest signal and are cut like the 250 cap); a failed video call loses no post, videos aren't windowed.
    if not text_failed:
        state["last_run"] = now
    save_state()

    # Watchlist (after state.json, so a crash between the two can't count the same tips twice next run):
    # count the videos Claude saw and the tips it took from them (per creator and per query).
    # Time-based drops are only judged for watched creators whose uploads were listed this run.
    sent_videos = [i for i in sent if is_video(i)]
    polled = {"instagram:" + u for u in ig_polled} | yt_polled
    if sent_videos or polled:
        try:
            valid = [t for t in (tips_store.clean_tip(t) for t in tips) if t]
            for change in creators.update(watch, sent_videos, valid, now, polled):
                log(change)
            line = creators.yield_line(sent_videos, valid)
            if line:
                log(line)
            creators.save(CREATORS, watch)
        except Exception as e:
            log("watchlist update failed:", e)
    elif gone:  # opted-out creators leave creators.json even when nothing was sent or polled
        try:
            creators.save(CREATORS, watch)
        except OSError as e:
            log("watchlist update failed:", e)

    enrich_after_save(stamp, refuser(rules))
    if not publish_site():
        return 1
    notify("GTA 6 Tips", f"{added} new tips, {updated} updated")


if __name__ == "__main__":
    sys.exit(main())
