"""Every tip from each source: bigger article/Reddit text, smaller chunks, dense items alone, the
under-half retry (C5) and --catchup (C6). Claude, node, yt-dlp, whisper and api-anything are stubbed."""
import json, re, subprocess, sys, unittest
from pathlib import Path
from unittest import mock

import gta6_tips, instagram, tips_store
from tests.helpers import assert_contract
from tests.test_instagram import NOW, FakeRun, ok
from tests.test_pipeline import VideoBase, big_rd, payload_parts, rd_tip, wire_len, ytv
from tests.test_youtube import FakeYt

ROOT = Path(__file__).resolve().parent.parent


def tip(title, url, same_as=None):
    return {"title": title, "body": "Do the thing.", "category": "advice", "spoiler": False, "hint": None,
            "unverified": False, "steps": None, "sources": [{"name": "src", "url": url}], "same_as": same_as}


def item_of(payload):
    """The one DATA item of a dense / retry call."""
    (i,) = json.loads(payload_parts(payload)[1])
    return i


def news(n, title="GTA 6 guide", text="short", **kw):
    return {"id": f"nw_{n}", "source": "site.com", "title": title, "text": text, "url": f"https://site.com/a{n}", **kw}


class ArticleTextTest(unittest.TestCase):
    """C1: articles.mjs keeps 30,000 chars, add_article_text fetches up to 15 articles."""

    def test_articles_mjs_keeps_30000_chars_per_article(self):
        src = (ROOT / "node" / "articles.mjs").read_text()
        self.assertRegex(src, r"const MAX_CHARS = 30000;")
        self.assertIn(".slice(0, max)", src)
        self.assertRegex(src, r"\}, MAX_CHARS\);")
        self.assertNotIn("8000", src)

    def test_articles_mjs_puts_the_headline_first_whatever_its_length(self):
        src = (ROOT / "node" / "articles.mjs").read_text()
        self.assertIn('document.querySelector("h1")?.innerText || document.title', src)
        self.assertIn("[head, ...body]", src)
        self.assertRegex(src, r'querySelectorAll\("h2,h3,p,li"\)')  # the 30-char filter is for the body only
        self.assertIn('if (!body.length) return "";', src)  # a title-only page (bot wall, 404) is not read

    def test_in_and_out_files_are_private_to_the_call(self):
        home, paths = Path(self.tmp()), []

        def run(argv, **kw):
            paths.extend(argv[2:4])
            Path(argv[3]).write_text(json.dumps({"https://a.com/x": "text"}))
            return subprocess.CompletedProcess(argv, 0, stdout="ok 1/1", stderr="")

        with mock.patch.object(gta6_tips, "HOME", home), \
                mock.patch.object(gta6_tips.subprocess, "run", side_effect=run), mock.patch("builtins.print"):
            self.assertEqual(gta6_tips.fetch_articles(["https://a.com/x"]), {"https://a.com/x": "text"})
        self.assertEqual(len(paths), 2)
        for p in paths:
            self.assertFalse(Path(p).is_relative_to(home), p)  # never the shared HOME/.art_*.json
            self.assertFalse(Path(p).exists(), p)  # removed after the call
        self.assertEqual(list(home.iterdir()), [])

    def test_up_to_15_articles_get_full_text(self):
        self.assertEqual(gta6_tips.ARTICLE_LIMIT, 15)
        items = [news(n, title=f"GTA 6 tips part {n}") for n in range(20)]
        asked = []

        def run(argv, **kw):
            self.assertEqual(argv[1], str(gta6_tips.HOME / "node" / "articles.mjs"))
            urls = json.loads(Path(argv[2]).read_text())
            asked.extend(urls)
            Path(argv[3]).write_text(json.dumps({u: "full text of " + u for u in urls}))
            return subprocess.CompletedProcess(argv, 0, stdout=f"ok {len(urls)}/{len(urls)}", stderr="")

        with mock.patch.object(gta6_tips, "HOME", Path(self.tmp())), \
                mock.patch.object(gta6_tips.subprocess, "run", side_effect=run), mock.patch("builtins.print"):
            gta6_tips.add_article_text(items)
        self.assertEqual(asked, [i["url"] for i in items[:15]])
        self.assertTrue(all(i["text"] == "full text of " + i["url"] for i in items[:15]))
        self.assertTrue(all(i["text"] == "short" for i in items[15:]))

    def tmp(self):
        import tempfile
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        return d.name


class RedditTextTest(unittest.TestCase):
    """C2: a Reddit post's text is sent up to 6,000 chars (was 2,500)."""

    def test_selftext_capped_at_6000(self):
        posts = [{"id": "p1", "title": "GTA 6 tip", "selftext": "tip " * 4000, "subreddit": "GTA6", "created_utc": 1},
                 {"id": "p2", "title": "GTA 6 tip", "selftext": "x" * 3000, "subreddit": "GTA6", "created_utc": 1}]
        with mock.patch.object(gta6_tips, "arctic_recent", side_effect=lambda sub, h: posts if sub == "GTA6" else []), \
                mock.patch.object(gta6_tips, "playwright_reddit", return_value=([], False)), \
                mock.patch("builtins.print"):
            items, _ = gta6_tips.reddit(24)
        by = {i["id"]: i for i in items}
        self.assertEqual(len(by["rd_p1"]["text"]), 6000)
        self.assertEqual(by["rd_p1"]["text"], ("tip " * 4000)[:6000])
        self.assertEqual(len(by["rd_p2"]["text"]), 3000)


