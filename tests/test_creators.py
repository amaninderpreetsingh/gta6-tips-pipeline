import json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import creators

NOW = 1_800_000_000
DAY = 86400
STAMP = "2027-01-15T08:00:00Z"  # NOW as ISO


def entry(status="candidate", tips=0, checked=0, last_tip=None, changed=NOW - DAY, since=0, platform="instagram",
          handle="h", ident="1", videos=None):
    """An entry as on disk; without `videos` it has no tip_videos field (files written before that field)."""
    e = {"platform": platform, "handle": handle, "id": ident, "status": status,
         "added": creators._iso(NOW - 99 * DAY), "status_changed": creators._iso(changed), "checked": checked,
         "tips_accepted": tips, "last_tip": last_tip and creators._iso(last_tip), "since_tip": since}
    return e if videos is None else {**e, "tip_videos": videos}


def data(**entries):
    return {"creators": dict(entries), "queries": {}}


def ig(code, user, query=None):
    return {"id": f"ig_{code}", "username": user, "user_id": f"id_{user}",
            "url": f"https://www.instagram.com/reel/{code}/", "query": query}


def yt(vid, channel_id="UCabc", channel="Chan", query=None, short=False):
    return {"id": f"yt_{vid}", "platform": "youtube_short" if short else "youtube", "channel_id": channel_id,
            "channel": channel, "query": query,
            "url": f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}"}


def tip(*urls):
    return {"title": "t", "sources": [{"name": "x", "url": u} for u in urls]}


class Quiet(unittest.TestCase):
    def setUp(self):
        p = mock.patch("builtins.print")
        p.start()
        self.addCleanup(p.stop)


