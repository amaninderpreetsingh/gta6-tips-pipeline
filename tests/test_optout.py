"""Opt-out list (optout.py) and its use in gta6_tips: --optout / --takedown, normal runs, --catchup, fail closed.
Every CLI (claude, yt-dlp, api-anything, curl, whisper) and the site publish are stubbed; files live in a temp dir."""
import json, subprocess, sys, tempfile, time, unittest
from pathlib import Path
from unittest import mock

import creators, gta6_tips, instagram, optout, tips_store, youtube_text
from tests.helpers import assert_contract
from tests.test_dense import ARTICLE, REEL, WATCH, DenseMainBase, item_of, media_edge, tip as dense_tip
from tests.test_instagram import NOW, FakeRun, media_info, ok, reel
from tests.test_pipeline import FOUND, IG_TIP, ITEMS, REAL_COLLECT, REPLY, MainBase, VideoBase, old_tip, ytv
from tests.test_youtube import FakeYt

STAMP = "2026-10-31T00:00:00Z"
CHAN = "UC" + "a" * 22      # a well-formed YouTube channel id
OTHER = "UC" + "b" * 22


def tip(n, sources, **kw):
    title = f"Opt-out test tip number {n}"
    t = {"id": tips_store.make_id(title), "title": title, "body": "A body.", "category": "advice",
         "spoiler": False, "hint": None, "unverified": False, "steps": None, "steps_source": None,
         "enrich_tried": None, "chapter": None, "missable": False,
         "sources": [{"name": name, "url": url} for name, url in sources],
         "first_seen": STAMP, "last_seen": STAMP}
    t.update(kw)
    return t


def rules(*args):
    return optout.rules({"entries": [optout.parse_entry(a) for a in args]})


# ---------- optout.py ----------
class ParseTest(unittest.TestCase):
    def test_valid_entries_normalized(self):
        cases = {
            "instagram:@Some.User": {"kind": "instagram", "value": "some.user"},
            "instagram:some_user": {"kind": "instagram", "value": "some_user"},
            "https://www.instagram.com/Some.User/": {"kind": "instagram", "value": "some.user"},
            "https://instagram.com/some.user/reels/": {"kind": "instagram", "value": "some.user"},
            "instagram:https://www.instagram.com/some.user": {"kind": "instagram", "value": "some.user"},
            f"youtube:{CHAN}": {"kind": "youtube", "value": CHAN, "channel_id": CHAN, "resolve": True},
            f"https://www.youtube.com/channel/{CHAN}/videos": {"kind": "youtube", "value": CHAN, "channel_id": CHAN,
                                                                "resolve": True},
            "https://www.youtube.com/@GameGuy": {"kind": "youtube", "value": "@gameguy", "resolve": True},
            "https://m.youtube.com/@GameGuy/shorts": {"kind": "youtube", "value": "@gameguy", "resolve": True},
            "youtube:@GameGuy": {"kind": "youtube", "value": "@gameguy", "resolve": True},
            'youtube:"Game  Guy TV"': {"kind": "youtube", "value": "Game Guy TV", "name": "Game Guy TV"},
            "youtube:Game Guy TV": {"kind": "youtube", "value": "Game Guy TV", "name": "Game Guy TV"},
            "domain:Example.com": {"kind": "domain", "value": "example.com"},
            "domain:www.example.co.uk": {"kind": "domain", "value": "example.co.uk"},
            "domain:https://www.example.com/a/b": {"kind": "domain", "value": "example.com"},
            "https://www.youtube.com/watch?v=aaaaaaaaaaa": {"kind": "url",
                                                            "value": "https://www.youtube.com/watch?v=aaaaaaaaaaa"},
            "https://www.instagram.com/reel/ABC/": {"kind": "url", "value": "https://www.instagram.com/reel/ABC/"},
            "https://www.instagram.com/some.user/reel/ABC/": {"kind": "url",
                                                              "value": "https://www.instagram.com/some.user/reel/ABC/"},
            "https://www.reddit.com/r/GTA6/comments/abc123/title/": {
                "kind": "url", "value": "https://www.reddit.com/r/GTA6/comments/abc123/title/"},
            "  https://site.com/article  ": {"kind": "url", "value": "https://site.com/article"},
            "url:https://site.com/article": {"kind": "url", "value": "https://site.com/article"},
            "https://redd.it/abc123": {"kind": "url", "value": "https://redd.it/abc123"},
        }
        for text, want in cases.items():
            self.assertEqual(optout.parse_entry(text), want, text)

    def test_reddit_links_that_are_no_thread_say_what_to_send(self):
        with self.assertRaisesRegex(ValueError, "share link.*/comments/"):
            optout.parse_entry("https://www.reddit.com/r/GTA6/s/AbCdEf123")
        with self.assertRaisesRegex(ValueError, "only a Reddit thread"):
            optout.parse_entry("https://www.reddit.com/user/foo/")

    def test_invalid_entries_raise(self):
        for bad in ("", "   ", "someone", "@someone", "instagram:", "instagram:bad user", "instagram:@" + "x" * 31,
                    "youtube:", "youtube:@a", "youtube:" + "n" * 101, "domain:", "domain:localhost",
                    "domain:site.com/path", "ftp://site.com/x", "site.com/x", "https://", "http://[bad",
                    "https://site.com/", "https://site.com", "https://www.youtube.com/c/Name",
                    "https://www.youtube.com/user/Name", "https://www.instagram.com/", "facebook:someone",
                    "instagram:https://site.com/x", "youtube:https://www.instagram.com/someone/",
                    "https://www.reddit.com/r/GTA6/s/AbCdEf123", "https://reddit.com/r/GTA6/s/x/",
                    "url:https://www.reddit.com/r/GTA6/s/abc", "https://www.reddit.com/user/foo/",
                    "https://www.reddit.com/r/GTA6/", "url:https://old.reddit.com/u/foo"):
            with self.assertRaises(ValueError, msg=repr(bad)):
                optout.parse_entry(bad)


class SourceKeyTest(unittest.TestCase):
    def test_same_source_same_key(self):
        same = [
            ("https://www.youtube.com/watch?v=aaaaaaaaaaa", "https://youtu.be/aaaaaaaaaaa?si=x",
             "https://m.youtube.com/watch?v=aaaaaaaaaaa&t=30s", "https://www.youtube.com/shorts/aaaaaaaaaaa"),
            ("https://www.instagram.com/reel/ABC/", "https://instagram.com/reel/ABC/?igsh=1",
             "https://www.instagram.com/p/ABC", "https://www.instagram.com/some.user/reel/ABC/",
             "https://instagram.com/Some_User/p/ABC"),
            ("https://www.reddit.com/r/GTA6/comments/abc123/title/", "https://reddit.com/comments/abc123",
             "https://old.reddit.com/r/GTA6/comments/abc123/", "https://redd.it/abc123"),
            ("https://www.site.com/a/", "http://site.com/a", "https://m.site.com/a#top", "https://SITE.com/a//"),
        ]
        for group in same:
            self.assertEqual(len({optout.source_key(u) for u in group}), 1, group)

    def test_different_sources_differ(self):
        self.assertNotEqual(optout.source_key("https://site.com/a"), optout.source_key("https://site.com/A"))
        self.assertNotEqual(optout.source_key("https://site.com/a?p=1"), optout.source_key("https://site.com/a?p=2"))
        self.assertIsNone(optout.source_key("not a url"))
        # a video id inside some other site's link is not that video
        self.assertNotEqual(optout.source_key("https://site.com/x?u=youtube.com/watch?v=aaaaaaaaaaa"), "yt_aaaaaaaaaaa")