class ChunkLimitsTest(unittest.TestCase):
    """C3: Reddit/news chunks hold ≤30 items and ≤40,000 JSON chars, ≤8 chunks; the rest stays out."""

    def test_constants(self):
        self.assertEqual((gta6_tips.CHUNK_ITEMS, gta6_tips.CHUNK_CHARS, gta6_tips.MAX_CHUNKS), (30, 40_000, 8))

    def test_at_most_30_items_per_chunk(self):
        items = [big_rd(n, 10) for n in range(61)]  # tiny: only the item cap splits them
        calls, rest = gta6_tips.plan_calls(items)
        self.assertEqual(sorted(len(c) for _, c in calls), [20, 20, 21])  # 3 chunks, spread evenly
        self.assertEqual(rest, [])

    def test_at_most_8_chunks_lowest_signal_left_out(self):
        items = [big_rd(n, 10) for n in range(250)]
        calls, rest = gta6_tips.plan_calls(items)
        self.assertEqual([k for k, _ in calls], ["chunk"] * 8)
        self.assertTrue(all(len(c) == 30 for _, c in calls))
        self.assertEqual([i["id"] for i in rest], [f"rd_{n:03d}" for n in range(240, 250)])

    def test_40000_chars_per_chunk(self):
        items = [big_rd(n, 6000) for n in range(20)]  # ≈6.1k each: 6 fit in 40k
        calls, rest = gta6_tips.plan_calls(items)
        self.assertEqual(rest, [])
        for _, c in calls:
            self.assertLessEqual(wire_len(c), 40_000)
        self.assertEqual(len(calls), 4)


class ListCountTest(unittest.TestCase):
    """C4 detection: a number 5-99 followed within 3 words by tips|tricks|... (the 6 of "GTA 6" never counts)."""

    def test_titles(self):
        cases = {
            "10 GTA 6 Tips You Need To Know": 10,
            "GTA 6: 25 Things You Didn't Know": 25,
            "Top 7 hidden secrets in Vice City": 7,
            "5 cool new GTA VI features": 5,
            "15+ Hidden Details in GTA 6": 15,
            "99 settings to change": 99,
            "12 Beginner Mistakes to avoid": 12,
            "8 ways to make money fast": 8,
            "6 tricks": 6,
            "GTA 6 tips and tricks": None,
            "GTA6 secrets": None,
            "Grand Theft Auto VI 6 tips": 6,
            "Grand Theft Auto 6 Secrets": None,
            "4 tips for beginners": None,
            "100 tips": None,
            "$50 tips": None,
            "1.5 tips": None,
            "10 hours in and here are my tips": None,  # tips is the 6th word after the number
            "10 really very good tips": None,  # tips is the 4th word after the number
            "10 really good tips": 10,  # 3rd word
            "GTA 6 beginner tips": None,
            "GTA 6 Trailer 2: 10 hidden details you missed": 10,  # a smaller number just before the real N
            "GTA 6 trailer 3: 7 things we learned": 7,
            "GTA 6 Trailer 3 - 15 Details": 15,
            "Part 2 of 12 tips": 12,
            "After 12 hours: tips": None,  # not across a sentence break
            "I played 20 hours. Tips": None,
            "": None,
        }
        for title, n in cases.items():
            self.assertEqual(gta6_tips.list_count(title), n, title)
        self.assertIsNone(gta6_tips.list_count(None))

    def test_runs_of_dashes_or_quotes_take_linear_time(self):
        import time
        for text in ("10 " + "-" * 5000, "5 " + "'" * 5000, "Update 2\n\n" + "-" * 5000, "10 a-" * 1000 + "b",
                     "7 " + "- " * 2500, "12 " + "’" * 5000 + " tips"):
            start = time.perf_counter()
            gta6_tips.list_count(text)
            gta6_tips.announced({"title": text, "text": text})
            self.assertLess(time.perf_counter() - start, 0.5, text[:20])
        self.assertEqual(gta6_tips.list_count("10 beginner-friendly tips"), 10)
        self.assertEqual(gta6_tips.list_count("7 can't-miss secrets"), 7)

    def test_announced_title_then_text_then_transcript(self):
        self.assertEqual(gta6_tips.announced({"title": "20 tips", "text": "here are 9 tips"}), 20)
        self.assertEqual(gta6_tips.announced({"title": "Guide", "text": "Intro. Here are 9 tips for you"}), 9)
        self.assertIsNone(gta6_tips.announced({"title": "Guide", "text": "x" * 300 + " 9 tips"}))  # past 300 chars
        self.assertEqual(gta6_tips.announced({"title": "", "text": "", "transcript": "today 11 secrets"}), 11)
        self.assertIsNone(gta6_tips.announced({"title": "Guide", "text": None}))

    def test_dense_items(self):
        self.assertTrue(gta6_tips.is_dense(news(1, text="x" * 4000)))
        self.assertFalse(gta6_tips.is_dense(news(1, text="x" * 3999)))
        self.assertFalse(gta6_tips.is_dense(big_rd(1, 9000)))  # a long Reddit post is no article
        self.assertTrue(gta6_tips.is_dense({**big_rd(1, 10), "title": "12 tips I learned"}))
        self.assertTrue(gta6_tips.is_dense(ytv("aaaaaaaaaaa", title="GTA 6: 10 secrets")))
        self.assertFalse(gta6_tips.is_dense(ytv("aaaaaaaaaaa", title="GTA 6 beginner tips")))
        self.assertFalse(gta6_tips.is_dense(news(1, title="Guide", text="here are 12 tips")))  # text N alone: not dense