class UpdateTest(Quiet):
    """The watchlist rules (ported from the Instagram-only version) for both platforms."""

    def test_new_instagram_creator_created_as_candidate_and_counted(self):
        d = data()
        changes = creators.update(d, [ig("a1", "new"), ig("a2", "new")], [tip("https://www.instagram.com/reel/a1/")], NOW)
        self.assertEqual(changes, [])
        self.assertEqual(d["creators"]["instagram:new"], {
            "platform": "instagram", "handle": "new", "id": "id_new", "status": "candidate", "added": STAMP,
            "status_changed": STAMP, "checked": 2, "tips_accepted": 1, "tip_videos": 1, "last_tip": STAMP,
            "since_tip": 0})

    def test_new_youtube_channel_keyed_by_channel_id(self):
        d = data()
        creators.update(d, [yt("AAAAAAAAAAA"), yt("BBBBBBBBBBB", short=True)],
                        [tip("https://youtu.be/AAAAAAAAAAA"), tip("https://www.youtube.com/shorts/BBBBBBBBBBB")], NOW)
        self.assertEqual(d["creators"]["youtube:UCabc"], {
            "platform": "youtube", "handle": "Chan", "id": "UCabc", "status": "watching", "added": STAMP,
            "status_changed": STAMP, "checked": 2, "tips_accepted": 2, "tip_videos": 2, "last_tip": STAMP,
            "since_tip": 0})

    def test_youtube_promotion_logged(self):
        d = data(**{"youtube:UCabc": entry(platform="youtube", handle="Chan", ident="UCabc", tips=1, videos=1)})
        changes = creators.update(d, [yt("AAAAAAAAAAA")], [tip("https://www.youtube.com/watch?v=AAAAAAAAAAA&t=30")], NOW)
        self.assertEqual(changes, ["watchlist: youtube Chan (UCabc) candidate→watching"])

    def test_video_without_channel_id_is_not_tracked(self):
        d = data()
        creators.update(d, [yt("AAAAAAAAAAA", channel_id=None)], [tip("https://www.youtube.com/watch?v=AAAAAAAAAAA")], NOW)
        self.assertEqual(d["creators"], {})

    def test_promote_at_two_videos_url_variants_and_same_as(self):
        d = data(**{"instagram:c": entry(tips=1, checked=3)})
        tips = [tip("https://instagram.com/p/c1?igsh=x"), {**tip("https://www.instagram.com/reel/c2"), "same_as": "t-1"}]
        changes = creators.update(d, [ig("c1", "c"), ig("c2", "c")], tips, NOW)
        self.assertEqual(changes, ["watchlist: instagram @c candidate→watching"])
        a = d["creators"]["instagram:c"]
        self.assertEqual((a["status"], a["tips_accepted"], a["tip_videos"], a["status_changed"]),
                         ("watching", 3, 2, STAMP))

    def test_one_tip_citing_two_videos_counts_once(self):
        d = data()
        creators.update(d, [ig("x1", "u"), ig("x2", "u")],
                        [tip("https://www.instagram.com/reel/x1/", "https://www.instagram.com/reel/x2/")], NOW)
        self.assertEqual(d["creators"]["instagram:u"]["tips_accepted"], 1)

    def test_unrelated_tip_counts_nothing(self):
        d = data(**{"instagram:c": entry(tips=1)})
        creators.update(d, [ig("c1", "c")],
                        [tip("https://www.reddit.com/comments/c1", "https://www.instagram.com/reel/other/")], NOW)
        self.assertEqual((d["creators"]["instagram:c"]["tips_accepted"], d["creators"]["instagram:c"]["status"]),
                         (1, "candidate"))

    def test_drop_after_30_days_without_tip(self):
        d = data(**{"instagram:w": entry("watching", tips=4, checked=6, last_tip=NOW - 30 * DAY, changed=NOW - 60 * DAY),
                    "instagram:fresh": entry("watching", tips=4, last_tip=NOW - 29 * DAY, changed=NOW - 60 * DAY),
                    "youtube:UCr": entry("watching", tips=2, last_tip=NOW - 40 * DAY, changed=NOW - 5 * DAY,
                                         platform="youtube", ident="UCr"),
                    "youtube:UCold": entry("watching", tips=2, last_tip=NOW - 40 * DAY, changed=NOW - 40 * DAY,
                                           platform="youtube", handle="Old", ident="UCold")})
        self.assertEqual(creators.update(d, [], [], NOW), [])  # not polled: never stale
        changes = creators.update(d, [], [], NOW, set(d["creators"]))
        self.assertEqual(sorted(changes), ["watchlist: instagram @w watching→dropped",
                                           "watchlist: youtube Old (UCold) watching→dropped"])
        self.assertEqual({k: a["status"] for k, a in d["creators"].items()},
                         {"instagram:w": "dropped", "instagram:fresh": "watching", "youtube:UCr": "watching",
                          "youtube:UCold": "dropped"})
        w = d["creators"]["instagram:w"]
        self.assertEqual((w["tips_accepted"], w["checked"], w["tip_videos"]), (0, 0, 0))  # reset on drop

    def test_drop_after_10_videos_without_tip(self):
        d = data(**{"youtube:UCabc": entry("watching", tips=3, since=8, last_tip=NOW - DAY, platform="youtube",
                                           handle="Chan", ident="UCabc")})
        self.assertEqual(creators.update(d, [yt("AAAAAAAAAAA")], [], NOW), [])
        self.assertEqual(creators.update(d, [yt("BBBBBBBBBBB")], [], NOW),
                         ["watchlist: youtube Chan (UCabc) watching→dropped"])

    def test_tip_resets_counter(self):
        d = data(**{"instagram:w": entry("watching", tips=3, since=9, last_tip=NOW - DAY)})
        creators.update(d, [ig("r1", "w")], [tip("https://www.instagram.com/reel/r1/")], NOW)
        self.assertEqual((d["creators"]["instagram:w"]["status"], d["creators"]["instagram:w"]["since_tip"]),
                         ("watching", 0))

    def test_dropped_returns_after_two_fresh_tips(self):
        d = data(**{"instagram:d": entry("dropped", tips=0)})
        self.assertEqual(creators.update(d, [ig("d1", "d")], [tip("https://www.instagram.com/reel/d1/")], NOW), [])
        self.assertEqual(creators.update(d, [ig("d2", "d")], [tip("https://www.instagram.com/reel/d2/")], NOW + DAY),
                         ["watchlist: instagram @d dropped→watching"])

    def test_watcher_without_dates_starts_its_30_days_now(self):
        d = data(**{"instagram:pro": {"platform": "instagram", "handle": "pro", "id": "77", "status": "watching"}})
        self.assertEqual(creators.update(d, [], [], NOW, {"instagram:pro"}), [])
        self.assertEqual(d["creators"]["instagram:pro"]["status_changed"], STAMP)
        self.assertEqual(creators.update(d, [], [], NOW + 30 * DAY, {"instagram:pro"}),
                         ["watchlist: instagram @pro watching→dropped"])

    def test_no_promotion_without_user_id(self):
        d = data()
        noid = {**ig("n1", "noid"), "user_id": None}
        tips = [tip("https://www.instagram.com/reel/n1/"), {**tip("https://www.instagram.com/reel/n1/"), "title": "u"}]
        self.assertEqual(creators.update(d, [noid], tips, NOW), [])
        self.assertEqual((d["creators"]["instagram:noid"]["status"], d["creators"]["instagram:noid"]["tips_accepted"]),
                         ("candidate", 2))
        self.assertEqual(creators.update(d, [ig("n2", "noid")], [tip("https://www.instagram.com/reel/n2/")], NOW + DAY),
                         ["watchlist: instagram @noid candidate→watching"])
        self.assertEqual(d["creators"]["instagram:noid"]["id"], "id_noid")


