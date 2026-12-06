import json, math, unittest
from unittest import mock

import video_triage as vt

NOW = 1_800_000_000
H = 3600


def v(id_, title="GTA 6 tip: rob the pier shop", platform=None, likes=None, comments=None, plays=None, views=None,
      age_h=5, duration=None, text="", watched=False):
    platform = platform or ("instagram" if id_.startswith("ig_") else "youtube")
    return {"id": id_, "platform": platform, "title": title, "text": text, "score": likes, "comments": comments,
            "plays": plays, "views": views, "posted": NOW - age_h * H if age_h is not None else None,
            "duration": duration, "watched": watched}


class Quiet(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(vt, "log")
        self.log = p.start()
        self.addCleanup(p.stop)

    def logged(self):
        return [" ".join(map(str, c.args)) for c in self.log.call_args_list]


class RulesTest(Quiet):
    def test_junk_markers(self):
        for title in ("GTA 6 trailer 3 breakdown", "Reacting to the GTA 6 TRAILER", "GTA 6 reaction", "GTA 6 leak",
                      "GTA 6 leaked map", "GTA 6 rumors", "GTA 6 rumour mill", "GTA 6 news today", "GTA 6 countdown",
                      "GTA 6 release date confirmed", "GTA 6 price revealed", "GTA 6 pre-order bonus",
                      "GTA 6 preorder now", "GTA 6 giveaway!", 'Comment "GTA" for the map', "comment MONEY and I'll DM",
                      "GTA 6 memes", "funny GTA 6 moments", "GTA 6 fails compilation", "GTA 6 edit #gta6"):
            self.assertIsNotNone(vt.junk(v("yt_x", title)), title)
        self.assertIsNotNone(vt.junk(v("ig_x", "GTA 6 money tip", text="like and Comment 'LINK' below")))
        self.assertIsNotNone(vt.junk(v("ig_y", "GTA 6 tip", text="... #gta6 Comment MONEY and I'll DM you")))

    def test_not_junk(self):
        for title in ("GTA 6 money glitch", "Comment below your best GTA 6 tip", "GTA 6 Secret Bigfoot Encounter",
                      "He steals an airplane in GTA 6", "FOLLOW @RAP GTA 6", "Don't fail this GTA 6 mission",
                      "GTA 6 editor tips", "GTA 6 newsstand location"):
            self.assertIsNone(vt.junk(v("yt_x", title)), title)

    def test_duration_bounds_when_known(self):
        self.assertIsNotNone(vt.junk(v("yt_a", duration=14)))
        self.assertIsNotNone(vt.junk(v("yt_a", duration=1201)))
        for d in (15, 1200, None, 600.5):
            self.assertIsNone(vt.junk(v("yt_a", duration=d)), d)

    def test_engagement_formula(self):
        # log1p((100 + 3*10 + 0.05*1000) / 10) + min(100/1000, 0.1) = ln(19) + 0.1
        self.assertAlmostEqual(vt.engagement(v("ig_a", likes=100, comments=10, plays=1000, age_h=10), NOW),
                               2.9444389792 + 0.1, places=6)
        # YouTube: views stand in for plays; no likes → no like-rate bonus. (0.05*4000)/max(1h, 2) = 100
        self.assertAlmostEqual(vt.engagement(v("yt_a", views=4000, age_h=1), NOW), 4.6151205168, places=6)
        # like-rate clamped at 0.1; no plays → no bonus; unknown age counts as 24h
        self.assertAlmostEqual(vt.engagement(v("ig_a", likes=500, plays=600, age_h=None), NOW),
                               math.log(1 + 530 / 24) + 0.1, places=6)
        self.assertAlmostEqual(vt.engagement(v("ig_a", likes=48, age_h=4), NOW), math.log(13), places=6)
        self.assertEqual(vt.engagement(v("ig_a"), NOW), 0.0)

    def test_rule_score_markers_and_hit_rate(self):
        tip = v("yt_a", "GTA 6 hidden money glitch guide")  # hidden, money, glitch, guide
        self.assertEqual(vt.markers(tip), 4)
        self.assertEqual(vt.markers(v("yt_b", "GTA 6 Bigfoot")), 0)
        self.assertEqual(vt.markers(v("yt_c", "10 Things You didn't know; best settings, how to; easter eggs")), 5)
        self.assertGreater(vt.rule_score(v("ig_x", "GTA 6 clip"), NOW, hit_rate=0.5),
                           vt.rule_score(v("ig_y", "GTA 6 clip"), NOW, hit_rate=0.0))


class TriageTest(Quiet):
    def test_rules_then_claude_then_caps_order_and_seen(self):
        items = [v("ig_tip", "GTA 6 money glitch", likes=5000, plays=90000),
                 v("ig_bigfoot", "GTA 6 Bigfoot spotted", likes=9000),
                 v("ig_plane", "He steals an airplane in GTA 6", likes=8000),
                 v("ig_rap", "FOLLOW @RAP gta 6", likes=7000),
                 v("yt_trailer", "GTA 6 Trailer 3 reaction", views=900000),
                 v("yt_guide", "GTA 6 beginner guide", views=20000, duration=600),
                 v("yt_long", "GTA 6 tips 3 hour stream", views=1000, duration=3 * 3600)]
        prompts = []

        def ask(p):
            prompts.append(p)
            return 'Sure: {"keep": ["yt_guide", "ig_tip", "nope", "yt_guide"]}'
        r = vt.triage(items, NOW, ask=ask)
        self.assertEqual([i["id"] for i in r.selected], ["yt_guide", "ig_tip"])  # Claude's order
        self.assertEqual(sorted(r.rejected), ["ig_bigfoot", "ig_plane", "ig_rap", "yt_long", "yt_trailer"])
        self.assertEqual(r.deferred, [])
        self.assertEqual(r.counts, {"candidates": 7, "rule_kept": 5, "triage_kept": 2, "selected": 2,
                                    "triage": "claude"})
        self.assertTrue(any("7 candidates → 5 rule-kept → 2 triage-kept (claude) → 2 within caps" in line
                            for line in self.logged()))
        # metadata only, the rule-kept ones, best rule score first
        rows = json.loads(prompts[0].split("DATA:\n", 1)[1])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0][0], "ig_tip")
        self.assertEqual(rows[0], ["ig_tip", "instagram", "GTA 6 money glitch", 5000, 90000, 5.0, None, None])
        self.assertIn('{"keep": ["<id>", ...]}', prompts[0])

    def test_row_text_capped_and_hit_rate_sent(self):
        prompts = []
        long = v("ig_a", "GTA 6 " + "x" * 400, text="caption", watched=True, duration=31.7)
        vt.triage([long], NOW, hit_rate=lambda i: 0.4, ask=lambda p: prompts.append(p) or '{"keep": []}')
        row = json.loads(prompts[0].split("DATA:\n", 1)[1])[0]
        self.assertEqual(len(row[2]), 300)
        self.assertEqual((row[6], row[7]), (31, 0.4))

    def test_only_top_60_sent_rest_deferred_not_seen(self):
        items = [v(f"ig_{n:03d}", likes=100000 - n) for n in range(65)]
        sent = []
        r = vt.triage(items, NOW, ask=lambda p: sent.append(json.loads(p.split("DATA:\n", 1)[1])) or
                      json.dumps({"keep": [row[0] for row in sent[0]]}))
        self.assertEqual(len(sent[0]), 60)
        # 30 kept over the IG cap + the 5 never sent: all left for a later run
        self.assertEqual(sorted(r.deferred), [f"ig_{n:03d}" for n in range(30, 65)])
        self.assertEqual(r.rejected, [])
        self.assertEqual(len(r.selected), 30)

    def test_caps_per_platform(self):
        items = ([v(f"ig_{n:02d}") for n in range(31)] + [v(f"yt_v{n:02d}") for n in range(12)] +
                 [v(f"yt_s{n:02d}", platform="youtube_short") for n in range(17)])
        r = vt.triage(items, NOW, ask=lambda p: json.dumps({"keep": [i["id"] for i in items]}))
        by = {}
        for i in r.selected:
            by[i["platform"]] = by.get(i["platform"], 0) + 1
        self.assertEqual(by, {"instagram": 30, "youtube": 6, "youtube_short": 15})
        self.assertEqual(sorted(r.deferred), ["ig_30", "yt_s15", "yt_s16"] + [f"yt_v{n:02d}" for n in range(6, 12)])
        self.assertEqual(vt.CAPS, {"instagram": 30, "youtube": 6, "youtube_short": 15})
        self.assertEqual(r.rejected, [])

    def test_empty_keep_is_not_trusted(self):
        # one bad answer must not mark every sent video seen: rule order instead, nothing rejected
        r = vt.triage([v("ig_a"), v("ig_b")], NOW, ask=lambda p: '{"keep": []}')
        self.assertEqual(([i["id"] for i in r.selected], r.rejected, r.counts["triage"]),
                         (["ig_a", "ig_b"], [], "rules"))

    def test_junk_markers_count_in_the_title_only_comment_bait_anywhere(self):
        # coordinator decision b: real tip reels end their captions with "news", "edit:", "price"...
        for text in ("Follow for daily GTA 6 news!", "Edit: it also works at night", "This is not a leak",
                     "the price of the car is 50k", "funny how nobody knows this"):
            self.assertIsNone(vt.junk(v("ig_a", "5 GTA 6 money tips you NEED to know", text=text)), text)
        self.assertIsNotNone(vt.junk(v("ig_b", "GTA 6 money tips", text='rob the pier\nComment "PIER" for the map')))
        self.assertIsNotNone(vt.junk(v("yt_c", "GTA 6 news: new heist", text="all about the heist")))

    def test_hashtags_do_not_trigger_junk(self):
        tip = v("ig_a", "Best GTA 6 money method", text="Rob the pier shop at night #gta6 #trailer #funny #edit #news")
        self.assertIsNone(vt.junk(tip))
        self.assertIsNotNone(vt.junk(v("ig_b", "GTA 6 funny moments #gta6")))  # the words themselves still count