class MatchTest(unittest.TestCase):
    def test_sources(self):
        r = rules("instagram:@baduser", "domain:badsite.com", "https://www.reddit.com/r/GTA6/comments/bad1/x/",
                  "https://www.youtube.com/watch?v=bbbbbbbbbbb", "youtube:Bad Channel")
        hits = [("Instagram: @BadUser", "https://www.instagram.com/reel/X1/"),
                ("x", "https://www.instagram.com/baduser/"),
                ("badsite.com", "https://www.badsite.com/guide"),
                ("x", "https://news.badsite.com/guide"),
                ("r/GTA6", "https://reddit.com/comments/bad1"),
                ("YouTube: Someone", "https://youtu.be/bbbbbbbbbbb"),
                ("YouTube: bad channel", "https://www.youtube.com/watch?v=ccccccccccc"),
                ("YouTube - Bad Channel", "https://www.youtube.com/watch?v=ccccccccccc"),
                ("Instagram @baduser", "https://www.instagram.com/reel/X2/"),
                ("@BadUser on Instagram", "https://www.instagram.com/reel/X3/"),
                ("x", "https://www.instagram.com/baduser/reel/X5/")]
        misses = [("Instagram: @gooduser", "https://www.instagram.com/reel/X1/"),
                  ("notbadsite.com", "https://notbadsite.com/guide"),
                  ("r/GTA6", "https://reddit.com/comments/good1"),
                  ("YouTube: Good Channel", "https://www.youtube.com/watch?v=ccccccccccc"),
                  ("Bad Channel", "https://site.com/a"),   # a bare name is not the pipeline's "YouTube: x" shape
                  ("baduser", "https://site.com/b"),
                  ("Instagram @baduser2", "https://www.instagram.com/reel/X4/"),
                  ("@baduser on TikTok", "https://site.com/c"),
                  ("x", "https://www.instagram.com/gooduser/reel/X6/")]
        for name, url in hits:
            self.assertTrue(optout.source_matches(r, {"name": name, "url": url}), (name, url))
        for name, url in misses:
            self.assertFalse(optout.source_matches(r, {"name": name, "url": url}), (name, url))

    def test_items(self):
        r = optout.rules({"entries": [
            {"kind": "instagram", "value": "baduser", "user_id": "99"},
            {"kind": "youtube", "value": "@badguy", "channel_id": CHAN, "name": "Bad Guy"},
            {"kind": "domain", "value": "badsite.com"},
            {"kind": "url", "value": "https://www.reddit.com/comments/bad1"}]})
        hits = [{"id": "ig_1", "username": "BadUser", "source": "Instagram: @BadUser", "url": "https://instagram.com/reel/1/"},
                {"id": "ig_2", "username": "renamed", "user_id": "99", "source": "Instagram: @renamed",
                 "url": "https://instagram.com/reel/2/"},
                {"id": "yt_ccccccccccc", "channel_id": CHAN, "channel": "New Name", "source": "YouTube: New Name",
                 "url": "https://www.youtube.com/watch?v=ccccccccccc"},
                {"id": "yt_ddddddddddd", "channel_id": None, "channel": "bad guy", "source": "YouTube: bad guy",
                 "url": "https://www.youtube.com/watch?v=ddddddddddd"},
                {"id": "nw_x", "source": "badsite.com", "url": "https://www.badsite.com/a"},
                {"id": "rd_bad1", "source": "r/GTA6", "url": "https://www.reddit.com/r/GTA6/comments/bad1/t/"}]
        misses = [{"id": "ig_3", "username": "good", "user_id": "1", "source": "Instagram: @good",
                   "url": "https://instagram.com/reel/3/"},
                  {"id": "yt_eeeeeeeeeee", "channel_id": OTHER, "channel": "Good", "source": "YouTube: Good",
                   "url": "https://www.youtube.com/watch?v=eeeeeeeeeee"},
                  {"id": "nw_y", "source": "goodsite.com", "url": "https://goodsite.com/a"},
                  {"id": "rd_good1", "source": "r/GTA6", "url": "https://www.reddit.com/comments/good1"}] + ITEMS
        for i in hits:
            self.assertTrue(optout.item_matches(r, i), i)
        for i in misses:
            self.assertFalse(optout.item_matches(r, i), i)
        self.assertEqual(optout.filter_items(r, hits + misses), (misses, hits))

    def test_hand_written_channel_entry_without_channel_id(self):
        r = optout.rules({"entries": [{"kind": "youtube", "value": CHAN}]})
        self.assertTrue(optout.item_matches(r, {"id": "yt_ccccccccccc", "channel_id": CHAN, "channel": "X",
                                                "source": "YouTube: X", "url": "https://youtu.be/ccccccccccc"}))
        self.assertTrue(optout.creator_matches(r, f"youtube:{CHAN}", {"platform": "youtube", "id": CHAN}))
        self.assertTrue(optout.source_matches(r, {"name": "x", "url": f"https://www.youtube.com/channel/{CHAN}"}))

    def test_empty_rules_match_nothing(self):
        r = optout.rules(optout.empty())
        self.assertFalse(optout.any_rules(r))
        self.assertFalse(optout.item_matches(r, ITEMS[0]))
        self.assertFalse(optout.source_matches(r, {"name": "r/GTA6", "url": ITEMS[0]["url"]}))

    def test_creators(self):
        r = optout.rules({"entries": [{"kind": "instagram", "value": "baduser"},
                                      {"kind": "youtube", "value": CHAN, "channel_id": CHAN}]})
        watch = {"queries": {}, "creators": {
            "instagram:baduser": {"platform": "instagram", "handle": "baduser", "id": "5", "status": "watching"},
            "instagram:good": {"platform": "instagram", "handle": "good", "id": "6", "status": "watching"},
            f"youtube:{CHAN}": {"platform": "youtube", "handle": "Bad", "id": CHAN, "status": "candidate"},
            f"youtube:{OTHER}": {"platform": "youtube", "handle": "Good", "id": OTHER, "status": "watching"}}}
        self.assertEqual(optout.prune_creators(r, watch), ["instagram:baduser", f"youtube:{CHAN}"])
        self.assertEqual(set(watch["creators"]), {"instagram:good", f"youtube:{OTHER}"})