class PromotionNeedsTwoVideosTest(Quiet):
    """C4: promotion takes accepted tips from 2 distinct videos, not 2 tips."""

    def test_two_tips_from_one_video_stay_candidate(self):
        d = data()
        tips = [tip("https://www.youtube.com/watch?v=AAAAAAAAAAA"), tip("https://youtu.be/AAAAAAAAAAA")]
        self.assertEqual(creators.update(d, [yt("AAAAAAAAAAA"), yt("BBBBBBBBBBB")], tips, NOW), [])
        a = d["creators"]["youtube:UCabc"]
        self.assertEqual((a["status"], a["tips_accepted"], a["tip_videos"]), ("candidate", 2, 1))

    def test_tips_from_two_videos_promote(self):
        d = data()
        tips = [tip("https://www.youtube.com/watch?v=AAAAAAAAAAA"), tip("https://www.youtube.com/shorts/BBBBBBBBBBB")]
        self.assertEqual(creators.update(d, [yt("AAAAAAAAAAA"), yt("BBBBBBBBBBB", short=True)], tips, NOW),
                         ["watchlist: youtube Chan (UCabc) candidate→watching"])
        self.assertEqual(d["creators"]["youtube:UCabc"]["tip_videos"], 2)

    def test_second_video_in_a_later_run_promotes(self):
        d = data()
        creators.update(d, [ig("v1", "u")], [tip("https://www.instagram.com/reel/v1/")] * 3, NOW)
        self.assertEqual(d["creators"]["instagram:u"]["status"], "candidate")
        self.assertEqual(creators.update(d, [ig("v2", "u")], [tip("https://www.instagram.com/reel/v2/")], NOW + DAY),
                         ["watchlist: instagram @u candidate→watching"])

    def test_one_tip_citing_two_videos_counts_two_videos(self):
        d = data()
        creators.update(d, [ig("x1", "u"), ig("x2", "u")],
                        [tip("https://www.instagram.com/reel/x1/", "https://www.instagram.com/reel/x2/")], NOW)
        a = d["creators"]["instagram:u"]
        self.assertEqual((a["tips_accepted"], a["tip_videos"], a["status"]), (1, 2, "watching"))

    def test_missing_field_counts_as_0_even_with_tips_already_counted(self):
        # an entry from before tip_videos, with 1 tip: one more tipped video is only its first counted video
        d = data(**{"instagram:old": entry(tips=1, checked=4)})
        self.assertEqual(creators.update(d, [ig("o1", "old")], [tip("https://www.instagram.com/reel/o1/")], NOW), [])
        a = d["creators"]["instagram:old"]
        self.assertEqual((a["status"], a["tips_accepted"], a["tip_videos"]), ("candidate", 2, 1))

    def test_missing_field_on_a_loaded_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "creators.json")
            path.write_text(json.dumps({"creators": {"instagram:old": entry(tips=5)}, "queries": {}}))
            d = creators.load(path)
        self.assertEqual(creators.update(d, [ig("o1", "old")], [tip("https://www.instagram.com/reel/o1/")], NOW), [])
        self.assertEqual(d["creators"]["instagram:old"]["tip_videos"], 1)

    def test_odd_tip_videos_value_counts_as_0(self):
        d = data(**{"instagram:odd": {**entry(tips=1), "tip_videos": "x"}})
        self.assertEqual(creators.update(d, [ig("o1", "odd")], [tip("https://www.instagram.com/reel/o1/")], NOW), [])
        self.assertEqual(d["creators"]["instagram:odd"]["tip_videos"], 1)

    def test_watching_stays_watching_without_tip_videos(self):
        d = data(**{"instagram:w": entry("watching", tips=2, last_tip=NOW - DAY)})
        self.assertEqual(creators.update(d, [ig("w1", "w")], [], NOW, {"instagram:w"}), [])
        self.assertEqual(d["creators"]["instagram:w"]["status"], "watching")
        self.assertNotIn("tip_videos", d["creators"]["instagram:w"])  # nothing to count: entry left as it was

    def test_drop_resets_tip_videos_and_return_needs_two_fresh_videos(self):
        d = data(**{"instagram:w": entry("watching", tips=6, since=9, last_tip=NOW - DAY, videos=4)})
        self.assertEqual(creators.update(d, [ig("z0", "w")], [], NOW), ["watchlist: instagram @w watching→dropped"])
        self.assertEqual(d["creators"]["instagram:w"]["tip_videos"], 0)
        self.assertEqual(creators.update(d, [ig("z1", "w")], [tip("https://www.instagram.com/reel/z1/")] * 2,
                                         NOW + DAY), [])
        self.assertEqual(creators.update(d, [ig("z2", "w")], [tip("https://www.instagram.com/reel/z2/")], NOW + 2 * DAY),
                         ["watchlist: instagram @w dropped→watching"])


