import json, os, subprocess, tempfile, unittest
from pathlib import Path
from unittest import mock

import gta6_tips, instagram

NOW = 1_800_000_000  # fixed "now" (unix seconds)
DAY = 86400


def reel(code, user="gamer", likes=5000, age_days=1, caption="GTA 6 tip: rob the pier shop at night",
         media_type=2, product_type="clips", **extra):
    return {"username": user, "user_id": f"id_{user}", "full_name": user.title(), "code": code,
            "like_count": likes, "comment_count": 12, "taken_at": NOW - int(age_days * DAY),
            "media_type": media_type, "product_type": product_type, "caption": caption, **extra}


def user_reel(code, likes=50, age_days=1, caption="new video", plays=900):
    return {"code": code, "play_count": plays, "like_count": likes, "comment_count": 3,
            "taken_at": NOW - int(age_days * DAY), "caption": caption}


def ok(data):
    return {"ok": True, "class": "ok", "data": data, "tier": 1, "ms": 5}


class FakeRun:
    """Stands in for subprocess.run: api-anything / curl / ffmpeg / whisper-cli only.
    Anything else is a test failure (no real subprocess ever runs)."""

    def __init__(self, api=None, curl_fail=(), ffmpeg_fail=(), whisper_fail=(), transcript="Go to the pier. ",
                 on_login=None, login_code=0, fallback=None):
        self.fallback = fallback        # callable(argv, **kw) for other CLIs (e.g. the yt-dlp fake)
        self.api = api or {}            # op -> dict reply | callable(args) -> dict reply
        self.on_login, self.login_code, self.logins = on_login, login_code, []
        self.curl_fail, self.ffmpeg_fail, self.whisper_fail = set(curl_fail), set(ffmpeg_fail), set(whisper_fail)
        self.transcript = transcript
        self.calls, self.videos, self.tmpdirs = [], [], []
        self._code = None

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        exe = argv[0]
        if exe == instagram.API and argv[1] == "login":
            self.logins.append(list(argv))
            if self.on_login:
                self.on_login(self)
            return subprocess.CompletedProcess(argv, self.login_code, stdout="imported\n", stderr="")
        if exe == instagram.API:
            assert argv[1:3] == ["call", "instagram"], argv
            op, args = argv[3], dict(a.split("=", 1) for a in argv[4:])
            reply = self.api.get(op, {"ok": False, "class": "input", "reason": f"unknown op {op}"})
            reply = reply(args) if callable(reply) else reply
            if op == "mediaInfo":
                self._code = args["code"]
            return subprocess.CompletedProcess(argv, 0 if reply.get("ok") else 1, stdout=json.dumps(reply) + "\n",
                                               stderr="")
        if exe == instagram.CURL:
            out = argv[argv.index("-o") + 1]
            self.videos.append(out)
            self.tmpdirs.append(os.path.dirname(out))
            if self._code in self.curl_fail:
                return subprocess.CompletedProcess(argv, 22, stdout="", stderr="curl: (22) 403")
            Path(out).write_bytes(b"\x00video")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if exe == instagram.FFMPEG:
            assert Path(argv[argv.index("-i") + 1]).exists(), "ffmpeg ran without the video"
            if self._code in self.ffmpeg_fail:
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="Invalid data")
            Path(argv[-1]).write_bytes(b"RIFFwav")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if exe == instagram.WHISPER:
            if self._code in self.whisper_fail:
                raise subprocess.TimeoutExpired(argv, 600)
            return subprocess.CompletedProcess(argv, 0, stdout=f"\n {self.transcript} {self._code}\n", stderr="")
        if self.fallback:
            self.calls.pop()
            return self.fallback(argv, **kw)
        raise AssertionError(f"unexpected subprocess: {argv}")

    def ops(self):
        return [c[3] for c in self.calls if c[0] == instagram.API and c[1] == "call"]