class DensePlanTest(unittest.TestCase):
    """C4 planning: each dense item alone (videos too), at most 10, extras fall back."""

    def test_dense_items_alone_rest_as_before(self):
        art, lst, vid = news(1, text="x" * 5000), {**big_rd(2, 10), "title": "7 tricks"}, \
            {**ytv("aaaaaaaaaaa", title="GTA 6: 10 secrets"), "transcript": "t"}
        plain, pvid = big_rd(3, 10), {**ytv("bbbbbbbbbbb"), "transcript": "t"}
        calls, rest = gta6_tips.plan_calls([vid, pvid, art, plain, lst])
        self.assertEqual(calls, [("dense call", [vid]), ("dense call", [art]), ("dense call", [lst]),
                                 ("chunk", [plain]), ("video call", [pvid])])
        self.assertEqual(rest, [])

    def test_at_most_10_dense_calls_extras_fall_back(self):
        dense = [{**big_rd(n, 10), "title": f"{n + 5} tips"} for n in range(12)]
        dvids = [{**ytv(f"v{n:010d}", title="10 secrets"), "transcript": "t"} for n in range(2)]
        calls, rest = gta6_tips.plan_calls(dense + dvids)
        kinds = [k for k, _ in calls]
        self.assertEqual(kinds, ["dense call"] * 10 + ["chunk", "video call"])
        self.assertEqual([c[0]["id"] for k, c in calls if k == "dense call"], [i["id"] for i in dense[:10]])
        self.assertEqual(calls[10][1], dense[10:])
        self.assertEqual(calls[11][1], dvids)
        self.assertEqual(rest, [])

    def test_random_batches_hold_the_invariants(self):
        import random
        rnd = random.Random(5)
        for _ in range(300):
            items = []
            for n in range(rnd.randint(0, 60)):
                r = rnd.random()
                if r < .3:
                    items.append({**ytv(f"v{n:010d}", title=rnd.choice(["GTA 6 tips", "12 secrets"])),
                                  "transcript": "t" * rnd.choice([0, 9000])})
                elif r < .5:
                    items.append(news(n, title=rnd.choice(["guide", "9 hacks"]), text="x" * rnd.choice([10, 4500])))
                else:
                    items.append({**big_rd(n, rnd.choice([10, 6000, 30_000])), "title": rnd.choice(["tip", "6 tips"])})
            calls, rest = gta6_tips.plan_calls(items)
            got = [i["id"] for _, c in calls for i in c] + [i["id"] for i in rest]
            self.assertEqual(sorted(got), sorted(i["id"] for i in items))
            dense = [c for k, c in calls if k == "dense call"]
            self.assertLessEqual(len(dense), 10)
            self.assertTrue(all(len(c) == 1 and gta6_tips.is_dense(c[0]) for c in dense))
            if len(dense) < 10:  # no dense item rides in a shared call unless 10 are already alone
                self.assertFalse(any(gta6_tips.is_dense(i) for k, c in calls if k != "dense call" for i in c))
            for k, c in calls:
                if k == "chunk":
                    self.assertLessEqual(len(c), 30)
                    self.assertTrue(len(c) == 1 or wire_len(c) <= 40_000)
            self.assertLessEqual(sum(k == "chunk" for k, _ in calls), 8)


class DenseMainBase(VideoBase):
    def run_items(self, items, reply, videos=(), argv=("gta6_tips.py",), **fake_kw):
        """main() with these Reddit items, no news; `reply(payload)` answers every tips call."""
        self.fake, self.payloads = FakeYt(**fake_kw), []

        def answer(payload, *a, **k):
            self.payloads.append(payload)
            return reply(payload)

        with mock.patch.object(gta6_tips, "reddit", return_value=(list(items), False)), \
                mock.patch.object(gta6_tips, "news", return_value=[]), \
                mock.patch.object(gta6_tips, "youtube", return_value=list(videos)), \
                mock.patch.object(gta6_tips.youtube_text.subprocess, "run", self.fake), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=answer), \
                mock.patch.object(sys, "argv", list(argv)), mock.patch("builtins.print"):
            return gta6_tips.main()

    def store(self):
        return json.loads(self.tips.read_text())