class QueryYieldTest(Quiet):
    def test_queries_counted_sent_and_accepted_per_platform(self):
        d = data()
        sent = [ig("a", "u", "gta 6 tips"), ig("b", "u", "gta 6 tips"), ig("c", "v", "watch"),
                yt("AAAAAAAAAAA", query="GTA 6 secrets"), yt("BBBBBBBBBBB", query="watch"),
                {**yt("CCCCCCCCCCC"), "query": None}]
        tips = [tip("https://www.instagram.com/reel/a/", "https://www.instagram.com/reel/b/"),  # 1 tip for the query
                tip("https://www.youtube.com/watch?v=AAAAAAAAAAA")]
        creators.update(d, sent, tips, NOW)
        self.assertEqual(d["queries"], {"instagram:gta 6 tips": {"sent": 2, "accepted": 1},
                                        "instagram:watch": {"sent": 1, "accepted": 0},
                                        "youtube:GTA 6 secrets": {"sent": 1, "accepted": 1},
                                        "youtube:watch": {"sent": 1, "accepted": 0}})
        creators.update(d, [ig("z", "u", "gta 6 tips")], [tip("https://www.instagram.com/reel/z/")], NOW)
        self.assertEqual(d["queries"]["instagram:gta 6 tips"], {"sent": 3, "accepted": 2})  # accumulates
        self.assertEqual(creators.yield_line(sent, tips),
                         "query yield (sent → tips): instagram:gta 6 tips 2 → 1; instagram:watch 1 → 0; "
                         "youtube:GTA 6 secrets 1 → 1; youtube:watch 1 → 0")
        self.assertIsNone(creators.yield_line([{**ig("q", "u"), "query": None}], []))


class LookupTest(Quiet):
    def test_item_id_for_url(self):
        cases = {"https://www.instagram.com/reel/abc_1/": "ig_abc_1", "https://instagram.com/p/x?igsh=1": "ig_x",
                 "https://www.youtube.com/watch?v=iBs-wMYMd9k": "yt_iBs-wMYMd9k",
                 "https://youtube.com/watch?feature=share&v=iBs-wMYMd9k&t=1": "yt_iBs-wMYMd9k",
                 "https://www.youtube.com/shorts/NUPVMIqHtkA?si=x": "yt_NUPVMIqHtkA",
                 "https://youtu.be/NUPVMIqHtkA": "yt_NUPVMIqHtkA", "https://m.youtube.com/embed/NUPVMIqHtkA": "yt_NUPVMIqHtkA",
                 "https://www.youtube.com/@T5G2": None, "https://www.reddit.com/comments/x": None, None: None}
        for url, want in cases.items():
            self.assertEqual(creators.item_id_for_url(url), want, url)

    def test_hit_rate_watching_and_ig_accounts(self):
        d = data(**{"instagram:pro": entry("watching", tips=2, checked=8, handle="pro", ident="77"),
                    "instagram:noid": entry("watching", ident=None, handle="noid"),
                    "youtube:UCabc": entry("watching", tips=1, checked=0, platform="youtube", ident="UCabc"),
                    "youtube:UCc": entry("candidate", platform="youtube", ident="UCc")})
        self.assertEqual(creators.hit_rate(d, ig("x", "pro")), 0.25)
        self.assertEqual(creators.hit_rate(d, yt("AAAAAAAAAAA")), 0.0)  # nothing checked yet
        self.assertEqual(creators.hit_rate(d, ig("x", "stranger")), 0.0)
        many = data(**{"instagram:prolific": entry(tips=4, checked=1, handle="prolific")})  # 4 tips from 1 video
        self.assertEqual(creators.hit_rate(many, ig("x", "prolific")), 1.0)
        self.assertEqual(list(creators.watching(d, "youtube")), ["youtube:UCabc"])
        self.assertEqual(list(creators.watching(d, "instagram")), ["instagram:pro"])  # no id: can't be polled
        self.assertEqual(creators.ig_accounts(d), {"pro": {"status": "watching", "user_id": "77"},
                                                   "noid": {"status": "watching", "user_id": None}})