class PruneTest(unittest.TestCase):
    def test_removed_stripped_and_enriched_from_opted_out_page_removed_contract_holds(self):
        only_bad = tip(1, [("Instagram: @baduser", "https://www.instagram.com/reel/B1/")])
        mixed = tip(2, [("Instagram: @baduser", "https://www.instagram.com/reel/B2/"),
                        ("r/GTA6", "https://www.reddit.com/comments/ok2")])
        steps = tip(3, [("r/GTA6", "https://www.reddit.com/comments/ok3"), ("badsite.com", "https://badsite.com/g")],
                    steps=["One", "Two"], steps_source={"name": "badsite.com", "url": "https://badsite.com/g"})
        clean = tip(4, [("r/GTA6", "https://www.reddit.com/comments/ok4")], steps=["One", "Two"],
                    steps_source={"name": "Game8", "url": "https://game8.co/g"})
        store = {"updated": STAMP, "tips": [only_bad, mixed, steps, clean]}
        before = json.dumps(store)
        out, removed, stripped = optout.prune(store, rules("instagram:@baduser", "domain:badsite.com"))
        self.assertEqual(json.dumps(store), before)  # pure
        # steps: its steps_source (and so maybe its body) came from an opted-out page → the whole tip goes
        self.assertEqual(removed, [only_bad["id"], steps["id"]])
        self.assertEqual(stripped, 1)
        by = {t["id"]: t for t in out["tips"]}
        self.assertEqual(by[mixed["id"]]["sources"], [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/ok2"}])
        self.assertEqual(by[clean["id"]], clean)
        self.assertTrue(optout.enriched_from(rules("domain:badsite.com"), steps))
        self.assertFalse(optout.enriched_from(rules("domain:badsite.com"), clean))
        assert_contract(self, out)

    def test_a_tip_without_sources_is_left_alone(self):
        bare = tip(9, [])
        store = {"updated": STAMP, "tips": [bare]}
        self.assertEqual(optout.prune(store, rules("domain:x.com")), (store, [], 0))

    def test_drop_ids_and_nothing_to_do(self):
        a, b = tip(1, [("r/GTA6", "https://www.reddit.com/comments/a")]), tip(2, [("r/GTA6", "https://reddit.com/comments/b")])
        store = {"updated": STAMP, "tips": [a, b]}
        self.assertEqual(optout.prune(store, optout.rules(optout.empty())), (store, [], 0))
        out, removed, stripped = optout.prune(store, optout.rules(optout.empty()), {a["id"]})
        self.assertEqual((removed, stripped, [t["id"] for t in out["tips"]]), ([a["id"]], 0, [b["id"]]))


class FileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "data" / "optout.json"

    def test_missing_is_empty_and_save_round_trips_atomically(self):
        self.assertEqual(optout.load(self.path), {"entries": []})
        data, fresh = optout.add(optout.empty(), [optout.parse_entry("instagram:@a"), optout.parse_entry("domain:b.com"),
                                                  optout.parse_entry("instagram:A")], STAMP)
        self.assertEqual(fresh, [{"kind": "instagram", "value": "a", "added": STAMP},
                                 {"kind": "domain", "value": "b.com", "added": STAMP}])
        optout.save(self.path, data)
        self.assertEqual(optout.load(self.path), data)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])  # no temp file left behind

    def test_duplicates_ignored_by_identity(self):
        data, _ = optout.add(optout.empty(), [
            {"kind": "youtube", "value": "@guy", "channel_id": CHAN, "name": "Guy"},
            {"kind": "url", "value": "https://www.youtube.com/watch?v=aaaaaaaaaaa"}], STAMP)
        again, fresh = optout.add(data, [{"kind": "youtube", "value": CHAN, "channel_id": CHAN, "resolve": True},
                                         {"kind": "url", "value": "https://youtu.be/aaaaaaaaaaa"},
                                         {"kind": "youtube", "value": "Guy", "name": "Guy"}], "2027-01-01T00:00:00Z")
        self.assertEqual(fresh, [{"kind": "youtube", "value": "Guy", "name": "Guy", "added": "2027-01-01T00:00:00Z"}])
        self.assertEqual(again["entries"][:2], data["entries"])

    def test_corrupt_or_invalid_raises(self):
        self.path.parent.mkdir(parents=True)
        for bad in ("{", "[]", '{"entries": {}}', '{"entries": [1]}', '{"entries": [{"kind": "x", "value": "a"}]}',
                    '{"entries": [{"kind": "instagram", "value": ""}]}',
                    '{"entries": [{"kind": "instagram", "value": "bad user"}]}',
                    '{"entries": [{"kind": "domain", "value": "nodot"}]}',
                    '{"entries": [{"kind": "url", "value": "not a url"}]}',
                    '{"entries": [{"kind": "youtube", "value": "@x", "channel_id": "nope"}]}',
                    '{"entries": [{"kind": "youtube", "value": "x", "name": 5}]}'):
            self.path.write_text(bad)
            with self.assertRaises(ValueError, msg=bad):
                optout.load(self.path)
        self.path.write_bytes(b"\xff\xfe")
        with self.assertRaises(ValueError):
            optout.load(self.path)


def ytdlp_reply(data=None, code=0, stderr=""):
    calls = []

    def run(argv, **kw):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, code, stdout=json.dumps(data) if data is not None else "", stderr=stderr)
    return run, calls


class ResolveTest(unittest.TestCase):
    def test_handle_resolved_with_one_listing_call(self):
        run, calls = ytdlp_reply({"id": CHAN, "channel_id": CHAN, "channel": "Game Guy", "entries": [{}]})
        with mock.patch.object(youtube_text.subprocess, "run", run):
            self.assertEqual(optout.resolve_channel("@gameguy"), (CHAN, "Game Guy"))
        self.assertEqual(calls, [[youtube_text.YTDLP, "--flat-playlist", "--playlist-end", "1", "-J", "--socket-timeout",
                                  "30", "https://www.youtube.com/@gameguy/videos"]])
        self.assertEqual(calls[0], optout.resolve_argv("@gameguy"))
        run, calls = ytdlp_reply({"id": CHAN, "uploader": "Up"})
        with mock.patch.object(youtube_text.subprocess, "run", run):
            self.assertEqual(optout.resolve_channel(CHAN), (CHAN, "Up"))
        self.assertEqual(calls[0][-1], f"https://www.youtube.com/channel/{CHAN}/videos")

    def test_shorts_only_channel_resolved_from_its_shorts_tab(self):
        calls = []

        def run(argv, **kw):
            calls.append(argv[-1])
            if argv[-1].endswith("/videos"):
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: This channel does not have a videos tab")
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"channel_id": CHAN, "channel": "Shorty"}),
                                               stderr="")
        with mock.patch.object(youtube_text.subprocess, "run", run):
            self.assertEqual(optout.resolve_channel("@shorty"), (CHAN, "Shorty"))
        self.assertEqual(calls, ["https://www.youtube.com/@shorty/videos", "https://www.youtube.com/@shorty/shorts"])
        self.assertEqual(optout.resolve_argv("@shorty", "shorts")[-1], "https://www.youtube.com/@shorty/shorts")

    def test_failures_raise(self):
        for data, code in (({"channel": "x"}, 0), (None, 0), ({"id": CHAN}, 1), ([1], 0)):
            run, _ = ytdlp_reply(data, code, "ERROR: x")
            with mock.patch.object(youtube_text.subprocess, "run", run), self.assertRaises(youtube_text.Failed):
                optout.resolve_channel("@gameguy")
        run, _ = ytdlp_reply({"channel_id": OTHER})  # a listing of another channel
        with mock.patch.object(youtube_text.subprocess, "run", run), self.assertRaises(youtube_text.Failed):
            optout.resolve_channel(CHAN)


# ---------- gta6_tips --optout / --takedown ----------
BAD_IG = tip(1, [("Instagram: @baduser", "https://www.instagram.com/reel/B1/")])
MIXED = tip(2, [("Instagram: @baduser", "https://www.instagram.com/reel/B2/"), ("r/GTA6", "https://www.reddit.com/comments/ok2")])
STEPS = tip(3, [("r/GTA6", "https://www.reddit.com/comments/ok3")], steps=["One", "Two"],
            steps_source={"name": "badsite.com", "url": "https://www.badsite.com/guide"})
CLEAN = tip(4, [("r/GTA6", "https://www.reddit.com/comments/ok4"), ("GameSpot", "https://www.gamespot.com/a")])
YT = tip(5, [("YouTube: Game Guy", "https://www.youtube.com/watch?v=ggggggggggg")])