def clip_edge(code, url=None):
    versions = [{"width": 720, "height": 1280, "url": url or f"https://scontent.cdninstagram.com/{code}.mp4?sig=1"},
                {"width": 480, "height": 854, "url": f"https://scontent.cdninstagram.com/{code}-480.mp4"}]
    return {"node": {"media": {"code": code, "pk": "123", "taken_at": NOW, "video_versions": versions}},
            "cursor": "c"}


def media_info(args):
    """Real shape (coordinator live check): a clips feed led by the requested reel."""
    return ok([clip_edge(args["code"]), clip_edge("someoneelse")])


class Quiet(unittest.TestCase):
    def setUp(self):
        for p in (mock.patch("builtins.print"), mock.patch.object(instagram.time, "sleep")):
            self.slept = p.start()
            self.addCleanup(p.stop)
        instagram.new_run()


class CallTest(Quiet):
    def run_call(self, stdout, code=0):
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="next: something")
        with mock.patch.object(instagram.subprocess, "run", return_value=done) as run:
            return instagram.call("keywordSearch", q="gta 6 tips"), run

    def test_argv(self):
        data, run = self.run_call(json.dumps(ok([1])))
        self.assertEqual(data, [1])
        self.assertEqual(run.call_args.args[0],
                         ["/opt/homebrew/bin/api-anything", "call", "instagram", "keywordSearch", "q=gta 6 tips"])

    def test_auth_blocked_rate_stop(self):
        for cls in ("auth", "blocked", "rate"):
            instagram.new_run()
            with mock.patch.object(instagram.subprocess, "run", return_value=subprocess.CompletedProcess(
                    [], 1, stdout=json.dumps({"ok": False, "class": cls, "reason": "x"}), stderr="")) as run:
                with self.assertRaises(instagram.Stop) as e:
                    instagram.call("keywordSearch", q="gta 6 tips")
            self.assertEqual(e.exception.login_needed, cls != "rate")
            # auth/blocked: call, session re-import, one retry; rate: no re-import
            self.assertEqual(run.call_count, 3 if cls != "rate" else 1, cls)

    def auth_then(self, after_login, login_code=0):
        state = {"reply": {"ok": False, "class": "auth", "reason": "login required"}}

        def flip(fake):
            state["reply"] = after_login
        fake = FakeRun({"keywordSearch": lambda a: state["reply"]}, on_login=flip, login_code=login_code)
        with mock.patch.object(instagram.subprocess, "run", fake):
            try:
                return instagram.call("keywordSearch", q="gta 6 tips"), fake
            except instagram.Stop as e:
                return e, fake

    def test_reimport_then_success(self):
        data, fake = self.auth_then(ok([1]))
        self.assertEqual(data, [1])
        self.slept.assert_called_once_with(2.0)  # the retry is spaced like any other call
        self.assertEqual(fake.logins, [["/opt/homebrew/bin/api-anything", "login", "instagram",
                                        "--profile", "Chrome/Default"]])
        self.assertEqual(fake.ops(), ["keywordSearch", "keywordSearch"])

    def test_reimport_then_still_auth_stops(self):
        for login_code in (0, 1):
            instagram.new_run()
            err, fake = self.auth_then({"ok": False, "class": "auth"}, login_code)
            self.assertIsInstance(err, instagram.Stop)
            self.assertTrue(err.login_needed)
            self.assertEqual((len(fake.logins), fake.ops()), (1, ["keywordSearch", "keywordSearch"]))

    def test_no_reimport_when_run_disables_it(self):
        instagram.new_run(relogin=False)
        err, fake = self.auth_then(ok([1]))
        self.assertIsInstance(err, instagram.Stop)
        self.assertEqual((fake.logins, fake.ops()), ([], ["keywordSearch"]))

    def test_reimport_only_once_per_run(self):
        self.auth_then(ok([1]))
        err, fake = self.auth_then(ok([1]))  # same run: a second auth stops at once
        self.assertIsInstance(err, instagram.Stop)
        self.assertEqual((fake.logins, fake.ops()), ([], ["keywordSearch"]))
        instagram.new_run()
        data, fake = self.auth_then(ok([2]))
        self.assertEqual((data, len(fake.logins)), ([2], 1))

    def test_other_failures_are_call_errors(self):
        for out in ('{"ok": false, "class": "drift"}', '{"ok": false, "class": "input"}', "garbage", ""):
            with self.assertRaises(instagram.CallError):
                self.run_call(out, 1)
        with mock.patch.object(instagram.subprocess, "run", side_effect=FileNotFoundError("no cli")):
            with self.assertRaises(instagram.CallError):
                instagram.call("userReels", user_id="1")

    def test_rows_list_nested_and_columns(self):
        self.assertEqual(instagram.rows([{"a": 1}, [{"a": 2}, [{"a": 3}]], "x"]), [{"a": 1}, {"a": 2}, {"a": 3}])
        self.assertEqual(instagram.rows({"columns": ["a", "b"], "rows": [[1, 2], [3, 4]]}),
                         [{"a": 1, "b": 2}, {"a": 3, "b": 4}])
        self.assertEqual(instagram.rows({"video_url": "u"}), [{"video_url": "u"}])
        self.assertEqual(instagram.rows(None), [])


