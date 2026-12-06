import json, os, re, subprocess, unittest
from pathlib import Path
from unittest import mock

import gta6_tips, instagram, youtube_text

NOW = 1_800_000_000
FIXTURES = Path(__file__).parent / "fixtures" / "youtube"
YTDLP, WHISPER = "/opt/homebrew/bin/yt-dlp", "/opt/homebrew/bin/whisper-cli"
RATE_LIMITED = ("[youtube] Extracting URL\nERROR: [youtube] x: Unable to download video subtitles for 'en-orig': "
                "HTTP Error 429: Too Many Requests")


def page(name):
    """A real search page captured 2026-11-18 (only ytInitialData kept, tracking/IP fields stripped)."""
    body = (FIXTURES / name).read_text(encoding="utf-8")
    return json.loads(re.search(r"var ytInitialData = (\{.*?\});</script>", body).group(1))


def json3(*lines):
    return {"wireMagic": "pb3", "events": [{"tStartMs": 0, "dDurationMs": 9}] + [
        {"tStartMs": n, "segs": [{"utf8": w} for w in re.split(r"(?= )", line)]} for n, line in enumerate(lines)] + [
        {"tStartMs": 99, "aAppend": 1, "segs": [{"utf8": "\n"}]}]}


class FakeYt:
    """Stands in for subprocess.run: yt-dlp (captions, audio, channel listings) and whisper-cli only."""

    def __init__(self, videos=None, channels=None, transcript="spoken tip", default=None):
        self.videos = videos or {}      # video id -> {manual: [langs], auto: [langs], duration, channel, fail, ...}
        self.default = default or {}    # spec for videos not in `videos`
        self.channels = channels or {}  # (channel_id, tab) -> listing dict | "fail"
        self.transcript = transcript
        self.calls, self.tmpdirs = [], []

    def __call__(self, argv, **kw):
        self.calls.append(list(argv))
        if argv[0] == YTDLP and "--flat-playlist" in argv:
            cid, tab = re.search(r"/channel/([^/]+)/(\w+)$", argv[-1]).groups()
            got = self.channels.get((cid, tab), {"entries": []})
            if got == "fail":
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: unavailable")
            return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(got), stderr="")
        if argv[0] == YTDLP:
            vid = re.search(r"(?:v=|shorts/)([A-Za-z0-9_-]{11})", argv[-1]).group(1)
            v = self.videos.get(vid, self.default)
            tmp = os.path.dirname(argv[argv.index("-o") + 1])
            self.tmpdirs.append(tmp)
            manual, auto = v.get("manual", []), v.get("auto", [])
            info = {"id": vid, "duration": v.get("duration", 300), "channel": v.get("channel", "Chan"),
                    "channel_id": v.get("channel_id", "UCchan"), "subtitles": {l: [{"ext": "json3"}] for l in manual},
                    "automatic_captions": {l: [{"ext": "json3"}] for l in auto},
                    **{k: v[k] for k in ("timestamp", "upload_date", "title") if k in v}}
            if "-x" in argv:
                if v.get("audio_429"):
                    return subprocess.CompletedProcess(argv, 1, stdout="", stderr=RATE_LIMITED)
                if v.get("audio_fail"):
                    return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: 403")
                if "--print-to-file" in argv:  # yt-dlp prints at pre_process, before the match filter
                    when, path = argv[argv.index("--print-to-file") + 1:argv.index("--print-to-file") + 3]
                    assert when.startswith("pre_process:"), when
                    with open(path, "a") as f:  # yt-dlp appends to the file (YoutubeDL.py open(filename, 'a'))
                        f.write(json.dumps({k: info.get(k) for k in (
                            "duration", "timestamp", "upload_date", "channel", "channel_id")} | {
                            "is_live": v.get("is_live", False)}) + "\n")
                if "--match-filter" in argv:  # emulates "duration <= 1200 & !is_live": rejected → exit 0, no file
                    assert argv[argv.index("--match-filter") + 1] == "duration <= 1200 & !is_live"
                    d = info["duration"]
                    if d is None or d > 1200 or v.get("is_live"):
                        return subprocess.CompletedProcess(argv, 0, stdout=f"[download] {vid} does not pass filter",
                                                           stderr="")
                Path(tmp, vid + ".wav").write_bytes(b"RIFFwav")
                return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
            if v.get("fail"):
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: Video unavailable")
            if v.get("rate_limited"):  # yt-dlp's real 429: exit 1, no info json, no tracks written
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr=v.get("stderr", RATE_LIMITED))
            if not v.get("no_info"):
                Path(tmp, vid + ".info.json").write_text(json.dumps(info))
            for lang in auto:
                Path(tmp, f"{vid}.{lang}.json3").write_text(json.dumps(json3(f"auto {lang} words")))
            for lang in manual:  # yt-dlp writes manual over auto for the same language
                Path(tmp, f"{vid}.{lang}.json3").write_text(json.dumps(json3(f"manual {lang} words")))
            if v.get("partial_fail"):  # e.g. HTTP 429 on one track after the others were written
                return subprocess.CompletedProcess(argv, 1, stdout="", stderr="ERROR: Unable to download subtitles: 429")
            return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")
        if argv[0] == WHISPER:
            vid = Path(argv[-1]).stem
            assert Path(argv[-1]).exists(), "whisper ran without the wav"
            if self.videos.get(vid, self.default).get("whisper_fail"):
                raise subprocess.TimeoutExpired(argv, 600)
            if self.videos.get(vid, self.default).get("silent"):
                return subprocess.CompletedProcess(argv, 0, stdout="\n  \n", stderr="")
            return subprocess.CompletedProcess(argv, 0, stdout=f"\n  {self.transcript}  {vid}\n", stderr="")
        raise AssertionError(f"unexpected subprocess: {argv}")

    def kinds(self):
        return [("whisper" if c[0] == WHISPER else "audio" if "-x" in c else "list" if "--flat-playlist" in c
                 else "captions") for c in self.calls]


def item(vid, short=False, duration=None, **kw):
    return {"id": f"yt_{vid}", "platform": "youtube_short" if short else "youtube", "source": "YouTube: Chan",
            "title": "GTA 6 tip", "views": 100, "text": "",
            "url": f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}",
            "channel": "Chan", "channel_id": "UCchan", "duration": duration, **kw}


def vid(n):
    return f"vid{n:08d}"[:11]