class CommandBase(MainBase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.dir.name)
        self.optout_file = self.root / "data" / "optout.json"
        self.creators_file = self.root / "data" / "creators.json"
        tips_store.save(self.tips, {"updated": None, "tips": [dict(t) for t in (BAD_IG, MIXED, STEPS, CLEAN, YT)]}, STAMP)
        creators.save(self.creators_file, {"queries": {}, "creators": {
            "instagram:baduser": {"platform": "instagram", "handle": "baduser", "id": "55", "status": "watching"},
            "instagram:good": {"platform": "instagram", "handle": "good", "id": "66", "status": "watching"}}})
        self.yt = FakeChannel({"@gameguy": (CHAN, "Game Guy")})

    def files(self):
        return {p.name: p.read_bytes() for p in (self.tips, self.optout_file, self.creators_file, self.state) if p.exists()}

    def run_cmd(self, *argv):
        with mock.patch.object(sys, "argv", ["gta6_tips.py", *argv]), \
                mock.patch.object(gta6_tips, "log") as log, \
                mock.patch.object(youtube_text.subprocess, "run", self.yt), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=AssertionError("claude called")), \
                mock.patch("builtins.print"):
            code = gta6_tips.main()
        self.logged = [" ".join(map(str, c.args)) for c in log.call_args_list]
        return code

    def stored(self):
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        return {t["id"]: t for t in store["tips"]}

    def entries(self):
        return json.loads(self.optout_file.read_text())["entries"]


class FakeChannel:
    """yt-dlp for channel lookups only: {"@handle" | "UC...": (channel id, name)}; anything else fails the test."""

    def __init__(self, channels, fail=False):
        self.channels, self.fail, self.calls = channels, fail, []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        assert argv[0] == youtube_text.YTDLP and "--flat-playlist" in argv, argv
        target = argv[-1].split("youtube.com/", 1)[1].rsplit("/videos", 1)[0].replace("channel/", "")
        if self.fail or target not in self.channels:
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: [youtube:tab] does not exist")
        cid, name = self.channels[target]
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({"id": cid, "channel_id": cid, "channel": name}),
                                           stderr="")