class CollectTest(Quiet):
    def collect(self, api, accounts=None, seen=()):
        fake, sleep = FakeRun(api), mock.Mock()
        with mock.patch.object(instagram.subprocess, "run", fake):
            out, self.polled = instagram.collect(set(seen), accounts or {}, NOW, gta6_tips.is_gta6, sleep=sleep)
        return out, fake, sleep

    def test_keyword_search_filters(self):
        search = ok([
            reel("good"),
            reel("old", age_days=15),
            reel("lowlikes", likes=999),
            reel("photo", media_type=1, product_type="feed"),
            reel("carousel", media_type=8, product_type="carousel_container"),
            reel("gta5", caption="GTA 5 online money glitch"),
            reel("offtopic", caption="best pasta recipe"),
            reel("seen1"),
            reel("good"),  # same reel from another search
            reel("nodate", taken_at=None),
        ])
        out, fake, _ = self.collect({"keywordSearch": search}, seen={"ig_seen1"})
        self.assertEqual([i["id"] for i in out], ["ig_good"])
        self.assertEqual(fake.ops(), ["keywordSearch"] * 5)
        qs = [c[4] for c in fake.calls]
        self.assertEqual(qs, ["q=gta 6 tips", "q=gta 6 tricks", "q=gta 6 secrets", "q=gta 6 glitch", "q=gta vi guide"])
        self.assertEqual(out[0], {
            "id": "ig_good", "platform": "instagram", "source": "Instagram: @gamer",
            "title": "GTA 6 tip: rob the pier shop at night",
            "text": "GTA 6 tip: rob the pier shop at night", "url": "https://www.instagram.com/reel/good/",
            "score": 5000, "comments": 12, "plays": None, "username": "gamer", "user_id": "id_gamer",
            "watched": False, "query": "gta 6 tips", "posted": NOW - DAY, "duration": None})

    def test_query_tag_duration_and_watch_wins(self):
        accounts = {"pro": {"user_id": "77", "status": "watching"}}
        reels = lambda a: ok([user_reel("both", likes=10), {**user_reel("dur"), "video_duration": 31.5}])
        search = lambda a: ok([reel("both", user="pro")]) if a["q"] == "gta 6 glitch" else \
            ok([reel("k1")]) if a["q"] == "gta vi guide" else ok([])
        out, _, _ = self.collect({"userReels": reels, "keywordSearch": search}, accounts)
        by = {i["id"]: i for i in out}
        self.assertEqual(by["ig_both"]["query"], "watch")  # listed by the watched account first
        self.assertEqual(by["ig_k1"]["query"], "gta vi guide")
        self.assertEqual(by["ig_dur"]["duration"], 31.5)

    def test_columns_rows_shape(self):
        r = reel("cr")
        cols = list(r)
        out, _, _ = self.collect({"keywordSearch": ok({"columns": cols, "rows": [[r[c] for c in cols]]})})
        self.assertEqual([i["id"] for i in out], ["ig_cr"])

    def test_title_first_caption_line_120_chars(self):
        cap = "\n  GTA 6 " + "x" * 200 + "\nsecond line"
        out, _, _ = self.collect({"keywordSearch": ok([reel("long", caption=cap)])})
        self.assertEqual(out[0]["title"], ("GTA 6 " + "x" * 200)[:120])
        self.assertEqual(len(out[0]["title"]), 120)

    def test_watched_accounts_polled_and_exempt(self):
        accounts = {"pro": {"user_id": "77", "status": "watching"},
                    "maybe": {"user_id": "88", "status": "candidate"},
                    "gone": {"user_id": "99", "status": "dropped"}}

        def reels(args):
            self.assertEqual(args, {"user_id": "77"})
            return ok([user_reel("w1", likes=10, caption="no keywords here"), user_reel("w2", likes=20),
                       user_reel("wold", age_days=20)])
        search = ok([reel("big", likes=90000), reel("small", likes=2000),
                     reel("prosearch", user="pro", likes=5, caption="unrelated")])
        out, fake, _ = self.collect({"userReels": reels, "keywordSearch": search}, accounts)
        self.assertEqual(fake.ops(), ["userReels"] + ["keywordSearch"] * 5)  # only "watching" is polled
        self.assertEqual(self.polled, {"pro"})
        # watched first (by likes), then the rest by likes
        self.assertEqual([i["id"] for i in out], ["ig_w2", "ig_w1", "ig_prosearch", "ig_big", "ig_small"])
        w1 = out[1]
        self.assertEqual((w1["source"], w1["plays"], w1["user_id"], w1["watched"]), ("Instagram: @pro", 900, "77", True))

    def test_calls_spaced_at_least_2s(self):
        accounts = {"pro": {"user_id": "77", "status": "watching"}}
        _, fake, sleep = self.collect({"userReels": ok([]), "keywordSearch": ok([])}, accounts)
        self.assertEqual(len(fake.calls), 6)
        self.assertEqual(sleep.call_count, 5)  # before every call but the first
        self.assertTrue(all(c.args[0] >= 2 for c in sleep.call_args_list))

    def test_failed_user_reels_not_counted_as_polled(self):
        accounts = {"pro": {"user_id": "77", "status": "watching"}, "ok": {"user_id": "78", "status": "watching"}}
        reels = lambda a: {"ok": False, "class": "drift"} if a["user_id"] == "77" else ok([])
        self.collect({"userReels": reels, "keywordSearch": ok([])}, accounts)
        self.assertEqual(self.polled, {"ok"})

    def test_one_failed_call_does_not_stop_the_rest(self):
        n = []

        def search(args):
            n.append(1)
            return {"ok": False, "class": "drift"} if len(n) == 1 else ok([reel(f"k{len(n)}")])
        out, _, _ = self.collect({"keywordSearch": search})
        self.assertEqual(sorted(i["id"] for i in out), ["ig_k2", "ig_k3", "ig_k4", "ig_k5"])

    def test_auth_raises_stop(self):
        with self.assertRaises(instagram.Stop) as e:
            self.collect({"keywordSearch": {"ok": False, "class": "auth", "reason": "login"}})
        self.assertTrue(e.exception.login_needed)