class Quiet(unittest.TestCase):
    def setUp(self):
        p = mock.patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)


class ParseTest(Quiet):
    def test_views(self):
        for text, want in {"12,345 views": 12345, "1.2K views": 1200, "218K": 218000, "74 thousand views": 74000,
                           "1.5M views": 1500000, "2 million views": 2000000, "1 view": 1, "No views": 0, "": 0,
                           None: 0, "4K views": 4000}.items():
            self.assertEqual(youtube_text.parse_views(text), want, text)

    def test_age_and_clock(self):
        for text, want in {"3h ago": 3 * 3600, "42 min ago": 42 * 60, "2 days ago": 2 * 86400, "1 week ago": 7 * 86400,
                           "Streamed 9h ago": 9 * 3600, "1 month ago": 30 * 86400, "4d ago": 4 * 86400,
                           "": None, None: None, "yesterday": None}.items():
            self.assertEqual(youtube_text.parse_age(text), want, text)
        for text, want in {"8:03": 483, "1:02:03": 3723, "0:59": 59, "LIVE": None, "": None, None: None}.items():
            self.assertEqual(youtube_text.parse_clock(text), want, text)

    def test_json3_text(self):
        data = {"events": [{"tStartMs": 0}, {"segs": [{"utf8": ">> Grand"}, {"utf8": " Theft"}, {"utf8": "  Auto"}]},
                           {"aAppend": 1, "segs": [{"utf8": "\n"}]}, {"segs": [{"utf8": "six\n is\tout"}, {"x": 1}]},
                           "junk", {"segs": "junk"}]}
        self.assertEqual(youtube_text.json3_text(data), ">> Grand Theft Auto six is out")
        self.assertEqual(len(youtube_text.json3_text(json3("word " * 5000))), 20_000)
        self.assertEqual(youtube_text.json3_text({}), "")
        self.assertEqual(youtube_text.json3_text([]), "")


class SearchFixtureTest(Quiet):
    """C14: real search pages (both layouts YouTube serves) → videos and Shorts."""

    def items(self, name):
        return youtube_text.search_items(page(name), "GTA 6 secrets", NOW, gta6_tips.is_gta6)

    def test_lockup_layout_videos_with_channel_id_views_age_duration(self):
        got = self.items("search_lockup.html")
        v = got["yt_M4f-4ucxtEU"]
        self.assertEqual(v, {
            "id": "yt_M4f-4ucxtEU", "platform": "youtube", "source": "YouTube: T5G", "title": "50 NEW FEATURES In GTA 6!",
            "views": 352000, "age": "8h ago", "text": v["text"], "url": "https://www.youtube.com/watch?v=M4f-4ucxtEU",
            "channel": "T5G", "channel_id": "UCYBetkejPxK8t_41zueazcA", "watched": False, "query": "GTA 6 secrets",
            "posted": NOW - 8 * 3600, "duration": 612})
        self.assertTrue(v["text"].startswith("50 NEW FEATURES In GTA 6!"))
        self.assertEqual(sum(1 for i in got.values() if i["platform"] == "youtube"), 17)

    def test_video_renderer_layout(self):
        got = self.items("search_video_renderer.html")
        v = got["yt_iBs-wMYMd9k"]
        self.assertEqual((v["platform"], v["source"], v["channel_id"], v["views"], v["age"], v["duration"]),
                         ("youtube", "YouTube: GamingBolt", "UCXa_bzvv7Oo1glaW9FldDhQ", 218166, "12h ago", 483))
        self.assertEqual(v["url"], "https://www.youtube.com/watch?v=iBs-wMYMd9k")

    def test_shorts_from_both_pages(self):
        for name, n in (("search_lockup.html", 25), ("search_video_renderer.html", 24)):
            shorts = [i for i in self.items(name).values() if i["platform"] == "youtube_short"]
            self.assertEqual(len(shorts), n, name)
        s = self.items("search_lockup.html")["yt_NUPVMIqHtkA"]
        self.assertEqual(s, {
            "id": "yt_NUPVMIqHtkA", "platform": "youtube_short", "source": "YouTube",
            "title": "Get This SECRET Gun + $10,000 Early in GTA 6!", "views": 6900, "age": None, "text": "",
            "url": "https://www.youtube.com/shorts/NUPVMIqHtkA", "channel": None, "channel_id": None,
            "watched": False, "query": "GTA 6 secrets", "posted": None, "duration": None})

    def test_missing_ids_dropped_and_dash_ids_kept(self):
        data = {"contents": [
            {"videoRenderer": {"title": {"runs": [{"text": "GTA 6 tips no id"}]}}},
            {"lockupViewModel": {"contentType": "LOCKUP_CONTENT_TYPE_VIDEO",
                                 "metadata": {"lockupMetadataViewModel": {"title": {"content": "GTA 6 tips"}}}}},
            {"shortsLockupViewModel": {"entityId": "shorts-shelf-item-a-B1234cdEF",
                                       "overlayMetadata": {"primaryText": {"content": "GTA 6 dash tip"}}}}]}
        got = youtube_text.search_items(data, "q", NOW, gta6_tips.is_gta6)
        self.assertEqual(list(got), ["yt_a-B1234cdEF"])

    def test_one_malformed_result_keeps_the_rest(self):
        data = {"contents": [
            {"lockupViewModel": {"contentType": "LOCKUP_CONTENT_TYPE_VIDEO", "contentId": "badbadbad00", "metadata": 5}},
            {"videoRenderer": {"videoId": "badbadbad01", "title": {"runs": [{"text": "GTA 6 tip"}]},
                               "detailedMetadataSnippets": None}},
            {"videoRenderer": {"videoId": "goodgoodgoo", "title": {"runs": [{"text": "GTA 6 money tip"}]}}}]}
        got = youtube_text.search_items(data, "q", NOW, gta6_tips.is_gta6)
        self.assertEqual(list(got), ["yt_goodgoodgoo"])

    def test_short_in_lockup_layout_is_a_short(self):
        cmd = {"innertubeCommand": {"commandMetadata": {"webCommandMetadata": {"url": "/shorts/Sh0rtLockup"}}}}
        data = {"lockupViewModel": {"contentType": "LOCKUP_CONTENT_TYPE_VIDEO", "contentId": "Sh0rtLockup",
                                    "rendererContext": {"commandContext": {"onTap": cmd}},
                                    "metadata": {"lockupMetadataViewModel": {"title": {"content": "GTA 6 tip"}}}}}
        got = youtube_text.search_items(data, "q", NOW, gta6_tips.is_gta6)["yt_Sh0rtLockup"]
        self.assertEqual((got["platform"], got["url"]), ("youtube_short", "https://www.youtube.com/shorts/Sh0rtLockup"))
        long = page("search_lockup.html")  # the real page's lockups are all /watch videos
        self.assertEqual(sum(1 for i in youtube_text.search_items(long, "q", NOW, gta6_tips.is_gta6).values()
                             if i["platform"] == "youtube"), 17)

    def test_gta6_title_filter(self):
        got = youtube_text.search_items(page("search_lockup.html"), "q", NOW, lambda t: "Bigfoot" in t)
        self.assertTrue(got)
        self.assertTrue(all("Bigfoot" in i["title"] for i in got.values()))