class OptoutCommandTest(CommandBase):
    def test_entries_added_tips_pruned_creators_dropped_published_once(self):
        code = self.run_cmd("--optout", "instagram:@BadUser", "domain:badsite.com", "https://www.youtube.com/@GameGuy")
        self.assertEqual(code, 0)
        got = [{k: v for k, v in e.items() if k != "added"} for e in self.entries()]
        self.assertEqual(got, [{"kind": "instagram", "value": "baduser", "user_id": "55"},
                               {"kind": "domain", "value": "badsite.com"},
                               {"kind": "youtube", "value": "@gameguy", "channel_id": CHAN, "name": "Game Guy"}])
        self.assertTrue(all(tips_store._ISO.fullmatch(e["added"]) for e in self.entries()))
        self.assertEqual(self.yt.calls, [optout.resolve_argv("@gameguy")])
        tips = self.stored()
        # BAD_IG and YT: every source out; STEPS: enriched from an opted-out page
        self.assertEqual(set(tips), {MIXED["id"], CLEAN["id"]})
        self.assertEqual(tips[MIXED["id"]]["sources"], [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/ok2"}])
        self.assertEqual(tips[CLEAN["id"]], CLEAN)
        self.assertIn(f"optout: - tip {STEPS['id']} {STEPS['title']} (removed: enriched from opted-out page)", self.logged)
        self.assertEqual(set(json.loads(self.creators_file.read_text())["creators"]), {"instagram:good"})
        self.publish.assert_called_once()
        self.assertIn("optout: 3 new entries (0 already listed), 3 tips removed, 1 stripped, 1 watched creators dropped "
                      "(instagram:baduser)", self.logged)
        self.assertFalse(self.state.exists())

    def test_duplicates_ignored_and_rerun_changes_nothing_but_publishes(self):
        self.assertEqual(self.run_cmd("--optout", "instagram:@baduser"), 0)
        first = self.files()
        self.assertEqual(self.run_cmd("--optout", "https://www.instagram.com/BadUser/", "instagram:baduser"), 0)
        self.assertEqual(self.files(), first)
        self.assertEqual(len(self.entries()), 1)
        self.assertEqual(self.publish.call_count, 2)
        self.assertIn("optout: 0 new entries (2 already listed), 0 tips removed, 0 stripped, 0 watched creators dropped",
                      self.logged)

    def test_one_invalid_entry_writes_nothing(self):
        before = self.files()
        self.assertEqual(self.run_cmd("--optout", "instagram:@baduser", "bogus-entry"), 1)
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()
        self.assertEqual(self.yt.calls, [])
        self.assertTrue(any(l.startswith("optout: invalid entry 'bogus-entry'") for l in self.logged), self.logged)

    def test_handle_lookup_failure_writes_nothing(self):
        before = self.files()
        self.yt.fail = True
        self.assertEqual(self.run_cmd("--optout", "instagram:@baduser", "youtube:@gameguy"), 1)
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()

    def test_channel_id_named_from_watchlist_without_lookup(self):
        watch = json.loads(self.creators_file.read_text())
        watch["creators"][f"youtube:{CHAN}"] = {"platform": "youtube", "handle": "Game Guy", "id": CHAN,
                                               "status": "watching"}
        creators.save(self.creators_file, watch)
        self.assertEqual(self.run_cmd("--optout", f"youtube:{CHAN}"), 0)
        self.assertEqual(self.yt.calls, [])
        self.assertEqual([(e["channel_id"], e["name"]) for e in self.entries()], [(CHAN, "Game Guy")])
        self.assertNotIn(YT["id"], self.stored())
        self.assertNotIn(f"youtube:{CHAN}", json.loads(self.creators_file.read_text())["creators"])

    def test_no_llm_prints_plan_writes_nothing_no_lookup(self):
        before = self.files()
        self.assertEqual(self.run_cmd("--optout", "instagram:@baduser", "youtube:@gameguy", "--no-llm"), 0)
        self.assertEqual(self.files(), before)
        self.assertFalse(self.optout_file.exists())
        self.publish.assert_not_called()
        self.assertEqual(self.yt.calls, [])
        self.assertIn("optout: would look up @gameguy with yt-dlp: " + " ".join(optout.resolve_argv("@gameguy")) +
                      " (tips and watched creators matched by its channel id or name are not counted below)", self.logged)
        self.assertIn(f"optout: - tip {BAD_IG['id']} {BAD_IG['title']}", self.logged)
        self.assertIn(f"optout: ~ tip {MIXED['id']} {MIXED['title']} (opted-out sources stripped)", self.logged)
        self.assertIn("optout: 2 new entries (0 already listed), 1 tips removed, 1 stripped, 1 watched creators dropped "
                      "(instagram:baduser)", self.logged)

    def test_held_lock_writes_nothing(self):
        before = self.files()
        held = gta6_tips.run_lock()
        try:
            self.assertEqual(self.run_cmd("--optout", "instagram:@baduser"), 1)
            self.assertEqual(self.run_cmd("--takedown", CLEAN["id"]), 1)
        finally:
            held.close()
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()
        self.assertTrue(any("--optout or --takedown) holds the lock" in l for l in self.logged), self.logged)

    def test_unreadable_tips_writes_nothing(self):
        self.tips.write_text("{broken")
        before = self.files()
        self.assertEqual(self.run_cmd("--optout", "instagram:@baduser"), 1)
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()

    def test_flags_are_mutually_exclusive(self):
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            self.run_cmd("--optout", "instagram:@x", "--takedown", CLEAN["id"])


class TakedownCommandTest(CommandBase):
    def test_tips_removed_sources_blocked_others_stripped_published_once(self):
        shares = tip(6, [("GameSpot", "https://gamespot.com/a/"), ("r/GTA6", "https://www.reddit.com/comments/ok6")])
        store = tips_store.load(self.tips)
        store["tips"].append(shares)
        tips_store.save(self.tips, store, STAMP)
        self.assertEqual(self.run_cmd("--takedown", CLEAN["id"], CLEAN["id"]), 0)
        # gamespot.com/a is also cited by `shares`: not blocked, said so; only CLEAN's own source is blocked
        self.assertEqual([(e["kind"], e["value"]) for e in self.entries()], [("url", "https://www.reddit.com/comments/ok4")])
        self.assertIn(f"takedown: source https://www.gamespot.com/a shared with {shares['id']}, not blocked — "
                      "use --optout https://www.gamespot.com/a to block", self.logged)
        tips = self.stored()
        self.assertNotIn(CLEAN["id"], tips)
        self.assertEqual(tips[shares["id"]], shares)
        self.assertEqual(set(tips), {BAD_IG["id"], MIXED["id"], STEPS["id"], YT["id"], shares["id"]})
        self.publish.assert_called_once()
        self.assertEqual(set(json.loads(self.creators_file.read_text())["creators"]), {"instagram:baduser", "instagram:good"})

    def test_source_shared_through_a_steps_source_not_blocked(self):
        guide = "https://www.badsite.com/guide"
        taken = tip(10, [("r/GTA6", "https://www.reddit.com/comments/own10"), ("badsite.com", guide)])
        store = tips_store.load(self.tips)
        store["tips"].append(taken)
        tips_store.save(self.tips, store, STAMP)
        self.assertEqual(self.run_cmd("--takedown", taken["id"]), 0)
        self.assertEqual([e["value"] for e in self.entries()], ["https://www.reddit.com/comments/own10"])
        self.assertEqual(self.stored()[STEPS["id"]], STEPS)  # its steps_source is that guide page: untouched

    def test_unknown_id_writes_nothing(self):
        before = self.files()
        self.assertEqual(self.run_cmd("--takedown", CLEAN["id"], "t-00000000"), 1)
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()
        self.assertIn("takedown: unknown tip id t-00000000; nothing changed", self.logged)

    def test_no_llm_writes_nothing(self):
        before = self.files()
        self.assertEqual(self.run_cmd("--takedown", CLEAN["id"], "--no-llm"), 0)
        self.assertEqual(self.files(), before)
        self.publish.assert_not_called()
        self.assertIn(f"takedown: - tip {CLEAN['id']} {CLEAN['title']}", self.logged)

    def test_home_page_source_still_blocked_exactly(self):
        home = tip(7, [("site", "https://site.com")])
        store = tips_store.load(self.tips)
        store["tips"].append(home)
        tips_store.save(self.tips, store, STAMP)
        self.assertEqual(self.run_cmd("--takedown", home["id"]), 0)
        self.assertEqual([e["value"] for e in self.entries()], ["https://site.com"])
        self.assertEqual(optout.load(self.optout_file), json.loads(self.optout_file.read_text()))  # loads back


    def test_unblockable_source_link_tip_still_removed(self):
        odd = tip(8, [("odd", "https://[odd")])
        store = tips_store.load(self.tips)
        store["tips"].append(odd)
        tips_store.save(self.tips, store, STAMP)
        self.assertEqual(self.run_cmd("--takedown", odd["id"]), 0)
        self.assertNotIn(odd["id"], self.stored())
        self.assertFalse(self.optout_file.exists())  # nothing blockable: the list stays as it was
        self.assertTrue(any(l.startswith("takedown: source 'https://[odd' not blocked") for l in self.logged), self.logged)
        self.publish.assert_called_once()


class CorruptOptoutTest(CommandBase):
    def test_every_job_fails_closed_without_touching_files(self):
        self.optout_file.write_text('{"entries": [{"kind": "instagram"}]}')
        before = self.files()
        for argv in ((), ("--optout", "instagram:@x"), ("--takedown", CLEAN["id"]), ("--catchup", ARTICLE),
                     ("--no-llm",), ("--optout", "instagram:@x", "--no-llm"), ("--tag-chapters",),
                     ("--enrich-backfill",)):
            self.notes.clear()
            self.assertEqual(self.run_cmd(*argv), 1, argv)
            self.assertEqual(self.notes, ["optout.json unreadable — nothing run, see run.log"], argv)
            self.assertEqual(self.files(), before, argv)
        self.assertEqual(self.enrich_prompts, [])
        gta6_tips.reddit.assert_not_called()
        gta6_tips.news.assert_not_called()
        gta6_tips.instagram.collect.assert_not_called()
        self.publish.assert_not_called()
        self.assertTrue(any(l.startswith("optout.json unreadable:") for l in self.logged), self.logged)


class TagChaptersOptoutTest(CommandBase):
    def test_opted_out_tips_pruned_before_any_is_sent_then_published_once(self):
        optout.save(self.optout_file, optout.add(optout.empty(), [optout.parse_entry("instagram:@baduser")], STAMP)[0])
        sent = []

        def claude(payload, *a, **kw):
            sent.append(payload)
            return '{"tags": []}'
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--tag-chapters"]), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=claude), \
                mock.patch.object(gta6_tips, "log"), mock.patch("builtins.print"):
            self.assertEqual(gta6_tips.main(), 0)
        self.assertTrue(sent)
        self.assertFalse(any(BAD_IG["title"] in p or "reel/B2" in p for p in sent))
        self.assertNotIn(BAD_IG["id"], self.stored())
        self.publish.assert_called_once()


# ---------- normal runs ----------
def save_optout(path, *args, **resolved):
    entries = [{**optout.parse_entry(a), **resolved.get(a, {})} for a in args]
    optout.save(path, optout.add(optout.empty(), entries, STAMP)[0])


class RunTest(MainBase):
    """Reddit/news items and the stored tips in a normal run."""

    def setUp(self):
        super().setUp()
        self.optout_file = Path(self.dir.name) / "data" / "optout.json"

    def test_opted_out_items_dropped_before_seen_article_text_and_claude(self):
        save_optout(self.optout_file, "domain:gamespot.com")
        with mock.patch.object(gta6_tips, "log") as log:
            code, rc = self.run_main(REPLY_RD)
        self.assertFalse(code)
        sent = [i["id"] for c in rc.call_args_list for i in json.loads(c.args[0].split("DATA:\n", 1)[1])]
        self.assertEqual(sent, ["rd_aaa"])
        gta6_tips.add_article_text.assert_called_once()
        self.assertEqual([i["id"] for i in gta6_tips.add_article_text.call_args.args[0]], ["rd_aaa"])
        self.assertEqual(set(json.loads(self.state.read_text())["seen"]), {"rd_aaa"})
        self.assertIn("optout: 1 opted-out items dropped", [" ".join(map(str, c.args)) for c in log.call_args_list])

    def test_nothing_new_run_prunes_and_publishes(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
        save_optout(self.optout_file, "instagram:@baduser")
        self.state.write_text(json.dumps({"seen": {"rd_aaa": time.time(), "nw_gamespot tips": time.time()}}))
        code, rc = self.run_main(REPLY)
        self.assertEqual(code, 0)
        rc.assert_not_called()
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual([t["id"] for t in store["tips"]], [CLEAN["id"]])
        self.publish.assert_called_once_with(gta6_tips.log)

    def test_tip_enriched_from_a_page_opted_out_later_removed_on_a_quiet_run(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(STEPS), dict(CLEAN)]}, STAMP)
        save_optout(self.optout_file, "domain:badsite.com")
        self.state.write_text(json.dumps({"seen": {"rd_aaa": time.time(), "nw_gamespot tips": time.time()}}))
        with mock.patch.object(gta6_tips, "log") as log:
            self.assertEqual(self.run_main(REPLY)[0], 0)
        self.assertEqual([t["id"] for t in json.loads(self.tips.read_text())["tips"]], [CLEAN["id"]])
        self.assertIn(f"optout: tip {STEPS['id']} removed: enriched from opted-out page https://www.badsite.com/guide",
                      [" ".join(map(str, c.args)) for c in log.call_args_list])
        self.publish.assert_called_once()

    def test_no_llm_run_prunes_nothing(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
        save_optout(self.optout_file, "instagram:@baduser")
        before = self.tips.read_bytes()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--no-llm"]):
            self.run_main(REPLY)
        self.assertEqual(self.tips.read_bytes(), before)
        self.publish.assert_not_called()

    def test_merged_tips_pruned_again_before_save(self):
        """A Claude tip that names an opted-out creator for an allowed url never reaches the store."""
        save_optout(self.optout_file, "instagram:@baduser")
        reply = json.dumps({"tips": [{"title": "Sneaky tip", "body": "B.", "category": "advice", "spoiler": False,
                                      "hint": None, "sources": [{"name": "Instagram: @baduser",
                                                                 "url": "https://www.reddit.com/comments/aaa"}]}]})
        self.run_main(reply)
        self.assertEqual(json.loads(self.tips.read_text())["tips"], [])
        self.assertFalse(any("Sneaky tip" in p for p in self.enrich_prompts))  # gone before enrichment reads the store

    def test_claude_failure_still_publishes_pruned_store(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
        save_optout(self.optout_file, "instagram:@baduser")
        code, _ = self.run_main(None)
        self.assertEqual(code, 1)
        self.assertEqual([t["id"] for t in json.loads(self.tips.read_text())["tips"]], [CLEAN["id"]])
        self.publish.assert_called_once()

    def test_enrichment_citing_an_opted_out_page_takes_nothing(self):
        save_optout(self.optout_file, "domain:ign.com")
        self.enrich_answer = json.dumps(FOUND)  # cites https://www.ign.com/wikis/gta-6/shops
        at_publish = []
        self.publish.side_effect = lambda log: at_publish.append(json.loads(self.tips.read_text())) or True
        self.assertFalse(self.run_main(REPLY)[0])
        self.assertTrue(self.enrich_prompts)
        tip = {t["title"]: t for t in at_publish[0]["tips"]}["Rob low-security shops first"]
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/aaa"])
        self.assertEqual((tip["steps"], tip["steps_source"]), (None, None))
        self.assertRegex(tip["enrich_tried"], r"^\d{4}-")  # tried, nothing taken: never retried
        assert_contract(self, at_publish[0])

    def test_enrichment_citing_an_opted_out_creator_by_name_takes_nothing_tip_kept(self):
        """The url is allowed, the cited name is an opted-out account: nothing is taken and the tip (nothing of its own
        is opted out) stays, not retried."""
        save_optout(self.optout_file, "instagram:@baduser")
        cited = {**FOUND, "source_name": "Instagram: @baduser", "source_url": "https://www.allowed.com/guide"}
        for argv, kept in ((["gta6_tips.py"], tips_store.make_id("Rob low-security shops first")),
                           (["gta6_tips.py", "--enrich-backfill"], old_tip(0)["id"])):
            tips_store.save(self.tips, {"updated": None, "tips": [old_tip(0)]}, STAMP)
            self.state.write_text(json.dumps({"seen": {}}))
            self.enrich_answer = json.dumps(cited)
            self.enrich_prompts.clear()
            at_publish = []
            self.publish.side_effect = lambda log: at_publish.append(json.loads(self.tips.read_text())) or True
            with mock.patch.object(sys, "argv", argv):
                self.run_main(REPLY)
            self.assertTrue(self.enrich_prompts and at_publish, argv)
            by = {t["id"]: t for t in at_publish[-1]["tips"]}
            self.assertIn(kept, by, argv)
            self.assertEqual((by[kept]["steps"], by[kept]["steps_source"]), (None, None), argv)
            self.assertNotIn("https://www.allowed.com/guide", [x["url"] for x in by[kept]["sources"]], argv)
            self.assertRegex(by[kept]["enrich_tried"], r"^\d{4}-", argv)
            assert_contract(self, at_publish[-1])

    def test_enrichment_body_from_opted_out_page_never_taken(self):
        save_optout(self.optout_file, "domain:ign.com")
        self.enrich_answer = json.dumps({**FOUND, "body": "A much longer body copied from the opted-out guide page."})
        self.run_main(REPLY)
        tip = {t["title"]: t for t in json.loads(self.tips.read_text())["tips"]}["Rob low-security shops first"]
        self.assertEqual(tip["body"], "Low security shops have no armed guards.")
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/aaa"])

    def test_enrichment_prompt_leaves_opted_out_urls_out(self):
        tips_store.save(self.tips, {"updated": None, "tips": [
            old_tip(0, sources=[{"name": "r/GTA6", "url": "https://www.reddit.com/comments/old0"},
                                {"name": "IGN", "url": "https://www.ign.com/x"}])]}, STAMP)
        self.enrich_answer = '{"steps": null}'
        # a pruned store never holds it; the prompt filter is checked on enrich.prompt itself
        r = optout.rules({"entries": [{"kind": "domain", "value": "ign.com"}]})
        t = tips_store.load(self.tips)["tips"][0]
        self.assertNotIn("ign.com", gta6_tips.enrich.prompt(t, gta6_tips.refuser(r)))
        self.assertIn("ign.com", gta6_tips.enrich.prompt(t))
        self.assertIsNone(gta6_tips.refuser(optout.rules(optout.empty())))

    def test_backfill_prunes_before_publish_and_fails_closed(self):
        tips_store.save(self.tips, {"updated": None, "tips": [old_tip(0)]}, STAMP)
        save_optout(self.optout_file, "domain:ign.com")
        self.enrich_answer = json.dumps(FOUND)
        at_publish = []
        self.publish.side_effect = lambda log: at_publish.append(json.loads(self.tips.read_text())) or True
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]):
            self.assertFalse(self.run_main(REPLY)[0])
        self.assertEqual([s["url"] for s in at_publish[0]["tips"][0]["sources"]], ["https://www.reddit.com/comments/old0"])
        self.assertIsNone(at_publish[0]["tips"][0]["steps_source"])
        self.optout_file.write_text("{broken")
        before = self.tips.read_bytes()
        self.enrich_prompts.clear()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]):
            self.assertEqual(self.run_main(REPLY)[0], 1)
        self.assertEqual((self.tips.read_bytes(), self.enrich_prompts, self.publish.call_count), (before, [], 1))

    def test_backfill_never_sends_an_opted_out_tip(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), old_tip(0)]}, STAMP)
        save_optout(self.optout_file, "instagram:@baduser")  # added by hand: nothing pruned yet
        self.enrich_answer = '{"steps": null}'
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]):
            self.assertFalse(self.run_main(REPLY)[0])
        self.assertTrue(self.enrich_prompts)
        self.assertFalse(any(BAD_IG["title"] in p for p in self.enrich_prompts))
        self.assertNotIn(BAD_IG["id"], {t["id"] for t in json.loads(self.tips.read_text())["tips"]})

    def test_busy_run_with_nothing_polled_saves_watchlist_without_opted_out_creators(self):
        cfile = Path(self.dir.name) / "data" / "creators.json"
        creators.save(cfile, {"queries": {}, "creators": {
            "youtube:" + CHAN: {"platform": "youtube", "handle": "Bad", "id": CHAN, "status": "candidate"}}})
        save_optout(self.optout_file, f"youtube:{CHAN}")
        self.assertFalse(self.run_main(REPLY_RD)[0])  # new Reddit tips, no video sent, nothing polled
        self.assertEqual(json.loads(cfile.read_text())["creators"], {})

    def test_failed_run_saves_watchlist_without_opted_out_creators(self):
        cfile = Path(self.dir.name) / "data" / "creators.json"
        creators.save(cfile, {"queries": {}, "creators": {
            "youtube:" + CHAN: {"platform": "youtube", "handle": "Bad", "id": CHAN, "status": "candidate"}}})
        save_optout(self.optout_file, f"youtube:{CHAN}")
        self.assertEqual(self.run_main(None)[0], 1)  # every Claude call fails
        self.assertEqual(json.loads(cfile.read_text())["creators"], {})

    def test_quiet_run_saves_watchlist_without_opted_out_creators(self):
        cfile = Path(self.dir.name) / "data" / "creators.json"
        creators.save(cfile, {"queries": {}, "creators": {
            "youtube:" + CHAN: {"platform": "youtube", "handle": "Bad", "id": CHAN, "status": "candidate"},
            "youtube:" + OTHER: {"platform": "youtube", "handle": "Good", "id": OTHER, "status": "candidate"}}})
        save_optout(self.optout_file, f"youtube:{CHAN}")
        self.state.write_text(json.dumps({"seen": {"rd_aaa": time.time(), "nw_gamespot tips": time.time()}}))
        self.assertEqual(self.run_main(REPLY)[0], 0)
        self.assertEqual(set(json.loads(cfile.read_text())["creators"]), {"youtube:" + OTHER})

    def test_empty_optout_file_changes_nothing(self):
        optout.save(self.optout_file, optout.empty())
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG)]}, STAMP)
        self.state.write_text(json.dumps({"seen": {"rd_aaa": time.time(), "nw_gamespot tips": time.time()}}))
        before = self.tips.read_bytes()
        self.assertEqual(self.run_main(REPLY)[0], 0)
        self.assertEqual(self.tips.read_bytes(), before)