class DenseMainTest(DenseMainBase):
    """C4 in main(): dense items in calls of their own with the N line; C7: the run's total calls are logged."""

    def test_dense_payload_names_n_and_asks_for_every_tip(self):
        listed, plain = {**big_rd(1, 10), "title": "12 tips for the first hour"}, big_rd(2, 10)

        def reply(payload):
            data = json.loads(payload_parts(payload)[1])
            return json.dumps({"tips": [tip(f"Tip {n} of {i['id']}", i["url"]) for i in data
                                        for n in range(12 if i["id"] == "rd_001" else 1)]})

        self.assertFalse(self.run_items([listed, plain], reply))
        self.assertEqual(len(self.payloads), 2)
        dense, chunk = self.payloads
        self.assertEqual(item_of(dense)["id"], "rd_001")
        self.assertIn("This call's DATA is ONE source, and it presents 12 tips. Output every distinct tip", dense)
        self.assertNotIn("ONE source", chunk)
        self.assertEqual([i["id"] for i in json.loads(payload_parts(chunk)[1])], ["rd_002"])
        self.assertTrue(dense.startswith(gta6_tips.PROMPT))  # the rules are unchanged, the line is added
        self.assertEqual(len(self.store()["tips"]), 13)
        assert_contract(self, self.store())
        self.assertIn("claude dense call 1/1: 1 items, 0k chars → 12 tips", self.logged)
        self.assertIn("claude: 2 tips calls (1 dense, 1 text chunks, 0 video calls, 0 retries), 0 failed", self.logged)

    def test_long_article_without_n_gets_the_every_tip_line(self):
        art = news(1, text="Intro words. " * 400)
        with mock.patch.object(gta6_tips, "news", return_value=[art]):
            self.fake, self.payloads = FakeYt(), []
            with mock.patch.object(gta6_tips, "reddit", return_value=([], False)), \
                    mock.patch.object(gta6_tips, "youtube", return_value=[]), \
                    mock.patch.object(gta6_tips, "run_claude",
                                      side_effect=lambda p, *a, **k: self.payloads.append(p) or '{"tips": []}'), \
                    mock.patch("builtins.print"):
                self.assertFalse(gta6_tips.main())
        (p,) = self.payloads
        self.assertIn("This call's DATA is ONE long source with many tips. Output every distinct tip", p)
        self.assertNotIn("presents", p.split("DATA:\n")[0].split(gta6_tips.RULES)[1])
        self.assertIn("nw_1", self.state_json()["seen"])

    def test_dense_video_alone_and_counted_once(self):
        vids = [ytv("aaaaaaaaaaa", title="GTA 6: 10 secrets"), ytv("bbbbbbbbbbb")]
        self.keep = ["yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"]

        def reply(payload):
            return json.dumps({"tips": [tip(f"Tip {n} {i['id']}", i["url"]) for i in json.loads(payload_parts(payload)[1])
                                        for n in range(5)]})

        self.assertFalse(self.run_items([], reply, videos=vids, default={"auto": ["en"]}))
        self.assertEqual([[i["id"] for i in json.loads(payload_parts(p)[1])] for p in self.payloads],
                         [["yt_aaaaaaaaaaa"], ["yt_bbbbbbbbbbb"]])
        self.assertIn("presents 10 tips", self.payloads[0])
        self.assertNotIn("ONE source", self.payloads[1])
        self.assertTrue(any(l.startswith("claude dense call 1/1: 1 videos") for l in self.logged), self.logged)
        self.assertTrue(any(l.startswith("claude video call 1/1: 1 videos") for l in self.logged), self.logged)
        self.assertTrue({"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"} <= set(self.state_json()["seen"]))

    def test_failed_dense_text_call_keeps_last_run_and_item_unseen(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        listed, plain = {**big_rd(1, 10), "title": "9 hacks"}, big_rd(2, 10)
        code = self.run_items([listed, plain], lambda p: None if "ONE source" in p else
                              json.dumps({"tips": [rd_tip(2)]}))
        self.assertFalse(code)
        state = self.state_json()
        self.assertEqual(set(state["seen"]), {"rd_002"})
        self.assertEqual(state["last_run"], 1)
        self.assertIn("Claude failed on 1 of 2 calls — rest saved", self.notes)

    def test_no_llm_counts_dense_calls(self):
        items = [{**big_rd(1, 10), "title": "9 hacks"}, big_rd(2, 10)]
        self.run_items(items, lambda p: self.fail("sent"), argv=("gta6_tips.py", "--no-llm"))
        self.assertTrue(any("2 items in 1 dense calls + 1 text chunks + 0 video calls not sent" in l
                            for l in self.logged), self.logged)


class RetryTest(DenseMainBase):
    """C5: N≥5 announced and fewer than ceil(N/2) tips citing the source → one retry for only the missing ones."""

    def run_retry(self, n_announced, first, second=None, existing=None, title=None):
        """One dense Reddit item announcing `n_announced`; the first call returns `first` tips, the retry `second`."""
        if existing:
            self.tips.parent.mkdir(exist_ok=True)
            tips_store.save(self.tips, tips_store.merge(tips_store.empty(), existing, "2026-11-01T00:00:00Z")[0],
                            "2026-11-01T00:00:00Z")
        item = {**big_rd(1, 10), "title": title or f"{n_announced} tips for heists"}
        replies = [first, second]

        def reply(payload):
            r = replies.pop(0)
            return r(payload) if callable(r) else r

        code = self.run_items([item], reply)
        return code, item

    def tips_for(self, k, prefix="Found"):
        return json.dumps({"tips": [tip(f"{prefix} tip {n}", "https://www.reddit.com/comments/1") for n in range(k)]})

    def test_under_half_retries_once_with_n_and_found_titles_and_merges(self):
        code, item = self.run_retry(15, self.tips_for(7), self.tips_for(6, "Missing"))
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 2)
        retry = self.payloads[1]
        self.assertEqual(item_of(retry)["id"], "rd_001")
        found = json.dumps([f"Found tip {n}" for n in range(7)])
        self.assertIn(f"- RETRY: this source presents 15 tips, but only these 7 were found in it so far: {found}. "
                      "Output only the missing ones", retry)
        self.assertNotIn("RETRY", self.payloads[0])
        titles = sorted(t["title"] for t in self.store()["tips"])
        self.assertEqual(len(titles), 13)
        self.assertIn("Missing tip 5", titles)
        assert_contract(self, self.store())
        self.assertIn("https://www.reddit.com/comments/1: 15 announced, 7 found → retry → 6", self.logged)
        self.assertIn("claude: 2 tips calls (1 dense, 0 text chunks, 0 video calls, 1 retries), 0 failed", self.logged)
        self.assertEqual(self.notes, ["13 new tips, 0 updated"])

    def test_half_or_more_no_retry(self):
        self.run_retry(15, self.tips_for(8))
        self.assertEqual(len(self.payloads), 1)
        self.assertFalse(any("announced" in l for l in self.logged), self.logged)

    def test_odd_n_needs_the_rounded_up_half(self):
        self.run_retry(5, self.tips_for(3))  # ceil(5/2) = 3: no retry
        self.assertEqual(len(self.payloads), 1)

    def test_odd_n_one_under_the_half_retries(self):
        self.run_retry(5, self.tips_for(2), '{"tips": []}')
        self.assertEqual(len(self.payloads), 2)

    def test_retry_only_once_even_if_still_short(self):
        code, _ = self.run_retry(20, self.tips_for(1), self.tips_for(1, "Second"))
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 2)
        self.assertIn("https://www.reddit.com/comments/1: 20 announced, 1 found → retry → 1", self.logged)

    def test_same_as_hits_count_as_found(self):
        old = [tip(f"Old tip {n}", "https://www.reddit.com/comments/old") for n in range(4)]
        ids = [tips_store.make_id(t["title"]) for t in old]
        first = json.dumps({"tips": [tip(f"Old tip {n} again", "https://www.reddit.com/comments/1", same_as=ids[n])
                                     for n in range(4)] + [tip("Brand new", "https://www.reddit.com/comments/1")]})
        self.run_retry(10, first, existing=old)
        self.assertEqual(len(self.payloads), 1)  # 5 found (4 same_as + 1 new) = ceil(10/2): no retry
        store = {t["id"]: t for t in self.store()["tips"]}
        self.assertEqual(len(store[ids[0]]["sources"]), 2)

    def test_tips_citing_other_urls_do_not_count(self):
        other = json.dumps({"tips": [tip(f"Other {n}", "https://www.reddit.com/comments/1"
                                         if n == 0 else "https://elsewhere.com/x") for n in range(6)]})
        self.run_retry(6, other, '{"tips": []}')
        self.assertEqual(len(self.payloads), 2)
        self.assertIn("https://www.reddit.com/comments/1: 6 announced, 1 found → retry → 0", self.logged)

    def test_retry_failure_keeps_the_first_answer(self):
        code, _ = self.run_retry(12, self.tips_for(2), None)
        self.assertFalse(code)
        self.assertEqual(len(self.store()["tips"]), 2)
        self.assertIn("https://www.reddit.com/comments/1: 12 announced, 2 found → retry → failed", self.logged)
        self.assertNotIn("Claude failed", " ".join(self.notes))
        self.assertIn("rd_001", self.state_json()["seen"])

    def test_retry_sources_limited_to_the_item(self):
        second = json.dumps({"tips": [tip("Promo", "https://bit.ly/x"), tip("Real", "https://www.reddit.com/comments/1")]})
        self.run_retry(8, self.tips_for(1), second)
        titles = {t["title"] for t in self.store()["tips"]}
        self.assertEqual(titles, {"Found tip 0", "Real"})

    def test_announced_in_text_retries_a_chunk_item(self):
        item = {**big_rd(1, 10), "title": "My heist notes", "text": "Here are 10 tips I picked up: ..."}
        replies = [self.tips_for(2), self.tips_for(4, "More")]
        self.run_items([item], lambda p: replies.pop(0))
        self.assertEqual(len(self.payloads), 2)
        self.assertNotIn("ONE source", self.payloads[0])  # not dense: it went in a normal chunk
        self.assertIn("presents 10 tips", self.payloads[1])
        self.assertIn("https://www.reddit.com/comments/1: 10 announced, 2 found → retry → 4", self.logged)

    def test_at_most_10_retries_per_run(self):
        items = [{**big_rd(n, 10), "title": f"Notes {n}", "text": "Here are 10 tips:"} for n in range(12)]
        self.assertFalse(self.run_items(items, lambda p: '{"tips": []}'))
        self.assertEqual(len(self.payloads), 1 + 10)  # one chunk, then 10 retries in item order
        retried = [item_of(p)["id"] for p in self.payloads[1:]]
        self.assertEqual(retried, [i["id"] for i in items[:10]])
        self.assertIn("claude: 2 more retries due over the 10 per-run limit; not sent", self.logged)
        self.assertIn("claude: 11 tips calls (0 dense, 1 text chunks, 0 video calls, 10 retries), 0 failed", self.logged)

    def test_failed_retries_count_in_the_total_line(self):
        self.run_retry(12, self.tips_for(2), None)
        self.assertIn("claude: 2 tips calls (1 dense, 0 text chunks, 0 video calls, 1 retries), 1 failed", self.logged)

    def test_retry_sees_first_answer_in_existing(self):
        self.run_retry(10, self.tips_for(2), '{"tips": []}')
        existing = payload_parts(self.payloads[1])[0]
        self.assertEqual(sorted(e[1] for e in existing), ["Found tip 0", "Found tip 1"])