class TranscribeTest(Quiet):
    def run_t(self, items, fake, **kw):
        self.sleep = kw.setdefault("sleep", mock.Mock())
        with mock.patch.object(youtube_text.subprocess, "run", fake):
            return youtube_text.transcribe(items, **kw)

    def test_caption_argv_and_text(self):
        fake = FakeYt({"iBs-wMYMd9k": {"auto": ["en-orig", "en"]}})
        done, failed, skipped, deferred, limited = self.run_t([item("iBs-wMYMd9k")], fake)
        self.assertEqual(fake.calls, [[
            YTDLP, "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", "en,en-US,en-GB,en-orig",
            "--sub-format", "json3", "--write-info-json", "-o", os.path.join(fake.tmpdirs[0], "%(id)s"),
            "--no-playlist", "--socket-timeout", "30", "https://www.youtube.com/watch?v=iBs-wMYMd9k"]])
        self.assertEqual(done[0]["transcript"], "auto en-orig words")
        self.assertEqual((failed, skipped, deferred), ([], [], []))
        self.assertFalse(os.path.exists(fake.tmpdirs[0]))

    def test_manual_before_auto(self):
        fake = FakeYt({"aaaaaaaaaaa": {"manual": ["en-GB"], "auto": ["en-orig", "en"]},
                       "bbbbbbbbbbb": {"manual": ["en-US", "en"], "auto": ["en-orig"]},
                       "ccccccccccc": {"auto": ["en"]}})
        done, *_ = self.run_t([item("aaaaaaaaaaa"), item("bbbbbbbbbbb"), item("ccccccccccc")], fake)
        self.assertEqual([i["transcript"] for i in done],
                         ["manual en-GB words", "manual en words", "auto en words"])

    def test_timeout_120(self):
        calls = []

        def run(argv, **kw):
            calls.append(kw)
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        done, failed, *_ = self.run_t([item("aaaaaaaaaaa")], run)
        self.assertEqual((done, failed, calls[0]["timeout"]), ([], ["yt_aaaaaaaaaaa"], 120))

    def test_whisper_fallback_argv_and_cleanup(self):
        fake = FakeYt({"aaaaaaaaaaa": {"duration": 600}})
        done, failed, *_ = self.run_t([item("aaaaaaaaaaa")], fake)
        tmp = fake.tmpdirs[0]
        self.assertEqual(fake.calls[1], [
            YTDLP, "-x", "--audio-format", "wav", "--postprocessor-args", "-ar 16000 -ac 1",
            "--ffmpeg-location", "/opt/homebrew/bin/ffmpeg", "-o", os.path.join(tmp, "%(id)s.%(ext)s"),
            "--no-playlist", "--socket-timeout", "30", "https://www.youtube.com/watch?v=aaaaaaaaaaa"])
        self.assertEqual(fake.calls[2], [WHISPER, "-m", str(instagram.MODEL), "-nt", "-np", "-f",
                                         os.path.join(tmp, "aaaaaaaaaaa.wav")])
        self.assertEqual(done[0]["transcript"], "spoken tip aaaaaaaaaaa")
        self.assertEqual(failed, [])
        for d in fake.tmpdirs:
            self.assertFalse(os.path.exists(d))

    def test_whisper_transcript_capped_at_20000(self):
        fake = FakeYt({"aaaaaaaaaaa": {"duration": 600}}, transcript="word " * 5000)
        done, *_ = self.run_t([item("aaaaaaaaaaa")], fake)
        self.assertEqual(len(done[0]["transcript"]), 20_000)

    def test_whisper_cap_3_for_long_videos_shorts_not_counted(self):
        ids = [vid(n) for n in range(5)]
        shorts = [f"short{n:06d}" for n in range(4)]
        fake = FakeYt({x: {"duration": 120} for x in ids + shorts})
        items = [item(ids[0]), item(shorts[0], short=True), item(ids[1]), item(ids[2]), item(shorts[1], short=True),
                 item(ids[3]), item(ids[4]), item(shorts[2], short=True)]
        done, failed, skipped, deferred, limited = self.run_t(items, fake)
        self.assertEqual(fake.kinds().count("whisper"), 6)  # 3 long + 3 shorts
        self.assertEqual(deferred, ["yt_" + ids[3], "yt_" + ids[4]])
        self.assertEqual(len(done), 6)
        self.assertEqual((failed, skipped), ([], []))

    def test_captions_never_use_the_whisper_cap(self):
        ids = [vid(n) for n in range(5)]
        fake = FakeYt({x: {"auto": ["en"]} for x in ids})
        done, *_ = self.run_t([item(x) for x in ids], fake, whisper_cap=0)
        self.assertEqual(len(done), 5)
        self.assertNotIn("whisper", fake.kinds())

    def test_over_20_min_skipped_never_downloaded(self):
        fake = FakeYt({"aaaaaaaaaaa": {"duration": 1201}, "bbbbbbbbbbb": {"duration": 1200}})
        done, failed, skipped, deferred, limited = self.run_t([item("aaaaaaaaaaa"), item("bbbbbbbbbbb")], fake)
        self.assertEqual(skipped, ["yt_aaaaaaaaaaa"])
        self.assertEqual([i["id"] for i in done], ["yt_bbbbbbbbbbb"])
        self.assertEqual(fake.kinds(), ["captions", "captions", "audio", "whisper"])

    def test_failures_are_per_video_and_temp_dirs_removed(self):
        fake = FakeYt({"capfail0000": {"fail": True}, "audiofail00": {"audio_fail": True},
                       "whispfail00": {"whisper_fail": True}, "noinfo00000": {"no_info": True},
                       "fine0000000": {"auto": ["en"]}})
        items = [item(x) for x in ("capfail0000", "audiofail00", "whispfail00", "noinfo00000", "fine0000000")]
        done, failed, skipped, deferred, limited = self.run_t(items, fake, whisper_cap=10)
        self.assertEqual([i["id"] for i in done], ["yt_fine0000000"])
        self.assertEqual(failed, ["yt_capfail0000", "yt_audiofail00", "yt_whispfail00", "yt_noinfo00000"])
        self.assertEqual((skipped, deferred), ([], []))
        self.assertEqual(len(set(fake.tmpdirs)), 5)
        for d in fake.tmpdirs:  # gone after success AND failure
            self.assertFalse(os.path.exists(d), d)

    def test_one_failed_track_still_uses_what_was_written(self):
        fake = FakeYt({"partial0000": {"manual": ["en"], "partial_fail": True}})
        done, failed, *_ = self.run_t([item("partial0000")], fake)
        self.assertEqual([(i["id"], i["transcript"]) for i in done], [("yt_partial0000", "manual en words")])
        self.assertEqual(failed, [])

    def test_failed_caption_download_is_a_failure_not_no_captions(self):
        # every track failed (not a 429) but the info json was written: not "no captions" → no whisper,
        # no "too long" skip (which would mark it seen), just a per-video failure for the 3-strike budget
        fake = FakeYt({"ratelimit00": {"partial_fail": True, "duration": 100},
                       "ratelimit01": {"partial_fail": True, "duration": 1500}})
        done, failed, skipped, deferred, limited = self.run_t([item("ratelimit00"), item("ratelimit01")], fake)
        self.assertEqual((done, failed, skipped, deferred), ([], ["yt_ratelimit00", "yt_ratelimit01"], [], []))
        self.assertEqual(fake.kinds(), ["captions", "captions"])

    def test_odd_info_values_do_not_crash(self):
        fake = FakeYt({"oddinfo0000": {"auto": ["en"], "channel": 7, "channel_id": None}})
        done, failed, *_ = self.run_t([item("oddinfo0000", channel=None, channel_id=None, source="YouTube")], fake)
        self.assertEqual((done[0]["source"], done[0]["channel"], failed), ("YouTube", None, []))

    def test_empty_whisper_is_a_failure(self):
        fake = FakeYt({"silent00000": {"silent": True}})
        done, failed, *_ = self.run_t([item("silent00000")], fake)
        self.assertEqual((done, failed), ([], ["yt_silent00000"]))

    def test_older_than_14_days_by_upload_date_skipped(self):
        fake = FakeYt({"old00000000": {"auto": ["en"], "timestamp": NOW - 15 * 86400},
                       "olddate0000": {"auto": ["en"], "upload_date": "20270101"},     # 14 days 8h before NOW
                       "new00000000": {"auto": ["en"], "timestamp": NOW - 13 * 86400}})
        s = item("old00000000", short=True, posted=None)
        done, failed, skipped, *_ = self.run_t([s, item("olddate0000"), item("new00000000", posted=None)], fake, now=NOW)
        self.assertEqual(skipped, ["yt_old00000000", "yt_olddate0000"])
        self.assertEqual([(i["id"], i["posted"]) for i in done], [("yt_new00000000", NOW - 13 * 86400)])
        self.assertEqual(fake.kinds(), ["captions"] * 3)  # nothing downloaded for the old ones

    def test_short_gets_channel_from_info(self):
        fake = FakeYt({"NUPVMIqHtkA": {"auto": ["en"], "channel": "Robbin Rams", "channel_id": "UCLX", "duration": 41}})
        s = item("NUPVMIqHtkA", short=True, channel=None, channel_id=None, source="YouTube")
        done, *_ = self.run_t([s], fake)
        self.assertEqual((done[0]["source"], done[0]["channel"], done[0]["channel_id"], done[0]["duration"]),
                         ("YouTube: Robbin Rams", "Robbin Rams", "UCLX", 41))
        self.assertIn("/shorts/NUPVMIqHtkA", fake.calls[0][-1])

    def test_empty_title_filled_from_info_only_when_missing_and_a_string(self):
        fake = FakeYt({"aaaaaaaaaaa": {"auto": ["en"], "title": " 25 GTA 6 Tips "},
                       "bbbbbbbbbbb": {"auto": ["en"], "title": "Info title"},
                       "ccccccccccc": {"auto": ["en"], "title": 25}})
        done, *_ = self.run_t([item("aaaaaaaaaaa", title=""), item("bbbbbbbbbbb"), item("ccccccccccc", title="")], fake)
        self.assertEqual([i["title"] for i in done], ["25 GTA 6 Tips", "GTA 6 tip", ""])  # a listed title is kept