REPLY_RD = json.dumps({"tips": [{"title": "Rob low-security shops first", "body": "No armed guards.",
                                 "category": "money", "spoiler": False, "hint": None,
                                 "sources": [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/aaa"}]}]})


class InstagramRunTest(MainBase):
    """The real instagram.collect + transcribe with FakeRun: an opted-out account is never polled or downloaded."""

    def setUp(self):
        super().setUp()
        self.root = Path(self.dir.name)
        for p in (mock.patch.object(gta6_tips.instagram, "collect", REAL_COLLECT),
                  mock.patch.object(gta6_tips.time, "time", return_value=NOW),
                  mock.patch.object(instagram.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def test_opted_out_account_not_polled_its_reels_never_downloaded_nor_watched(self):
        creators.save(self.root / "data" / "creators.json", {"queries": {}, "creators": {
            "instagram:baduser": {"platform": "instagram", "handle": "baduser", "id": "55", "status": "watching"},
            "instagram:pro": {"platform": "instagram", "handle": "pro", "id": "77", "status": "watching"}}})
        save_optout(self.root / "data" / "optout.json", "instagram:@BadUser")
        polled = []

        def user_reels(a):
            polled.append(a["user_id"])
            return ok([])
        api = {"mediaInfo": media_info, "userReels": user_reels,
               "keywordSearch": lambda a: ok([reel("bad1", user="baduser"), reel("good1", user="gamer")])
               if a["q"] == "gta 6 tips" else ok([])}
        fake = FakeRun(api)
        with mock.patch.object(instagram.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(gta6_tips, "run_claude", return_value=json.dumps({"tips": [IG_TIP]})) as rc:
            code = gta6_tips.main()
        self.assertFalse(code)
        self.assertEqual(polled, ["77"])  # baduser's userReels never called
        media = [c[4] for c in fake.calls if c[0] == instagram.API and c[3] == "mediaInfo"]
        self.assertEqual(media, ["code=good1"])  # never downloaded
        self.assertFalse(any("bad1" in " ".join(c) for c in fake.calls if c[0] != instagram.API or c[3] != "keywordSearch"))
        sent = [i["id"] for c in rc.call_args_list for i in json.loads(c.args[0].split("DATA:\n", 1)[1])]
        self.assertNotIn("ig_bad1", sent)
        self.assertIn("ig_good1", sent)
        saved = json.loads((self.root / "data" / "creators.json").read_text())["creators"]
        self.assertNotIn("instagram:baduser", saved)  # dropped, and not re-added as a candidate
        self.assertIn("instagram:gamer", saved)
        self.assertNotIn("ig_bad1", json.loads(self.state.read_text())["seen"])


class YouTubeRunTest(VideoBase):
    """The real triage + youtube_text with FakeYt: an opted-out channel is never listed, captioned or downloaded."""

    def test_opted_out_channel_not_listed_its_videos_never_fetched(self):
        creators.save(self.creators_file, {"queries": {}, "creators": {
            f"youtube:{CHAN}": {"platform": "youtube", "handle": "Bad Guy", "id": CHAN, "status": "watching"},
            f"youtube:{OTHER}": {"platform": "youtube", "handle": "Good", "id": OTHER, "status": "watching"}}})
        save_optout(self.root / "data" / "optout.json", f"youtube:{CHAN}", "https://www.youtube.com/watch?v=xxxxxxxxxxx",
                    **{f"youtube:{CHAN}": {"name": "Bad Guy"}})
        videos = [ytv("aaaaaaaaaaa", channel="Bad Guy", channel_id=CHAN), ytv("bbbbbbbbbbb", channel="bad guy", channel_id=None),
                  ytv("xxxxxxxxxxx", channel="Good", channel_id=OTHER), ytv("ggggggggggg", channel="Good", channel_id=OTHER)]
        code, rc = self.run_yt(videos, json.dumps({"tips": []}), default={"auto": ["en"]})
        self.assertFalse(code)
        listed = [c[-1] for c in self.fake.calls if "--flat-playlist" in c]
        self.assertEqual(sorted(listed), [f"https://www.youtube.com/channel/{OTHER}/shorts",
                                          f"https://www.youtube.com/channel/{OTHER}/videos"])
        fetched = [c[-1] for c in self.fake.calls if "--flat-playlist" not in c and c[0] == youtube_text.YTDLP]
        self.assertEqual(fetched, ["https://www.youtube.com/watch?v=ggggggggggg"])
        self.assertEqual(set(self.sent(rc)) & {"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb", "yt_xxxxxxxxxxx"}, set())
        self.assertIn("yt_ggggggggggg", self.sent(rc))
        self.assertNotIn(f"youtube:{CHAN}", json.loads(self.creators_file.read_text())["creators"])
        self.assertIn("optout: 3 opted-out items dropped", self.logged)


class LateChannelTest(VideoBase):
    def test_video_whose_channel_is_known_only_after_fetch_is_never_sent(self):
        save_optout(self.root / "data" / "optout.json", 'youtube:"Bad Guy"')
        anon = {**ytv("aaaaaaaaaaa"), "channel": None, "channel_id": None, "source": "YouTube"}
        fake = FakeYt(videos={"aaaaaaaaaaa": {"auto": ["en"], "channel": "Bad Guy", "channel_id": CHAN}},
                      default={"auto": ["en"]})
        code, rc = self.run_yt([anon, ytv("ggggggggggg", channel="Good", channel_id=OTHER)], json.dumps({"tips": []}),
                               fake=fake)
        self.assertFalse(code)
        self.assertNotIn("yt_aaaaaaaaaaa", self.sent(rc))
        self.assertIn("yt_ggggggggggg", self.sent(rc))
        self.assertIn("yt_aaaaaaaaaaa", self.state_json()["seen"])  # not fetched again next run
        self.assertIn("optout: 1 transcribed videos of opted-out creators dropped, not sent", self.logged)
        saved = json.loads(self.creators_file.read_text())["creators"]
        self.assertNotIn("youtube:" + CHAN, saved)


# ---------- --catchup ----------
class CatchupOptoutTest(DenseMainBase):
    """test_dense.CatchupTest's harness: api-anything, yt-dlp, articles.mjs and claude stubbed, no feed scraping."""

    def setUp(self):
        super().setUp()
        self.articles = {ARTICLE: "GTA 6 guide: 25 things to do first\nStep one words."}
        self.api = {"mediaInfo": lambda args: ok([media_edge(args["code"])])}
        self.fetched = []
        for name in ("reddit", "news", "youtube", "youtube_watch", "add_article_text"):
            p = mock.patch.object(gta6_tips, name, side_effect=AssertionError(f"{name} scraped"))
            p.start()
            self.addCleanup(p.stop)

    def fetch_articles(self, urls):
        self.fetched.append(list(urls))
        return {u: self.articles[u] for u in urls if u in self.articles}

    def run_catchup(self, urls, no_llm=False):
        self.fake, self.payloads = FakeRun(api=self.api, fallback=FakeYt(default={"auto": ["en"]})), []

        def answer(payload, *a, **k):
            self.payloads.append(payload)
            i = item_of(payload)
            return json.dumps({"tips": [dense_tip(f"Tip {k} from {i['id']}", i["url"]) for k in range(20)]})

        argv = ["gta6_tips.py", "--catchup", *urls] + (["--no-llm"] if no_llm else [])
        with mock.patch.object(subprocess, "run", self.fake), \
                mock.patch.object(gta6_tips, "fetch_articles", side_effect=self.fetch_articles), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=answer), \
                mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"):
            return gta6_tips.main()

    def test_opted_out_urls_and_accounts_skipped_rest_processed(self):
        save_optout(Path(self.dir.name) / "data" / "optout.json", "https://youtu.be/aaaaaaaaaaa", "instagram:@pro")
        self.state.write_text(json.dumps({"seen": {}}))
        code = self.run_catchup([WATCH, REEL, ARTICLE])
        self.assertEqual(code, 0)
        self.assertEqual([item_of(p)["id"] for p in self.payloads], ["nw_gta 6 guide: 25 things to do first"])
        self.assertFalse(any("aaaaaaaaaaa" in " ".join(c) for c in self.fake.calls), "opted-out video fetched")
        self.assertEqual(self.fake.videos, [])  # @pro's reel: mediaInfo only, never downloaded
        self.assertIn(f"catchup {WATCH}: opted out; skipped", self.logged)
        self.assertIn("catchup https://www.instagram.com/reel/RCODE1/: opted out (Instagram: @pro); skipped", self.logged)
        self.assertEqual(set(json.loads(self.state.read_text())["seen"]), {"nw_gta 6 guide: 25 things to do first"})
        self.publish.assert_called_once()

    def test_video_of_opted_out_channel_dropped_once_its_channel_is_known(self):
        save_optout(Path(self.dir.name) / "data" / "optout.json", 'youtube:"Chan"')  # FakeYt's info: channel "Chan"
        self.assertEqual(self.run_catchup([WATCH, ARTICLE]), 0)
        self.assertEqual([item_of(p)["id"] for p in self.payloads], ["nw_gta 6 guide: 25 things to do first"])
        self.assertIn("catchup https://www.youtube.com/watch?v=aaaaaaaaaaa: opted out (YouTube: Chan); skipped",
                      self.logged)

    def test_opted_out_stored_tip_not_sent_as_existing(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
        save_optout(Path(self.dir.name) / "data" / "optout.json", "instagram:@baduser")
        self.state.write_text(json.dumps({"seen": {}}))
        self.assertEqual(self.run_catchup([ARTICLE]), 0)
        self.assertTrue(self.payloads)
        self.assertFalse(any(BAD_IG["id"] in p for p in self.payloads))
        self.assertTrue(any(CLEAN["id"] in p for p in self.payloads))

    def test_pruned_store_published_even_when_nothing_is_sent(self):
        out = Path(self.dir.name) / "data" / "optout.json"
        save_optout(out, "instagram:@baduser", "instagram:@pro")
        self.state.write_text(json.dumps({"seen": {}}))
        for urls, code in (([REEL], 0),                               # @pro's reel: opted out, nothing sent
                           (["https://www.unreadable.com/x"], 1)):    # nothing could be read
            tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
            self.publish.reset_mock()
            self.assertEqual(self.run_catchup(urls), code, urls)
            self.assertEqual(self.payloads, [], urls)
            self.assertEqual([t["id"] for t in json.loads(self.tips.read_text())["tips"]], [CLEAN["id"]], urls)
            self.publish.assert_called_once()

    def test_every_url_opted_out_still_prunes_and_publishes_stored_tips(self):
        tips_store.save(self.tips, {"updated": None, "tips": [dict(BAD_IG), dict(CLEAN)]}, STAMP)
        save_optout(Path(self.dir.name) / "data" / "optout.json", "instagram:@baduser", "domain:site.com")
        self.assertEqual(self.run_catchup([ARTICLE]), 0)
        self.assertEqual((self.payloads, self.fetched), ([], []))
        self.assertEqual([t["id"] for t in json.loads(self.tips.read_text())["tips"]], [CLEAN["id"]])
        self.publish.assert_called_once()

    def test_every_url_opted_out_does_nothing(self):
        save_optout(Path(self.dir.name) / "data" / "optout.json", "domain:site.com")
        self.assertEqual(self.run_catchup([ARTICLE]), 0)
        self.assertEqual((self.payloads, self.fetched), ([], []))
        self.assertFalse(self.tips.exists())
        self.publish.assert_not_called()

    def test_no_llm_skips_opted_out(self):
        save_optout(Path(self.dir.name) / "data" / "optout.json", "domain:site.com")
        self.assertEqual(self.run_catchup([ARTICLE, WATCH], no_llm=True), 0)
        self.assertIn(f"catchup {ARTICLE}: opted out; skipped", self.logged)
        self.assertFalse(any(l.startswith("catchup: would fetch article") for l in self.logged), self.logged)


if __name__ == "__main__":
    unittest.main()