# ---------- --catchup ----------
ARTICLE = "https://www.site.com/gta-6-guide"
ART_ID = "nw_gta 6 guide: 25 things to do first"  # news()'s id: "nw_" + the headline lowercased
WATCH = "https://www.youtube.com/watch?v=aaaaaaaaaaa&t=30s"
SHORT = "https://youtube.com/shorts/bbbbbbbbbbb"
YOUTU_BE = "https://youtu.be/ccccccccccc?si=x"
REEL = "https://www.instagram.com/reel/RCODE1/"


def media_edge(code, caption="12 GTA 6 tips you missed", user="pro"):
    return {"node": {"media": {"code": code, "pk": "1", "taken_at": NOW - 90 * 86400, "like_count": 50,
                               "caption": {"text": caption}, "user": {"username": user, "pk": "77"},
                               "video_versions": [{"url": f"https://scontent.cdninstagram.com/{code}.mp4"}]}}}


class UrlKindTest(unittest.TestCase):
    def test_kinds_by_host(self):
        k = gta6_tips.url_kind
        self.assertEqual(k(WATCH), ("youtube", "aaaaaaaaaaa", False))
        self.assertEqual(k("https://m.youtube.com/watch?v=aaaaaaaaaaa"), ("youtube", "aaaaaaaaaaa", False))
        self.assertEqual(k(SHORT), ("youtube", "bbbbbbbbbbb", True))
        self.assertEqual(k(YOUTU_BE), ("youtube", "ccccccccccc", False))
        self.assertEqual(k(REEL), ("instagram", "RCODE1", None))
        self.assertEqual(k("https://instagram.com/p/PCODE/"), ("instagram", "PCODE", None))
        self.assertEqual(k("https://www.instagram.com/reels/RC2/"), ("instagram", "RC2", None))
        self.assertEqual(k("https://www.instagram.com/some.user/reel/RC3/"), ("instagram", "RC3", None))
        self.assertEqual(k("https://www.youtube.com/live/ddddddddddd?si=1"), ("youtube", "ddddddddddd", False))
        self.assertEqual(k("https://www.youtube.com/embed/eeeeeeeeeee"), ("youtube", "eeeeeeeeeee", False))
        for bad in ("http://[bad", "ftp://site.com/x", "site.com/x", "", "https://"):
            self.assertEqual(k(bad), ("bad", bad, None), bad)
        for url in (ARTICLE, "https://www.reddit.com/r/GTA6/comments/x/y", "https://www.youtube.com/@chan",
                    "https://www.instagram.com/someone/", "https://notyoutube.com/watch?v=aaaaaaaaaaa"):
            self.assertEqual(k(url), ("article", url, None), url)