class FallbackTest(Quiet):
    """C12: a failed or invalid triage answer → rule-score order, nothing rejected beyond the rules."""

    def items(self):
        return [v("ig_low", "GTA 6 clip", likes=10), v("ig_high", "GTA 6 money glitch guide", likes=50000),
                v("yt_junk", "GTA 6 trailer")]

    def check(self, ask):
        self.log.reset_mock()
        r = vt.triage(self.items(), NOW, ask=ask)
        self.assertEqual([i["id"] for i in r.selected], ["ig_high", "ig_low"])
        self.assertEqual(r.rejected, ["yt_junk"])
        self.assertEqual(r.counts["triage"], "rules")
        return r

    def test_failures_and_invalid_replies(self):
        def boom(p):
            raise RuntimeError("claude crashed")
        for reply in (None, "", "no json", '{"keep": "ig_high"}', '{"keep": [1, 2]}', '{"keep": ["unknown"]}',
                      '{"tips": []}', '["ig_high"]'):
            self.check(lambda p, reply=reply: reply)
            self.assertTrue(any("using rule-score order" in line for line in self.logged()), reply)
        self.check(boom)

    def test_dry_run_makes_no_call(self):
        ask = mock.Mock()
        r = vt.triage(self.items(), NOW, ask=None)
        ask.assert_not_called()
        self.assertEqual([i["id"] for i in r.selected], ["ig_high", "ig_low"])

    def test_parse_keep(self):
        self.assertEqual(vt.parse_keep('x {"a": 1} {"keep": ["b", "a", "b"]}', {"a", "b"}), ["b", "a"])
        self.assertIsNone(vt.parse_keep('{"keep": []}', {"a"}))
        self.assertIsNone(vt.parse_keep('{"keep": ["z"]}', {"a"}))