class RateLimitTest(unittest.TestCase):
    """HTTP 429 from YouTube: a 5 s gap between videos, 429 → rate-limited (no strike), 2 in a row → stop asking."""

    def run_t(self, items, fake, **kw):
        self.order = []
        sleep = mock.Mock(side_effect=lambda s: self.order.append(("sleep", s)))

        def run(argv, **kw):
            self.order.append("whisper" if argv[0] == WHISPER else "yt-dlp")
            return fake(argv, **kw)
        with mock.patch.object(youtube_text.subprocess, "run", run), mock.patch("builtins.print") as out:
            res = youtube_text.transcribe(items, sleep=sleep, **kw)
        self.logged = [" ".join(str(x) for x in c.args[1:]) for c in out.call_args_list]
        return res

    def test_gap_of_5s_between_videos_not_before_the_first(self):
        ids = [vid(n) for n in range(3)]
        done, *_ = self.run_t([item(x) for x in ids], FakeYt({x: {"auto": ["en"]} for x in ids}))
        self.assertEqual(len(done), 3)
        self.assertEqual(self.order, ["yt-dlp", ("sleep", 5), "yt-dlp", ("sleep", 5), "yt-dlp"])

    def test_no_gap_inside_one_video(self):
        fake = FakeYt({"aaaaaaaaaaa": {"duration": 100}, "bbbbbbbbbbb": {"auto": ["en"]}})
        self.run_t([item("aaaaaaaaaaa"), item("bbbbbbbbbbb")], fake)
        self.assertEqual(self.order, ["yt-dlp", "yt-dlp", "whisper", ("sleep", 5), "yt-dlp"])

    def test_caption_429_goes_to_audio_and_whisper_and_is_done(self):
        fake = FakeYt({"limited0000": {"rate_limited": True, "duration": 240, "channel": "Info Chan"},
                       "fine0000000": {"auto": ["en"]}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("limited0000", channel=None, source="YouTube"), item("fine0000000")], fake)
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_limited0000", "yt_fine0000000"], [], [], [], []))
        self.assertEqual(done[0]["transcript"], "spoken tip limited0000")
        # duration/channel came from the info json the audio request wrote (the 429 left none)
        self.assertEqual((done[0]["duration"], done[0]["channel"]), (240, "Info Chan"))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper", "captions"])
        tmp = fake.tmpdirs[1]
        self.assertEqual(fake.calls[1], [
            YTDLP, "-x", "--audio-format", "wav", "--postprocessor-args", "-ar 16000 -ac 1",
            "--ffmpeg-location", "/opt/homebrew/bin/ffmpeg", "--match-filter", "duration <= 1200 & !is_live",
            "--print-to-file", "pre_process:%(.{duration,timestamp,upload_date,channel,channel_id,is_live})j",
            os.path.join(tmp, "limited0000.audio.info.json"),
            "-o", os.path.join(tmp, "%(id)s.%(ext)s"), "--no-playlist", "--socket-timeout", "30",
            "https://www.youtube.com/watch?v=limited0000"])
        # one GAP between the two videos, none inside the fallback
        self.assertEqual(self.order, ["yt-dlp", "yt-dlp", "whisper", ("sleep", 5), "yt-dlp"])
        self.assertFalse(any("rate-limited (429), deferring" in line for line in self.logged))

    def test_too_many_requests_text_alone_is_a_429(self):
        fake = FakeYt({"limited0000": {"rate_limited": True, "stderr": "ERROR: Too Many Requests"}})
        done, *rest = self.run_t([item("limited0000")], fake)
        self.assertEqual(([i["id"] for i in done], rest), (["yt_limited0000"], [[], [], [], []]))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper"])

    def test_429_found_even_when_more_stderr_follows_it(self):
        noisy = RATE_LIMITED + "\n" + "WARNING: lots of trailing noise. " * 20
        fake = FakeYt({"limited0000": {"rate_limited": True, "stderr": noisy}})
        done, *rest = self.run_t([item("limited0000")], fake)
        self.assertEqual(([i["id"] for i in done], rest), (["yt_limited0000"], [[], [], [], []]))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper"])

    def test_two_caption_429s_in_a_row_stop_caption_requests_for_the_run(self):
        ids = [vid(n) for n in range(5)]
        fake = FakeYt({ids[1]: {"rate_limited": True}, ids[2]: {"rate_limited": True}}, default={"auto": ["en"]})
        done, failed, skipped, deferred, limited = self.run_t([item(x) for x in ids], fake, whisper_cap=10)
        self.assertEqual(fake.kinds(), ["captions", "captions", "audio", "whisper", "captions", "audio", "whisper",
                                        "audio", "whisper", "audio", "whisper"])
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_" + x for x in ids], [], [], [], []))
        self.assertEqual(done[0]["transcript"], "auto en words")
        self.assertEqual([i["transcript"] for i in done[3:]], ["spoken tip " + x for x in ids[3:]])
        self.assertEqual(sum("caption 429s in a row" in line for line in self.logged), 1)

    def test_a_caption_answer_between_caption_429s_resets_the_streak(self):
        ids = ["limitedA000", "fineB000000", "limitedC000", "fineD000000"]
        fake = FakeYt({"limitedA000": {"rate_limited": True}, "limitedC000": {"rate_limited": True}},
                      default={"auto": ["en"]})
        done, *_ = self.run_t([item(x) for x in ids], fake, whisper_cap=10)
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper", "captions", "captions", "audio", "whisper",
                                        "captions"])
        self.assertEqual(len(done), 4)
        self.assertFalse(any("caption 429s in a row" in line for line in self.logged))

    def test_after_caption_429_long_video_over_the_whisper_cap_is_deferred(self):
        fake = FakeYt({"limitedA000": {"rate_limited": True}, "limitedB000": {"rate_limited": True}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("limitedA000", duration=300), item("limitedB000", duration=300)], fake, whisper_cap=1)
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_limitedA000"], [], [], ["yt_limitedB000"], []))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper", "captions"])

    def test_after_caption_429_over_20_min_is_deferred_for_its_captions_next_run(self):
        # known from the item: never downloaded; known only from the audio step's info: no whisper.
        # It may have captions: deferred (not seen), unlike a video that really has none (skipped)
        fake = FakeYt({"limitedA000": {"rate_limited": True, "duration": 1500},
                       "limitedB000": {"rate_limited": True, "duration": 1201}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("limitedA000", duration=1500), item("limitedB000")], fake)
        self.assertEqual((done, failed, skipped, deferred, limited),
                         ([], [], [], ["yt_limitedA000", "yt_limitedB000"], []))
        self.assertEqual(fake.kinds(), ["captions", "captions", "audio"])

    def test_pipeline_over_20_min_after_caption_429_is_not_seen_a_captionless_one_is(self):
        fake = FakeYt({"limitedA000": {"rate_limited": True, "duration": 1500}, "nocapsB0000": {"duration": 1500},
                       "fineC000000": {"auto": ["en"]}})
        state = {"fail_counts": {}}
        with mock.patch.object(youtube_text.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(youtube_text.time, "sleep"), mock.patch.object(gta6_tips, "notify"):
            done, mark_seen, _ = gta6_tips.transcribe_videos(
                [item("limitedA000"), item("nocapsB0000"), item("fineC000000")], state, False, NOW)
        self.assertEqual(([i["id"] for i in done], mark_seen, state["fail_counts"]),
                         (["yt_fineC000000"], ["yt_nocapsB0000"], {}))

    def test_after_caption_429_older_than_14_days_by_audio_info_is_skipped_and_frees_the_slot(self):
        fake = FakeYt({"oldA0000000": {"rate_limited": True, "timestamp": NOW - 15 * 86400},
                       "newB0000000": {"rate_limited": True, "timestamp": NOW - 2 * 86400}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("oldA0000000"), item("newB0000000")], fake, whisper_cap=1, now=NOW)
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_newB0000000"], [], ["yt_oldA0000000"], [], []))
        self.assertEqual(done[0]["posted"], NOW - 2 * 86400)
        self.assertEqual(fake.kinds(), ["captions", "audio", "captions", "audio", "whisper"])

    def test_caption_skip_mode_still_skips_old_and_defers_long_and_over_cap(self):
        ids = ["limitedA000", "limitedB000", "oldC0000000", "longD000000", "longE000000", "longF000000"]
        fake = FakeYt({"limitedA000": {"rate_limited": True}, "limitedB000": {"rate_limited": True},
                       "oldC0000000": {"timestamp": NOW - 20 * 86400}, "longD000000": {"duration": 1300}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("limitedA000"), item("limitedB000"), item("oldC0000000"), item("longD000000"),
             item("longE000000"), item("longF000000")], fake, whisper_cap=3, now=NOW)
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_limitedA000", "yt_limitedB000", "yt_longE000000"], [],
                          ["yt_oldC0000000"], ["yt_longD000000", "yt_longF000000"], []))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper", "captions", "audio", "whisper",
                                        "audio", "audio", "audio", "whisper"])

    def test_tracks_written_before_a_429_are_used_even_without_an_info_json(self):
        # yt-dlp writes the tracks first: a 429 later in the call leaves them on disk but no info json
        fake = FakeYt({"partial0000": {"auto": ["en"], "partial_fail": True, "no_info": True}})

        def run(argv, **kw):
            r = fake(argv, **kw)
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=RATE_LIMITED) if r.returncode else r
        done, failed, skipped, deferred, limited = self.run_t(
            [item("partial0000", duration=200, posted=NOW - 86400)], run, now=NOW)
        self.assertEqual(([(i["id"], i["transcript"]) for i in done], failed, skipped, deferred, limited),
                         ([("yt_partial0000", "auto en words")], [], [], [], []))
        self.assertEqual((done[0]["duration"], done[0]["posted"]), (200, NOW - 86400))  # the item's own fields
        self.assertEqual(fake.kinds(), ["captions"])

    def test_caption_429_after_the_info_json_was_written_still_reads_the_audio_info(self):
        # the captions step wrote <id>.info.json, then every track got a 429: the audio step's info must not be
        # appended to that file (two JSON objects → unreadable)
        fake = FakeYt({"limited0000": {"partial_fail": True, "duration": 240, "timestamp": NOW - 86400}})

        def run(argv, **kw):
            r = fake(argv, **kw)
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=RATE_LIMITED) if r.returncode else r
        done, failed, skipped, deferred, limited = self.run_t([item("limited0000")], run, now=NOW)
        self.assertEqual(([i["id"] for i in done], failed, limited), (["yt_limited0000"], [], []))
        self.assertEqual((done[0]["duration"], done[0]["posted"]), (240, NOW - 86400))
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper"])

    def test_after_caption_429_no_duration_anywhere_is_a_failure_never_downloaded(self):
        fake = FakeYt({"limited0000": {"rate_limited": True, "duration": None}})
        self.assertEqual(self.run_t([item("limited0000")], fake), ([], ["yt_limited0000"], [], [], []))
        self.assertEqual(fake.kinds(), ["captions", "audio"])  # the audio request downloaded nothing (filter)

    def test_after_caption_429_a_live_stream_is_a_failure_never_downloaded(self):
        fake = FakeYt({"live0000000": {"rate_limited": True, "is_live": True, "duration": 600}})
        self.assertEqual(self.run_t([item("live0000000")], fake), ([], ["yt_live0000000"], [], [], []))
        self.assertEqual(fake.kinds(), ["captions", "audio"])

    def test_a_failed_audio_download_gives_its_whisper_slot_back(self):
        fake = FakeYt({"brokenA0000": {"rate_limited": True, "audio_fail": True},
                       "brokenB0000": {"audio_fail": True}, "fineC000000": {"rate_limited": True},
                       "fineD000000": {"duration": 100}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item(x) for x in ("brokenA0000", "brokenB0000", "fineC000000", "fineD000000")], fake, whisper_cap=2)
        self.assertEqual(([i["id"] for i in done], failed, deferred, limited),
                         (["yt_fineC000000", "yt_fineD000000"], ["yt_brokenA0000", "yt_brokenB0000"], [], []))

    def test_a_whisper_failure_still_uses_its_slot(self):
        fake = FakeYt({"whispA00000": {"rate_limited": True, "whisper_fail": True}, "longB000000": {"duration": 100}})
        done, failed, skipped, deferred, limited = self.run_t(
            [item("whispA00000"), item("longB000000")], fake, whisper_cap=1)
        self.assertEqual((done, failed, deferred), ([], ["yt_whispA00000"], ["yt_longB000000"]))

    def test_pipeline_audio_failures_in_caption_skip_mode_are_an_outage_no_strike(self):
        # captions 429, every audio download fails (e.g. a 403): YouTube never served a video → no strikes,
        # and no long video is deferred over a whisper cap that no whisper used
        ids = [vid(n) for n in range(6)]
        fake = FakeYt(default={"rate_limited": True, "audio_fail": True})
        state = {"fail_counts": {}}
        with mock.patch.object(youtube_text.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(youtube_text.time, "sleep"), mock.patch.object(gta6_tips, "notify"):
            done, mark_seen, _ = gta6_tips.transcribe_videos([item(x) for x in ids], state, False, NOW)
        self.assertEqual((done, mark_seen, state["fail_counts"]), ([], [], {}))
        self.assertEqual(fake.kinds(), ["captions", "audio", "captions", "audio"] + ["audio"] * 4)

    def test_shorts_are_transcribed_before_long_videos_in_input_order(self):
        fake = FakeYt(default={"auto": ["en"]})
        items = [item("longA000000"), item("shortB00000", short=True), item("longC000000"),
                 item("shortD00000", short=True)]
        done, *_ = self.run_t(items, fake)
        order = [re.search(r"(?:v=|shorts/)(\w+)", c[-1]).group(1) for c in fake.calls]
        self.assertEqual(order, ["shortB00000", "shortD00000", "longA000000", "longC000000"])
        self.assertEqual([i["id"] for i in done], ["yt_shortB00000", "yt_shortD00000", "yt_longA000000",
                                                    "yt_longC000000"])

    def test_summary_counts_captions_whisper_and_whisper_after_429_apart(self):
        fake = FakeYt({"capsA000000": {"auto": ["en"]}, "capsB000000": {"manual": ["en"]},
                       "nocapC00000": {"duration": 100}, "limitedD000": {"rate_limited": True},
                       "limitedE000": {"rate_limited": True}, "limitedF000": {"rate_limited": True},
                       "brokenG0000": {"fail": True}})
        ids = ["capsA000000", "capsB000000", "nocapC00000", "limitedD000", "brokenG0000", "limitedE000",
               "limitedF000"]
        self.run_t([item(x) for x in ids], fake, whisper_cap=10)
        self.assertIn("youtube: 6/7 videos transcribed — 2 via captions, 1 via whisper (no captions), "
                      "3 via whisper after a caption 429 (4 long via whisper); 1 failed, 0 skipped (too old or too "
                      "long), 0 over the whisper cap, 0 rate-limited", self.logged)

    def test_a_429_warning_before_an_unrelated_fatal_error_is_a_failure(self):
        # only an ERROR line counts: a retried 429 warning must not shield a broken video from the strike budget
        stderr = ("WARNING: [youtube] x: Unable to download subtitles for 'en': HTTP Error 429: Too Many Requests\n"
                  "ERROR: [youtube] privat00000: Private video. Sign in if you've been granted access")
        fake = FakeYt({"privat00000": {"rate_limited": True, "stderr": stderr}})
        self.assertEqual(self.run_t([item("privat00000")], fake), ([], ["yt_privat00000"], [], [], []))

    def test_a_429_on_the_audio_download_gives_its_whisper_slot_back(self):
        fake = FakeYt({"audio429000": {"duration": 100, "audio_429": True}, "long0000000": {"duration": 100}})
        done, failed, skipped, deferred, limited = self.run_t([item("audio429000"), item("long0000000")], fake, whisper_cap=1)
        self.assertEqual(([i["id"] for i in done], failed, deferred, limited),
                         (["yt_long0000000"], [], [], ["yt_audio429000"]))
        self.assertIn("youtube: 1/2 videos transcribed — 0 via captions, 1 via whisper (no captions), 0 via whisper "
                      "after a caption 429 (1 long via whisper); 0 failed, 0 skipped (too old or too long), "
                      "0 over the whisper cap, 1 rate-limited", self.logged)

    def test_429_on_the_audio_download_defers(self):
        fake = FakeYt({"audio429000": {"duration": 100, "audio_429": True}})
        self.assertEqual(self.run_t([item("audio429000")], fake), ([], [], [], [], ["yt_audio429000"]))
        self.assertEqual(fake.kinds(), ["captions", "audio"])

    def test_after_a_caption_429_an_audio_429_defers_the_video(self):
        fake = FakeYt({"limited0000": {"rate_limited": True, "audio_429": True}, "fine0000000": {"auto": ["en"]}})
        done, failed, skipped, deferred, limited = self.run_t([item("limited0000"), item("fine0000000")], fake)
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred, limited),
                         (["yt_fine0000000"], [], [], [], ["yt_limited0000"]))
        self.assertEqual(fake.kinds(), ["captions", "audio", "captions"])
        self.assertIn("youtube: rate-limited (429), deferring 1 videos", self.logged)

    def test_two_audio_429s_in_caption_skip_mode_defer_the_rest_without_any_request(self):
        ids = [vid(n) for n in range(6)]
        fake = FakeYt({ids[0]: {"rate_limited": True}, ids[1]: {"rate_limited": True},
                       ids[2]: {"audio_429": True}, ids[3]: {"audio_429": True}}, default={"auto": ["en"]})
        done, failed, skipped, deferred, limited = self.run_t([item(x) for x in ids], fake, whisper_cap=10)
        self.assertEqual(fake.kinds(), ["captions", "audio", "whisper", "captions", "audio", "whisper",
                                        "audio", "audio"])
        self.assertEqual(self.order[-1], "yt-dlp")  # no gap waited for videos never asked for
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred),
                         (["yt_" + ids[0], "yt_" + ids[1]], [], [], []))
        self.assertEqual(limited, ["yt_" + x for x in ids[2:]])
        self.assertIn("youtube: rate-limited (429), deferring 4 videos", self.logged)

    def test_two_429s_in_a_row_defer_the_rest_without_any_request(self):
        ids = [vid(n) for n in range(6)]
        fake = FakeYt({ids[1]: {"rate_limited": True, "audio_429": True},
                       ids[2]: {"rate_limited": True, "audio_429": True}}, default={"auto": ["en"]})
        done, failed, skipped, deferred, limited = self.run_t([item(x) for x in ids], fake)
        self.assertEqual(len(fake.calls), 5)  # nothing after the second 429 (each: captions 429, audio 429)
        self.assertEqual(self.order[-1], "yt-dlp")  # and no gap waited for videos never asked for
        self.assertEqual(([i["id"] for i in done], failed, skipped, deferred), (["yt_" + ids[0]], [], [], []))
        self.assertEqual(limited, ["yt_" + x for x in ids[1:]])
        self.assertIn("youtube: rate-limited (429), deferring 5 videos", self.logged)

    def test_a_non_429_result_between_resets_the_streak(self):
        ids = ["limitedA000", "brokenB0000", "limitedC000", "fineD000000", "limitedE000", "fineF000000"]
        fake = FakeYt({"limitedA000": {"audio_429": True}, "brokenB0000": {"fail": True},
                       "limitedC000": {"audio_429": True}, "fineD000000": {"auto": ["en"]},
                       "limitedE000": {"audio_429": True}, "fineF000000": {"auto": ["en"]}})
        done, failed, skipped, deferred, limited = self.run_t([item(x) for x in ids], fake, whisper_cap=10)
        # never two audio 429s in a row: every video was asked for
        self.assertEqual(fake.kinds(), ["captions", "audio", "captions", "captions", "audio", "captions",
                                        "captions", "audio", "captions"])
        self.assertEqual(failed, ["yt_brokenB0000"])  # the non-429 failure is still a failure
        self.assertEqual((deferred, limited), ([], ["yt_limitedA000", "yt_limitedC000", "yt_limitedE000"]))
        self.assertEqual([i["id"] for i in done], ["yt_fineD000000", "yt_fineF000000"])

    def test_non_429_failures_unchanged(self):
        fake = FakeYt({"capfail0000": {"fail": True}, "audiofail00": {"audio_fail": True},
                       "partial0000": {"partial_fail": True, "duration": 100}})
        res = self.run_t([item(x) for x in ("capfail0000", "audiofail00", "partial0000")], fake)
        self.assertEqual(res, ([], ["yt_capfail0000", "yt_audiofail00", "yt_partial0000"], [], [], []))
        self.assertFalse(any("rate-limited (429)" in line or "rate-limited, deferred" in line for line in self.logged))

    def test_429_on_one_track_after_another_was_written_still_uses_it(self):
        fake = FakeYt({"partial0000": {"manual": ["en"], "partial_fail": True}})

        def run(argv, **kw):
            r = fake(argv, **kw)
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=RATE_LIMITED) if r.returncode else r
        done, failed, skipped, deferred, limited = self.run_t([item("partial0000")], run)
        self.assertEqual(([i["transcript"] for i in done], failed, deferred, limited), (["manual en words"], [], [], []))

    def test_pipeline_gives_429_deferred_videos_no_strike_and_leaves_them_unseen(self):
        fake = FakeYt({"limited0000": {"rate_limited": True, "audio_429": True}, "fine0000000": {"auto": ["en"]}})
        state = {"fail_counts": {}}
        with mock.patch.object(youtube_text.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(youtube_text.time, "sleep") as slept:
            done, mark_seen, _ = gta6_tips.transcribe_videos([item("limited0000"), item("fine0000000")], state,
                                                             False, NOW)
        self.assertEqual(([i["id"] for i in done], mark_seen, state["fail_counts"]), (["yt_fine0000000"], [], {}))
        self.assertEqual([c.args for c in slept.call_args_list], [(5,)])  # the real run waits too

    def test_pipeline_a_failure_among_429s_is_still_an_outage_no_strike(self):
        # A fails (not a 429), B and C are rate-limited: YouTube never really answered → no strike for A either
        fake = FakeYt({"brokenA0000": {"fail": True}, "limitedB000": {"rate_limited": True, "audio_429": True},
                       "limitedC000": {"rate_limited": True, "audio_429": True}, "neverD00000": {"auto": ["en"]}})
        state = {"fail_counts": {}}
        items = [item(x) for x in ("brokenA0000", "limitedB000", "limitedC000", "neverD00000")]
        with mock.patch.object(youtube_text.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(youtube_text.time, "sleep"), mock.patch.object(gta6_tips, "notify"):
            done, mark_seen, _ = gta6_tips.transcribe_videos(items, state, False, NOW)
        self.assertEqual((done, mark_seen, state["fail_counts"]), ([], [], {}))
        self.assertEqual(len(fake.calls), 5)  # D never asked for

    def test_pipeline_a_failure_next_to_an_answer_still_strikes(self):
        # a skipped (too old) video = YouTube did answer: the failure keeps its strike, as before
        fake = FakeYt({"brokenA0000": {"fail": True}, "old00000000": {"auto": ["en"], "timestamp": NOW - 20 * 86400}})
        state = {"fail_counts": {}}
        with mock.patch.object(youtube_text.subprocess, "run", fake), mock.patch("builtins.print"), \
                mock.patch.object(youtube_text.time, "sleep"), mock.patch.object(gta6_tips, "notify"):
            done, mark_seen, _ = gta6_tips.transcribe_videos([item("brokenA0000"), item("old00000000")], state,
                                                             False, NOW)
        self.assertEqual((done, mark_seen, list(state["fail_counts"])), ([], ["yt_old00000000"], ["yt_brokenA0000"]))


class ChannelTest(Quiet):
    def test_listing_argv_age_filter_and_items(self):
        listing = {"channel": "GamingBolt", "entries": [
            {"id": "r2FMkHU6Jtk", "title": "GTA 6 graphics tech detailed", "duration": 721, "view_count": 97000,
             "timestamp": NOW - 3600},
            {"id": "oldoldold00", "title": "GTA 6 old tips", "duration": 300, "view_count": 5, "timestamp": NOW - 15 * 86400},
            {"id": "re0000000ee", "title": "How does Mr. X work? #residentevil", "view_count": 9},
            {"id": "bad", "title": "GTA 6 bad id"}]}
        fake = FakeYt(channels={("UCXa", "videos"): listing})
        with mock.patch.object(youtube_text.subprocess, "run", fake):
            got = youtube_text.channel_items("UCXa", "GB", "videos", NOW, gta6_tips.is_gta6)
        self.assertEqual(fake.calls, [[YTDLP, "--flat-playlist", "--playlist-end", "10", "-J", "--socket-timeout", "30",
                                       "--extractor-args", "youtubetab:approximate_date",
                                       "https://www.youtube.com/channel/UCXa/videos"]])
        self.assertEqual(got, [{
            "id": "yt_r2FMkHU6Jtk", "platform": "youtube", "source": "YouTube: GamingBolt",
            "title": "GTA 6 graphics tech detailed", "views": 97000, "age": None, "text": "",
            "url": "https://www.youtube.com/watch?v=r2FMkHU6Jtk", "channel": "GamingBolt", "channel_id": "UCXa",
            "watched": True, "query": "watch", "posted": NOW - 3600, "duration": 721}])

    def test_shorts_tab_without_dates(self):
        fake = FakeYt(channels={("UCXa", "shorts"): {"channel": "GB", "entries": [
            {"id": "hHc0Nh7U8I4", "title": "GTA 6 secret dog", "view_count": 29000}]}})
        with mock.patch.object(youtube_text.subprocess, "run", fake):
            got = youtube_text.channel_items("UCXa", "GB", "shorts", NOW, gta6_tips.is_gta6)
        self.assertEqual([(i["id"], i["platform"], i["url"], i["posted"]) for i in got],
                         [("yt_hHc0Nh7U8I4", "youtube_short", "https://www.youtube.com/shorts/hHc0Nh7U8I4", None)])

    def test_listing_failure_raises(self):
        for fake in (FakeYt(channels={("UCXa", "videos"): "fail"}),
                     lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout="not json", stderr="")):
            with mock.patch.object(youtube_text.subprocess, "run", fake):
                with self.assertRaises(youtube_text.Failed):
                    youtube_text.channel_items("UCXa", "GB", "videos", NOW, gta6_tips.is_gta6)


if __name__ == "__main__":
    unittest.main()