class TranscribeTest(Quiet):
    def transcribe(self, items, **fake_kw):
        fake = FakeRun({"mediaInfo": media_info, **fake_kw.pop("api", {})}, **fake_kw)
        sleep = mock.Mock()
        with mock.patch.object(instagram.subprocess, "run", fake):
            done, stop, self.failed = instagram.transcribe(items, sleep=sleep)
        return done, stop, fake, sleep

    def items(self, *codes):
        return [{"id": f"ig_{c}", "source": "Instagram: @gamer", "url": f"https://www.instagram.com/reel/{c}/",
                 "text": "caption", "score": 1000, "plays": 5, "username": "gamer"} for c in codes]

    def test_pipeline_argv_transcript_and_cleanup(self):
        done, stop, fake, sleep = self.transcribe(self.items("abc"), transcript="  Go   to the\n pier.  ")
        self.assertIsNone(stop)
        self.assertEqual(done[0]["transcript"], "Go to the pier. abc")
        self.assertEqual(done[0]["text"], "caption")
        tmp = fake.tmpdirs[0]
        video, wav = os.path.join(tmp, "reel.mp4"), os.path.join(tmp, "reel.wav")
        self.assertEqual(fake.calls, [
            ["/opt/homebrew/bin/api-anything", "call", "instagram", "mediaInfo", "code=abc"],
            ["/usr/bin/curl", "-sSfL", "--max-time", "90", "-o", video,
             "https://scontent.cdninstagram.com/abc.mp4?sig=1"],
            ["/opt/homebrew/bin/ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-i", video,
             "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav],
            ["/opt/homebrew/bin/whisper-cli", "-m", str(Path.home() / ".claude/instagram/models/ggml-small.en.bin"),
             "-nt", "-np", "-f", wav]])
        self.assertFalse(os.path.exists(tmp))  # video gone after success
        self.assertTrue(all(c.args[0] >= 2 for c in sleep.call_args_list))

    def test_transcript_capped(self):
        done, _, _, _ = self.transcribe(self.items("abc"), transcript="word " * 2000)
        self.assertEqual(len(done[0]["transcript"]), 8000)

    def test_failed_reels_dropped_and_video_deleted(self):
        done, stop, fake, _ = self.transcribe(
            self.items("ok1", "dl", "ff", "wh", "nourl", "ok2"),
            curl_fail={"dl"}, ffmpeg_fail={"ff"}, whisper_fail={"wh"},
            api={"mediaInfo": lambda a: ok([clip_edge("other")]) if a["code"] == "nourl" else media_info(a)})
        self.assertIsNone(stop)
        self.assertEqual([i["id"] for i in done], ["ig_ok1", "ig_ok2"])
        self.assertEqual(self.failed, ["ig_dl", "ig_ff", "ig_wh", "ig_nourl"])
        self.assertEqual(len(fake.tmpdirs), 5)
        for d in fake.tmpdirs:  # gone after success AND failure
            self.assertFalse(os.path.exists(d), d)

    def test_media_info_picks_the_edge_with_the_requested_code(self):
        def feed(a):  # requested reel not first; first version is the one used
            return ok([clip_edge("x1"), clip_edge(a["code"], url="https://scontent.cdninstagram.com/mine.mp4")])
        done, _, fake, _ = self.transcribe(self.items("abc"), api={"mediaInfo": feed})
        self.assertEqual(len(done), 1)
        curl = next(c for c in fake.calls if c[0] == instagram.CURL)
        self.assertEqual(curl[-1], "https://scontent.cdninstagram.com/mine.mp4")

    def test_media_info_columns_rows_shape(self):
        def feed(a):
            e = clip_edge(a["code"])
            return ok({"columns": ["node", "cursor"], "rows": [[e["node"], e["cursor"]]]})
        done, _, _, _ = self.transcribe(self.items("abc"), api={"mediaInfo": feed})
        self.assertEqual([i["id"] for i in done], ["ig_abc"])

    def test_media_info_without_usable_video_is_per_reel_failure(self):
        bad = {"novers": lambda c: {"node": {"media": {"code": c, "video_versions": []}}},
               "http": lambda c: clip_edge(c, url="http://plain.example/v.mp4"),
               "nomedia": lambda c: {"node": {}, "cursor": "x"}}
        done, stop, fake, _ = self.transcribe(
            self.items(*bad, "fine"),
            api={"mediaInfo": lambda a: ok([bad[a["code"]](a["code"])]) if a["code"] in bad else media_info(a)})
        self.assertEqual(([i["id"] for i in done], stop), (["ig_fine"], None))
        self.assertEqual([c[0] for c in fake.calls].count(instagram.CURL), 1)

    def test_media_info_missing_op_is_per_reel_failure(self):
        done, stop, fake, _ = self.transcribe(
            self.items("a", "b"), api={"mediaInfo": {"ok": False, "class": "input", "reason": "unknown op"}})
        self.assertEqual((done, stop), ([], None))
        self.assertEqual(fake.ops(), ["mediaInfo", "mediaInfo"])

    def test_auth_stops_remaining_reels(self):
        def mi(args):
            return {"ok": False, "class": "blocked"} if args["code"] == "b" else media_info(args)
        done, stop, fake, _ = self.transcribe(self.items("a", "b", "c"), api={"mediaInfo": mi})
        self.assertEqual([i["id"] for i in done], ["ig_a"])
        self.assertTrue(stop.login_needed)
        self.assertEqual(fake.ops(), ["mediaInfo"] * 3)  # b retried once after the re-import; c never asked
        self.assertEqual(len(fake.logins), 1)


# ---------- reels shared by DM ----------
AMAN_KEY, AMAN_FBID, BOB_FBID = "100000000000001", "100000000000001", "17841400000000001"
AMAN_THREAD = {"thread_key": AMAN_KEY, "title": "Curator", "thread_id": "t1", "last_activity_ms": 1, "is_group": False,
               "usernames": ["curator_account"], "user_fbids": [AMAN_FBID]}


def inbox(*threads):
    """directInbox: one row comes back as a list, two or more as {columns, rows} (the real shapes)."""
    threads = threads or (AMAN_THREAD,)
    if len(threads) == 1:
        return ok([dict(threads[0])])
    cols = list(AMAN_THREAD)
    return ok({"columns": cols, "rows": [[t.get(c) for c in cols] for t in threads]})


def dm(ts, code=None, sender=AMAN_FBID, creator="gamer", url=None, text=""):
    """A directThread message; a shared reel unless `url`/`code` say otherwise."""
    target = url if url is not None else (f"https://www.instagram.com/reel/{code}/?id=3500{ts}_{ts}" if code else None)
    return {"timestamp_ms": ts, "sender_fbid": sender, "type": "xma" if target else "text", "text": text,
            "xma_text": None, "shared_from": creator if target else None, "target_url": target,
            "preview_kind": "REEL" if target else None}


def thread(*msgs):
    """directThread for Curator's thread only (newest first, as the real op answers)."""
    msgs = sorted(msgs, key=lambda m: -m["timestamp_ms"])
    return lambda a: ok(msgs) if a == {"thread_key": AMAN_KEY} else {"ok": False, "class": "input", "reason": a}


def dm_media(owner="creator1", caption="lol watch this", likes=3, age_days=200):
    """mediaInfo for a curated reel: old, few likes, no GTA 6 words — every filter but the DM would drop it."""
    def reply(args):
        edge = clip_edge(args["code"])
        edge["node"]["media"].update({"user": {"username": owner, "pk": "pk_" + owner}, "caption": {"text": caption},
                                      "like_count": likes, "comment_count": 1, "play_count": 40,
                                      "taken_at": NOW - age_days * DAY, "video_duration": 30.0})
        return ok([edge, clip_edge("someoneelse")])
    return reply


class DmReelsTest(Quiet):
    def dm(self, msgs=(), threads=(), seen=(), fetch=True, keep=None, api=None):
        self.fake, self.sleep = FakeRun({"directInbox": inbox(*threads), "directThread": thread(*msgs),
                                         "mediaInfo": dm_media(), **(api or {})}), mock.Mock()
        with mock.patch.object(instagram.subprocess, "run", self.fake), mock.patch.object(instagram, "log") as log:
            out, self.shared = instagram.dm_reels(set(seen), fetch=fetch, keep=keep, sleep=self.sleep)
        self.logged = [" ".join(map(str, c.args)) for c in log.call_args_list]
        return out

    def test_argv_items_oldest_first_and_spacing(self):
        out = self.dm([dm(3000, "c3"), dm(1000, "c1"), dm(2000, "c2")])
        self.assertEqual(self.fake.calls[:2], [[instagram.API, "call", "instagram", "directInbox"],
                                               [instagram.API, "call", "instagram", "directThread",
                                                "thread_key=100000000000001"]])
        self.assertEqual(self.fake.calls[2:], [[instagram.API, "call", "instagram", "mediaInfo", f"code={c}"]
                                               for c in ("c1", "c2", "c3")])
        self.assertEqual([i["id"] for i in out], ["ig_c1", "ig_c2", "ig_c3"])
        self.assertEqual(out[0], {
            "id": "ig_c1", "platform": "instagram", "source": "Instagram: @creator1", "title": "lol watch this",
            "text": "lol watch this", "url": "https://www.instagram.com/reel/c1/", "score": 3, "comments": 1,
            "plays": 40, "username": "creator1", "user_id": "pk_creator1", "watched": False,
            "query": "dm:curator_account", "posted": NOW - 200 * DAY, "duration": 30.0})
        self.assertEqual(self.sleep.call_count, 5)  # before every call, the first too (collect's calls came before)
        self.assertTrue(all(c.args[0] >= 2 for c in self.sleep.call_args_list))
        self.assertIn("instagram dm @curator_account: 3 new reels (of 3 shared)", self.logged)

    def test_only_amans_own_reel_shares_count(self):
        out = self.dm([dm(1, "bobs", sender=BOB_FBID), dm(2, text="lol check this"),
                       dm(3, url="https://www.youtube.com/shorts/abc"), dm(4, url="https://www.instagram.com/gamer/"),
                       dm(5, url="https://www.instagram.com/stories/gamer/123/"),
                       dm(6, url="https://evil.example/reel/x1/"), dm(7, "good"), dm(8, "good"),
                       dm(9, url="https://m.instagram.com/p/post1/"), dm(10, url="https://instagram.com/tv/tv1"),
                       dm(11, url="https://www.instagram.com/reels/rs1/"),
                       dm(12, url="https://www.instagram.com/gamer/reel/pr1/?igsh=x"), dm(13, "seen1"),
                       dm(14, url="https://www.instagram.com/reels/audio/1234567/"),
                       dm(15, url="https://www.instagram.com/reel/audio")],
                      seen={"ig_seen1"})
        self.assertEqual([i["id"] for i in out], ["ig_good", "ig_post1", "ig_tv1", "ig_rs1", "ig_pr1"])
        self.assertEqual(self.fake.ops().count("mediaInfo"), 5)  # bob's share, the seen one, non-reels: never asked
        self.assertIn("instagram dm @curator_account: 5 new reels (of 6 shared)", self.logged)

    def test_only_the_one_to_one_chat_with_aman(self):
        group = {**AMAN_THREAD, "thread_key": "g1", "is_group": True, "usernames": ["curator_account", "pal"],
                 "user_fbids": [AMAN_FBID, "pal"]}
        solo_group = {**group, "thread_key": "g2", "usernames": ["curator_account"]}  # a group with only Curator left
        other = {**AMAN_THREAD, "thread_key": "o1", "usernames": ["pal"], "user_fbids": ["pal"]}
        unflagged = {**group, "thread_key": "g3", "is_group": False}  # Curator + someone, not marked as a group
        out = self.dm([dm(1, "a1")], threads=(group, solo_group, unflagged, other, AMAN_THREAD))
        self.assertEqual([i["id"] for i in out], ["ig_a1"])
        self.assertEqual(self.fake.calls[1][4], "thread_key=" + AMAN_KEY)

    def test_chat_without_user_fbids_warns_and_takes_nothing(self):
        for fbids in (None, [], "100000000000001"):  # missing / empty / a scalar (one sender) instead of a list
            out = self.dm([dm(1, "a1")], threads=({**AMAN_THREAD, "user_fbids": fbids},))
            if fbids:
                self.assertEqual([i["id"] for i in out], ["ig_a1"])
            else:
                self.assertEqual((out, self.fake.ops()), ([], ["directInbox"]))
                self.assertIn("instagram dm: the chat with @curator_account lists no user_fbids; no shares taken",
                              self.logged)

    def test_no_aman_chat_logged_empty(self):
        other = {**AMAN_THREAD, "thread_key": "o1", "usernames": ["pal"], "user_fbids": ["pal"]}
        self.assertEqual((self.dm([dm(1, "a1")], threads=(other,)), self.shared), ([], set()))
        self.assertEqual(self.fake.ops(), ["directInbox"])
        self.assertIn("instagram dm: no chat with @curator_account", self.logged)

    def test_at_most_20_oldest_first(self):
        out = self.dm([dm(ts, f"r{ts:02d}") for ts in range(25, 0, -1)])
        self.assertEqual([i["id"] for i in out], [f"ig_r{n:02d}" for n in range(1, 21)])
        self.assertEqual(self.fake.ops().count("mediaInfo"), 20)
        self.assertIn("instagram dm @curator_account: 20 new reels (of 25 shared)", self.logged)

    def test_dry_run_no_media_info(self):
        out = self.dm([dm(1, "a1", creator="maker")], fetch=False)
        self.assertEqual(self.fake.ops(), ["directInbox", "directThread"])
        self.assertEqual((out[0]["id"], out[0]["source"], out[0]["url"], out[0]["query"]),
                         ("ig_a1", "Instagram: @maker", "https://www.instagram.com/reel/a1/", "dm:curator_account"))

    def test_keep_drops_before_media_info_and_takes_no_slot(self):
        msgs = [dm(1, "bad", creator="nope")] + [dm(ts, f"r{ts:02d}") for ts in range(2, 23)]
        out = self.dm(msgs, keep=lambda i: i["username"] != "nope")
        self.assertNotIn("code=bad", [c[-1] for c in self.fake.calls])
        self.assertEqual(len(out), 20)
        self.assertEqual(out[0]["id"], "ig_r02")

    def test_failed_lookup_taken_as_the_dm_tells_it(self):
        # transcribe fails it into the failure budget (given up after FAIL_LIMIT runs), it never holds a slot forever
        mi = lambda a: {"ok": False, "class": "drift"} if a["code"] == "a1" else \
            ok([]) if a["code"] == "a2" else dm_media()(a)
        out = self.dm([dm(1, "a1", creator="maker"), dm(2, "a2"), dm(3, "a3")], api={"mediaInfo": mi})
        self.assertEqual([(i["id"], i["source"]) for i in out], [
            ("ig_a1", "Instagram: @maker"), ("ig_a2", "Instagram: @gamer"), ("ig_a3", "Instagram: @creator1")])

    def test_inbox_or_thread_failure_logged_empty(self):
        self.assertEqual(self.dm([dm(1, "a1")], api={"directInbox": {"ok": False, "class": "drift"}}), [])
        self.assertTrue(any(l.startswith("instagram dm: directInbox failed") for l in self.logged), self.logged)
        self.assertEqual(self.dm([dm(1, "a1")], api={"directThread": {"ok": False, "class": "drift"}}), [])
        self.assertTrue(any(l.startswith("instagram dm: directThread failed") for l in self.logged), self.logged)

    def test_auth_blocked_rate_raise_stop(self):
        for op in ("directInbox", "directThread", "mediaInfo"):
            for cls in ("auth", "rate"):
                instagram.new_run(relogin=False)
                with self.assertRaises(instagram.Stop, msg=(op, cls)) as e:
                    self.dm([dm(1, "a1")], api={op: {"ok": False, "class": cls}})
                self.assertEqual(e.exception.cls, cls)


if __name__ == "__main__":
    unittest.main()