class NonFiniteTest(Quiet):
    """C17: inf/NaN duration, likes, views or posted are unknown values, never a crash."""

    def test_triage_survives_non_finite_numbers(self):
        inf, nan = float("inf"), float("nan")
        items = [v("ig_dinf", duration=inf), v("ig_dnan", duration=nan), v("ig_neg", duration=-inf),
                 v("ig_likes", likes=inf, plays=nan), v("yt_views", views=inf, likes=nan),
                 {**v("ig_posted"), "posted": inf}, {**v("ig_postnan"), "posted": nan}]
        sent = []
        res = vt.triage(items, NOW, hit_rate=lambda i: nan if i["id"] == "ig_likes" else 0.0,
                        ask=lambda p: sent.append(p) or None)
        # unknown duration → not a duration rejection; everything goes on to triage
        self.assertEqual(res.rejected, [])
        self.assertEqual(sorted(i["id"] for i in res.selected), sorted(i["id"] for i in items))
        rows = json.loads(sent[0].split("DATA:\n", 1)[1],
                          parse_constant=lambda c: self.fail(f"non-JSON constant {c} sent to Claude"))
        by = {r[0]: r for r in rows}
        for id_ in ("ig_dinf", "ig_dnan", "ig_neg"):
            self.assertIsNone(by[id_][6])
        self.assertEqual(by["ig_likes"][3:5], [None, None])
        self.assertEqual(by["yt_views"][3:5], [None, None])
        self.assertIsNone(by["ig_posted"][5])
        self.assertIsNone(by["ig_postnan"][5])
        self.assertIsNone(by["ig_likes"][7])

    def test_rule_score_is_finite(self):
        inf, nan = float("inf"), float("nan")
        for item in (v("ig_a", likes=inf), v("ig_b", plays=inf, likes=1), v("ig_c", comments=nan),
                     {**v("ig_d"), "posted": -inf}):
            self.assertTrue(math.isfinite(vt.rule_score(item, NOW, float("nan"))), item)

    def test_huge_ints_are_unknown_not_a_crash(self):
        huge = 10 ** 400  # math.isfinite overflows on it
        self.assertIsNone(vt.num(huge))
        res = vt.triage([v("ig_big", plays=huge, likes=huge, duration=huge)], NOW)
        self.assertEqual([i["id"] for i in res.selected], ["ig_big"])

    def test_instagram_numbers_reject_non_finite(self):
        import instagram
        for raw in ("Infinity", "-Infinity", "NaN", "inf", float("inf"), float("nan")):
            self.assertIsNone(instagram._num(raw), raw)
            self.assertIsNone(instagram._int(raw), raw)
        self.assertEqual(instagram._num("31.5"), 31.5)
        self.assertEqual(instagram._int("12"), 12)


if __name__ == "__main__":
    unittest.main()