class FileTest(Quiet):
    def test_load_save_roundtrip_missing_corrupt(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "data" / "creators.json"
            self.assertEqual(creators.load(path), {"creators": {}, "queries": {}})
            full = {"creators": {"instagram:u": entry()}, "queries": {"instagram:q": {"sent": 1, "accepted": 0}}}
            creators.save(path, full)
            self.assertEqual(creators.load(path), full)
            self.assertEqual(json.loads(path.read_text()), full)
            self.assertEqual(os.listdir(path.parent), ["creators.json"])  # no temp file left
            for bad in ("{broken", "[]", '{"creators": []}', '{"creators": {"u": 1}}', "{}",
                        '{"creators": {}, "queries": []}'):
                path.write_text(bad)
                self.assertEqual(creators.load(path), {"creators": {}, "queries": {}}, bad)
            path.write_text('{"creators": {}}')  # older file without queries
            self.assertEqual(creators.load(path), {"creators": {}, "queries": {}})

    def test_save_failure_keeps_old_file(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "creators.json"
            creators.save(path, data(**{"instagram:u": entry()}))
            with self.assertRaises(TypeError):
                creators.save(path, data(**{"instagram:u": object()}))
            self.assertEqual(creators.load(path), data(**{"instagram:u": entry()}))
            self.assertEqual(os.listdir(d), ["creators.json"])

    LEGACY = {"accounts": {"pro": {"user_id": "77", "status": "watching", "added": "2027-01-01T00:00:00Z",
                                   "status_changed": "2027-01-02T00:00:00Z", "reels_checked": 5, "tips_accepted": 3,
                                   "last_tip": "2027-01-10T00:00:00Z", "reels_since_tip": 2}}}
    MIGRATED = {"instagram:pro": {"platform": "instagram", "handle": "pro", "id": "77", "status": "watching",
                                  "added": "2027-01-01T00:00:00Z", "status_changed": "2027-01-02T00:00:00Z",
                                  "checked": 5, "tips_accepted": 3, "last_tip": "2027-01-10T00:00:00Z",
                                  "since_tip": 2}}

    def test_migrates_ig_accounts_once_keeps_bak(self):
        with tempfile.TemporaryDirectory() as d:
            path, legacy = Path(d) / "creators.json", Path(d) / "ig_accounts.json"
            legacy.write_text(json.dumps(self.LEGACY))
            got = creators.load(path, legacy)
            self.assertEqual(got, {"creators": self.MIGRATED, "queries": {}})
            self.assertEqual(json.loads(path.read_text()), got)
            self.assertFalse(legacy.exists())
            self.assertEqual(json.loads((Path(d) / "ig_accounts.json.bak").read_text()), self.LEGACY)
            # a later ig_accounts.json (e.g. restored by hand) never overwrites creators.json
            legacy.write_text(json.dumps({"accounts": {}}))
            self.assertEqual(creators.load(path, legacy)["creators"], self.MIGRATED)

    def test_dry_run_reads_legacy_without_writing(self):
        with tempfile.TemporaryDirectory() as d:
            path, legacy = Path(d) / "creators.json", Path(d) / "ig_accounts.json"
            legacy.write_text(json.dumps(self.LEGACY))
            self.assertEqual(creators.load(path, legacy, migrate=False)["creators"], self.MIGRATED)
            self.assertEqual(sorted(os.listdir(d)), ["ig_accounts.json"])

    def test_corrupt_legacy_starts_empty_and_is_left_alone(self):
        with tempfile.TemporaryDirectory() as d:
            path, legacy = Path(d) / "creators.json", Path(d) / "ig_accounts.json"
            legacy.write_text("{broken")
            self.assertEqual(creators.load(path, legacy), {"creators": {}, "queries": {}})
            self.assertEqual(legacy.read_text(), "{broken")


if __name__ == "__main__":
    unittest.main()