class CatchupTest(DenseMainBase):
    """C6: --catchup URL ... re-reads each url with the existing fetchers, one dense call each (+ retry), merges,
    marks only these seen, saves under the run lock and publishes once; no feed scraping."""

    def setUp(self):
        super().setUp()
        self.articles = {ARTICLE: "GTA 6 guide: 25 things to do first\nStep one words."}
        self.api = {"mediaInfo": lambda args: ok([media_edge(args["code"])])}
        self.fetched = []
        scrapers = ("reddit", "news", "youtube", "youtube_watch", "add_article_text")
        for name in scrapers:
            p = mock.patch.object(gta6_tips, name, side_effect=AssertionError(f"{name} scraped"))
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(gta6_tips.instagram, "collect", side_effect=AssertionError("instagram scraped"))
        p.start()
        self.addCleanup(p.stop)

    def fetch_articles(self, urls):
        self.fetched.append(list(urls))
        return {u: self.articles[u] for u in urls if u in self.articles}

    def per_item(self, n=1):
        def reply(payload):
            i = item_of(payload)
            return json.dumps({"tips": [tip(f"Tip {k} from {i['id']}", i["url"]) for k in range(n)]})
        return reply

    def run_catchup(self, urls, reply=None, no_llm=False, yt=None):
        self.fake, self.payloads = FakeRun(api=self.api, fallback=yt or FakeYt(default={"auto": ["en"]})), []
        reply = reply or self.per_item(20)

        def answer(payload, *a, **k):
            self.payloads.append(payload)
            return reply(payload)

        argv = ["gta6_tips.py", "--catchup", *urls] + (["--no-llm"] if no_llm else [])
        with mock.patch.object(subprocess, "run", self.fake), \
                mock.patch.object(gta6_tips, "fetch_articles", side_effect=self.fetch_articles), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=answer), \
                mock.patch.object(sys, "argv", argv), mock.patch("builtins.print"):
            return gta6_tips.main()

    def test_every_kind_fetched_and_sent_alone_merged_marked_seen_published_once(self):
        old_state = {"seen": {"rd_old": NOW - 30 * 86400, "yt_xxxxxxxxxxx": NOW - 3600}, "last_run": 5,
                     "fail_counts": {"yt_zzzzzzzzzzz": {"n": 1, "first": NOW - 99 * 86400}}, "other": [1]}
        self.state.write_text(json.dumps(old_state))
        code = self.run_catchup([ARTICLE, WATCH, SHORT, YOUTU_BE, REEL])
        self.assertEqual(code, 0)
        sent = [item_of(p) for p in self.payloads]
        self.assertEqual(len(sent), 5)  # 20 tips each ≥ ceil(N/2): no retries
        by = {i["id"]: i for i in sent}
        self.assertEqual(set(by), {ART_ID, "yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb", "yt_ccccccccccc", "ig_RCODE1"})
        self.assertEqual(by[ART_ID]["text"], self.articles[ARTICLE])
        self.assertEqual(by[ART_ID]["url"], ARTICLE)
        self.assertEqual(by["yt_aaaaaaaaaaa"]["url"], "https://www.youtube.com/watch?v=aaaaaaaaaaa")
        self.assertEqual(by["yt_bbbbbbbbbbb"]["url"], "https://www.youtube.com/shorts/bbbbbbbbbbb")
        self.assertEqual(by["yt_aaaaaaaaaaa"]["transcript"], "auto en words")
        self.assertEqual(by["yt_aaaaaaaaaaa"]["source"], "YouTube: Chan")
        self.assertEqual(by["ig_RCODE1"]["source"], "Instagram: @pro")
        self.assertIn("RCODE1", by["ig_RCODE1"]["transcript"])  # whisper ran on the downloaded reel
        self.assertEqual(by["ig_RCODE1"]["url"], "https://www.instagram.com/reel/RCODE1/")
        self.assertEqual(self.fetched, [[ARTICLE]])
        for p in self.payloads:
            self.assertIn("This call's DATA is ONE ", p)
        self.assertIn("presents 25 tips", [p for p in self.payloads if item_of(p)["id"].startswith("nw_")][0])
        self.assertIn("presents 12 tips", [p for p in self.payloads if item_of(p)["id"] == "ig_RCODE1"][0])
        store = self.store()
        assert_contract(self, store)
        self.assertEqual(len(store["tips"]), 100)
        state = self.state_json()
        new = {k: v for k, v in state["seen"].items() if k not in old_state["seen"]}
        self.assertEqual(new, {x: NOW for x in by})
        self.assertEqual({**state, "seen": old_state["seen"]}, old_state)  # nothing else in state.json changes
        self.publish.assert_called_once()
        self.assertTrue(any(l.startswith("catchup: 5/5 urls sent, 100 tips from Claude, 100 added") for l in self.logged),
                        self.logged)
        self.assertIn("claude: 5 tips calls (5 dense, 0 text chunks, 0 video calls, 0 retries), 0 failed", self.logged)

    def test_old_and_long_videos_are_still_read(self):
        yt = FakeYt({"aaaaaaaaaaa": {"upload_date": "20250101"},  # older than the 14-day rule
                     "ccccccccccc": {"duration": 900}}, default={"auto": ["en"]})  # no captions: whisper
        code = self.run_catchup([WATCH, YOUTU_BE], yt=yt)
        self.assertEqual(code, 0)
        self.assertEqual({item_of(p)["id"] for p in self.payloads}, {"yt_aaaaaaaaaaa", "yt_ccccccccccc"})

    def test_youtube_title_from_yt_dlp_names_n(self):
        yt = FakeYt({"aaaaaaaaaaa": {"auto": ["en"], "title": "25 GTA 6 Secrets"}})
        replies = [self.per_item(4), self.per_item(9)]
        self.assertEqual(self.run_catchup([WATCH], lambda p: replies.pop(0)(p), yt=yt), 0)
        self.assertEqual(item_of(self.payloads[0])["title"], "25 GTA 6 Secrets")
        self.assertIn("presents 25 tips", self.payloads[0])
        self.assertIn("https://www.youtube.com/watch?v=aaaaaaaaaaa: 25 announced, 4 found → retry → 9", self.logged)

    def test_same_as_dedupes_against_the_library(self):
        tid = tips_store.make_id("Rob the pier shop")
        self.tips.parent.mkdir(exist_ok=True)
        tips_store.save(self.tips, tips_store.merge(tips_store.empty(), [tip("Rob the pier shop", "https://a.com/x")],
                                                    "2026-11-01T00:00:00Z")[0], "2026-11-01T00:00:00Z")

        def reply(payload):
            self.assertIn(tid, json.dumps(payload_parts(payload)[0]))
            return json.dumps({"tips": [tip("Pier shop robbery", ARTICLE, same_as=tid)] +
                               [tip(f"New {n}", ARTICLE) for n in range(12)]})

        self.assertEqual(self.run_catchup([ARTICLE], reply), 0)
        store = {t["id"]: t for t in self.store()["tips"]}
        self.assertEqual(len(store), 13)
        self.assertEqual([s["url"] for s in store[tid]["sources"]], ["https://a.com/x", ARTICLE])

    def test_under_half_retries_in_catchup(self):
        replies = [self.per_item(3), self.per_item(9)]
        self.assertEqual(self.run_catchup([ARTICLE], lambda p: replies.pop(0)(p)), 0)
        self.assertEqual(len(self.payloads), 2)
        self.assertIn("RETRY: this source presents 25 tips, but only these 3 were found", self.payloads[1])
        self.assertIn(f"{ARTICLE}: 25 announced, 3 found → retry → 9", self.logged)

    def test_a_failed_fetch_is_logged_and_the_rest_continue(self):
        self.api = {"mediaInfo": ok([])}  # reel not in the feed
        bad_yt = "https://www.youtube.com/watch?v=short"
        code = self.run_catchup([ARTICLE, "https://site.com/broken", REEL, bad_yt, WATCH],
                                yt=FakeYt({"aaaaaaaaaaa": {"fail": True}}))
        self.assertEqual(code, 1)  # something was not read
        self.assertEqual([item_of(p)["id"] for p in self.payloads], [ART_ID])
        self.assertEqual(set(self.state_json()["seen"]), {ART_ID})
        self.assertEqual(len(self.store()["tips"]), 20)
        self.publish.assert_called_once()
        for url in ("https://site.com/broken", REEL, bad_yt, WATCH):
            self.assertTrue(any(l.startswith(f"catchup {url}") for l in self.logged), (url, self.logged))

    def test_instagram_stop_is_a_failed_url(self):
        self.api = {"mediaInfo": {"ok": False, "class": "rate", "reason": "slow down"}}
        code = self.run_catchup([REEL, ARTICLE])
        self.assertEqual(code, 1)
        self.assertEqual([item_of(p)["id"] for p in self.payloads], [ART_ID])
        self.assertTrue(any(l.startswith(f"catchup {REEL}: instagram failed") for l in self.logged), self.logged)

    def test_after_an_instagram_stop_no_more_reel_calls(self):
        self.api = {"mediaInfo": {"ok": False, "class": "rate", "reason": "slow down"}}
        reel2 = "https://www.instagram.com/reel/RCODE2/"
        self.assertEqual(self.run_catchup([REEL, reel2, ARTICLE]), 1)
        self.assertEqual(self.fake.ops(), ["mediaInfo"])
        self.assertTrue(any(l.startswith(f"catchup {reel2}: instagram stopped for this run") for l in self.logged),
                        self.logged)
        self.assertEqual([item_of(p)["id"] for p in self.payloads], [ART_ID])

    def test_bad_url_is_logged_and_the_rest_continue(self):
        self.assertEqual(self.run_catchup(["http://[bad", ARTICLE]), 1)
        self.assertIn("catchup http://[bad: not an http(s) url; skipped", self.logged)
        self.assertEqual([item_of(p)["id"] for p in self.payloads], [ART_ID])

    def test_failed_retry_exits_1_but_keeps_the_tips(self):
        replies = [self.per_item(3), lambda p: None]
        self.assertEqual(self.run_catchup([ARTICLE], lambda p: replies.pop(0)(p)), 1)
        self.assertEqual(len(self.store()["tips"]), 3)
        self.assertIn(ART_ID, self.state_json()["seen"])
        self.publish.assert_called_once()

    def test_two_urls_with_one_headline_are_both_sent(self):
        other = "https://www.site.com/other-guide"
        self.articles = {ARTICLE: "Site Name\n" + "First guide body text here. " * 10,
                         other: "Site Name\n" + "Second guide body text here. " * 10}
        self.assertEqual(self.run_catchup([ARTICLE, other], self.per_item(3)), 0)
        self.assertEqual([item_of(p)["url"] for p in self.payloads], [ARTICLE, other])
        self.assertEqual(set(self.state_json()["seen"]), {"nw_site name", "nw_" + other})
        self.assertIn(f"catchup {other}: same headline as {ARTICLE}; kept apart under its url", self.logged)

    def test_short_headline_still_names_n(self):
        self.articles = {ARTICLE: "15 GTA 6 Tips\n" + "Body words that go on and on. " * 200}
        self.run_catchup([ARTICLE], self.per_item(20))
        (p,) = self.payloads
        self.assertIn("presents 15 tips", p)
        self.assertEqual(item_of(p)["id"], "nw_15 gta 6 tips")

    def test_nothing_readable_sends_and_writes_nothing(self):
        self.assertEqual(self.run_catchup(["https://site.com/broken"]), 1)
        self.assertEqual(self.payloads, [])
        self.assertFalse(self.tips.exists())
        self.assertFalse(self.state.exists())
        self.publish.assert_not_called()

    def test_every_call_failed_saves_nothing(self):
        self.state.write_text(json.dumps({"seen": {}}))
        before = self.state.read_bytes()
        self.assertEqual(self.run_catchup([ARTICLE], lambda p: None), 1)
        self.assertFalse(self.tips.exists())
        self.assertEqual(self.state.read_bytes(), before)
        self.publish.assert_not_called()

    def test_publish_failure_exits_1_after_saving(self):
        self.publish.return_value = False
        self.assertEqual(self.run_catchup([ARTICLE]), 1)
        self.assertEqual(len(self.store()["tips"]), 20)

    def test_no_llm_prints_the_plan_and_touches_nothing(self):
        self.state.write_text(json.dumps({"seen": {}}))
        before = self.state.read_bytes()
        self.assertEqual(self.run_catchup([ARTICLE, WATCH, REEL], no_llm=True), 0)
        self.assertEqual(self.payloads, [])
        self.assertEqual(self.fake.calls, [])
        self.assertEqual(self.fetched, [])
        self.assertFalse(self.tips.exists())
        self.assertEqual(self.state.read_bytes(), before)
        self.publish.assert_not_called()
        for kind, url in (("article", ARTICLE), ("youtube", WATCH), ("instagram", REEL)):
            self.assertIn(f"catchup: would fetch {kind} {url} → 1 dense call", self.logged)
        self.assertIn("--no-llm: 3 urls, nothing fetched or sent; tips.json and state unchanged", self.logged)
        self.assertFalse((self.tips.parent / ".run.lock").exists())  # a dry run never takes the lock

    def test_held_lock_keeps_catchup_out(self):
        held = gta6_tips.run_lock()
        self.addCleanup(held.close)
        self.assertEqual(self.run_catchup([ARTICLE]), 1)
        self.assertEqual(self.payloads, [])
        self.assertTrue(any("holds the lock" in l for l in self.logged), self.logged)

    def test_catchup_holds_the_lock_while_it_runs(self):
        seen = []

        def reply(payload):
            seen.append(gta6_tips.run_lock())
            return self.per_item(20)(payload)

        self.run_catchup([ARTICLE], reply)
        self.assertEqual(seen, [None])

    def test_catchup_and_backfill_are_exclusive(self):
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--catchup", ARTICLE, "--enrich-backfill"]), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            gta6_tips.main()

    def test_duplicate_urls_fetched_once(self):
        self.run_catchup([WATCH, WATCH, "https://youtu.be/aaaaaaaaaaa"])
        self.assertEqual([item_of(p)["id"] for p in self.payloads], ["yt_aaaaaaaaaaa"])


if __name__ == "__main__":
    unittest.main()
