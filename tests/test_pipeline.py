import json, re, subprocess, sys, tempfile, types, unittest
from pathlib import Path
from unittest import mock

import creators, gta6_tips, instagram, tips_store, video_triage, youtube_text
from tests.helpers import assert_contract
from tests.test_instagram import BOB_FBID, NOW, FakeRun, dm, dm_media, inbox, media_info, ok, reel, thread
from tests.test_youtube import FakeYt, page

REAL_COLLECT = instagram.collect
REAL_DM = instagram.dm_reels
REAL_YOUTUBE = gta6_tips.youtube

ITEMS = [
    {"id": "rd_aaa", "source": "r/GTA6", "title": "PSA: rob low security shops first", "text": "...",
     "score": 900, "comments": 40, "url": "https://www.reddit.com/comments/aaa"},
    {"id": "nw_gamespot tips", "source": "gamespot.com", "title": "GTA 6 tips", "text": "...",
     "url": "https://www.gamespot.com/articles/gta-6-tips/"},
]

REPLY = """Here are the tips:
```json
{"tips": [
  {"title": "Rob low-security shops first", "body": "Low security shops have no armed guards.",
   "category": "money", "spoiler": false, "hint": null, "unverified": false,
   "sources": [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/aaa"}], "same_as": null},
  {"title": "Gear Up ambush", "body": "Three gang members ambush you after the gun shop.",
   "category": "advice", "spoiler": true, "hint": "an early mission detail", "unverified": false,
   "sources": [{"name": "GameSpot", "url": "https://www.gamespot.com/articles/gta-6-tips/"}], "same_as": null},
  {"title": "Spoiler with no hint", "body": "Someone dies.", "category": "advice", "spoiler": true,
   "hint": "", "sources": [{"name": "x", "url": "https://x.com"}]}
]}
```
Hope that helps."""


class SalvageTest(unittest.TestCase):
    def test_plain_json(self):
        self.assertEqual(gta6_tips.salvage('{"tips": []}'), {"tips": []})

    def test_code_fences_and_prose(self):
        self.assertEqual(len(gta6_tips.salvage(REPLY)["tips"]), 3)
        self.assertEqual(gta6_tips.salvage('```\n{"tips": [{"a": 1}]}\n```'), {"tips": [{"a": 1}]})

    def test_braces_in_surrounding_prose(self):
        self.assertEqual(gta6_tips.salvage('Here is {the} json: {"tips": []} (done}'), {"tips": []})

    def test_fence_inside_a_tip_body_is_kept(self):
        reply = '```json\n{"tips": [{"body": "type ``` here"}]}\n```'
        self.assertEqual(gta6_tips.salvage(reply), {"tips": [{"body": "type ``` here"}]})

    def test_unsalvageable(self):
        for bad in ("", None, "Sorry, I can't help.", '{"tips": [', '{"items": []}', '{"tips": "x"}',
                    "# GTA 6 Tips\n- markdown digest"):
            self.assertIsNone(gta6_tips.salvage(bad), repr(bad))


class ClaudeCallTest(unittest.TestCase):
    def test_call_style_and_payload(self):
        store = {"updated": None, "tips": [{"id": "t-a4e41651", "title": "Rob low-security shops first",
                                             "category": "money"}]}
        done = subprocess.CompletedProcess([], 0, stdout='{"tips": []}', stderr="")
        with mock.patch.object(gta6_tips.subprocess, "run", return_value=done) as run:
            self.assertEqual(gta6_tips.claude_tips(ITEMS, store), [])
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[0], gta6_tips.CLAUDE)
        self.assertIn("-p", cmd)
        self.assertEqual(cmd[cmd.index("--model") + 1], "sonnet")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        payload = run.call_args.kwargs["input"]
        self.assertIn('"same_as"', payload)
        self.assertIn("GTA 6 ONLY", payload)
        self.assertIn("SPOILER-FREE", payload)
        self.assertIn("no em dashes", payload)
        self.assertIn('["t-a4e41651", "Rob low-security shops first", "money"]', payload)
        self.assertIn("rd_aaa", payload)
        self.assertEqual(set(run.call_args.kwargs["env"]) - {"CLAUDE_CODE_OAUTH_TOKEN"},
                         {"HOME", "USER", "LOGNAME", "PATH"})

    def test_nonzero_exit_or_garbage_is_failure(self):
        store = tips_store.empty()
        for proc in (subprocess.CompletedProcess([], 1, stdout='{"tips": []}', stderr="boom"),
                     subprocess.CompletedProcess([], 0, stdout="no json here", stderr="")):
            with mock.patch.object(gta6_tips.subprocess, "run", return_value=proc):
                self.assertIsNone(gta6_tips.claude_tips(ITEMS, store))
        with mock.patch.object(gta6_tips.subprocess, "run", side_effect=subprocess.TimeoutExpired("claude", 900)):
            self.assertIsNone(gta6_tips.claude_tips(ITEMS, store))


class MainBase(unittest.TestCase):
    """main() with every network/CLI boundary stubbed and HOME paths in a temp dir."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        root = Path(self.dir.name)
        self.tips, self.state = root / "data" / "tips.json", root / "state.json"
        self.publish = mock.Mock(return_value=True)
        self.notes, self.triage_prompts, self.keep = [], [], None  # keep: ids triage returns (None = call fails)
        self.enrich_prompts, self.enrich_answer = [], None  # enrich_answer: reply (or fn of the prompt) / None = fails
        fake_site = types.ModuleType("site_render")
        fake_site.publish = self.publish
        patches = [
            mock.patch.object(gta6_tips, "TIPS", self.tips),
            mock.patch.object(gta6_tips, "STATE", self.state),
            mock.patch.object(gta6_tips, "HOME", root),
            mock.patch.object(gta6_tips, "reddit", return_value=(ITEMS[:1], False)),
            mock.patch.object(gta6_tips, "news", return_value=ITEMS[1:]),
            mock.patch.object(gta6_tips, "youtube", return_value=[]),
            mock.patch.object(gta6_tips, "IG_ACCOUNTS", root / "data" / "ig_accounts.json"),
            mock.patch.object(gta6_tips, "CREATORS", root / "data" / "creators.json"),
            mock.patch.object(gta6_tips, "OPTOUT", root / "data" / "optout.json"),
            # the triage call is a separate stub (default: it fails → rule order), so run_claude is only the tips call
            mock.patch.object(gta6_tips, "triage_ask", side_effect=self.triage_reply),
            # the enrichment call (default: the CLI fails → nothing changes, tips are retried next run)
            mock.patch.object(gta6_tips.enrich, "ask", side_effect=self.enrich_reply),
            mock.patch.object(gta6_tips.instagram, "collect", return_value=([], set())),
            mock.patch.object(gta6_tips.instagram, "dm_reels", return_value=([], set())),  # DmMainTest runs the real one
            mock.patch.object(gta6_tips, "add_article_text"),
            mock.patch.object(gta6_tips, "notify", side_effect=lambda t, m: self.notes.append(m)),
            mock.patch.dict(sys.modules, {"site_render": fake_site}),
            mock.patch.object(sys, "argv", ["gta6_tips.py"]),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.dir.cleanup)

    def triage_reply(self, prompt):
        self.triage_prompts.append(prompt)
        return None if self.keep is None else json.dumps({"keep": self.keep})

    def enrich_reply(self, prompt):
        self.enrich_prompts.append(prompt)
        a = self.enrich_answer
        return a(prompt) if callable(a) else a

    def run_main(self, reply):
        with mock.patch.object(gta6_tips, "run_claude", return_value=reply) as rc:
            with mock.patch("builtins.print"):
                code = gta6_tips.main()
        return code, rc


class MainTest(MainBase):
    def test_empty_instagram_is_a_clean_path_not_a_swallowed_crash(self):
        with mock.patch.object(gta6_tips, "log") as log:
            self.run_main(REPLY)
        self.assertFalse(any("instagram" in " ".join(map(str, c.args)) and "failed" in " ".join(map(str, c.args))
                             for c in log.call_args_list))

    def test_success_merges_saves_marks_seen_publishes(self):
        code, _ = self.run_main(REPLY)
        self.assertFalse(code)
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual(sorted(t["title"] for t in store["tips"]), ["Gear Up ambush", "Rob low-security shops first"])
        spoiler = next(t for t in store["tips"] if t["spoiler"])
        self.assertEqual(spoiler["hint"], "an early mission detail")
        state = json.loads(self.state.read_text())
        self.assertEqual(set(state["seen"]), {"rd_aaa", "nw_gamespot tips"})
        self.assertIn("last_run", state)
        self.publish.assert_called_once_with(gta6_tips.log)
        self.assertEqual(self.notes, ["2 new tips, 0 updated"])
        root = Path(self.dir.name)
        self.assertFalse((root / "digests").exists())
        self.assertFalse((root / "latest.md").exists())

    def test_second_run_duplicate_adds_source_not_tip(self):
        self.run_main(REPLY)
        self.state.unlink()  # fresh items again
        tid = tips_store.make_id("Rob low-security shops first")
        dup = json.dumps({"tips": [{"title": "Hit easy shops first", "body": "Same tip.", "category": "money",
                                     "spoiler": False, "hint": None, "unverified": False, "same_as": tid,
                                     "sources": [{"name": "GameSpot", "url": ITEMS[1]["url"]}]}]})
        code, rc = self.run_main(dup)
        self.assertFalse(code)
        self.assertIn(tid, rc.call_args.args[0])  # existing tips were shown to Claude
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual(len(store["tips"]), 2)
        tip = next(t for t in store["tips"] if t["id"] == tid)
        self.assertEqual([s["url"] for s in tip["sources"]],
                         ["https://www.reddit.com/comments/aaa", "https://www.gamespot.com/articles/gta-6-tips/"])
        self.assertEqual(self.notes[-1], "0 new tips, 1 updated")

    def assert_failure_leaves_everything(self, reply):
        self.tips.parent.mkdir()
        self.tips.write_text('{"updated": "2026-11-01T00:00:00Z", "tips": []}\n')
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        before_tips, before_state = self.tips.read_bytes(), self.state.read_bytes()
        code, _ = self.run_main(reply)
        self.assertEqual(code, 1)
        self.assertEqual(self.tips.read_bytes(), before_tips)
        self.assertEqual(self.state.read_bytes(), before_state)
        self.publish.assert_not_called()
        self.assertEqual(len(self.notes), 1)
        self.assertIn("Claude failed", self.notes[0])

    def test_claude_failure_touches_nothing(self):
        self.assert_failure_leaves_everything(None)

    def test_unsalvageable_reply_touches_nothing(self):
        self.assert_failure_leaves_everything("# GTA 6 Tips — 2026-11-18\n- **old markdown** [x](https://x.com)")

    def test_failure_logs_it(self):
        with mock.patch.object(gta6_tips, "log") as log:
            self.run_main("not json")
        self.assertTrue(any("claude failed" in " ".join(map(str, c.args)) for c in log.call_args_list))

    def test_corrupt_tips_file_is_not_overwritten(self):
        self.tips.parent.mkdir()
        self.tips.write_text("{broken")
        code, rc = self.run_main(REPLY)
        self.assertEqual(code, 1)
        rc.assert_not_called()
        self.assertEqual(self.tips.read_text(), "{broken")
        self.assertFalse(self.state.exists())
        self.publish.assert_not_called()

    def test_no_llm_with_nothing_new_changes_nothing(self):
        self.state.write_text(json.dumps({"seen": {"rd_aaa": 9e12, "nw_gamespot tips": 9e12}, "last_run": 1}))
        before = self.state.read_bytes()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--no-llm"]):
            code, rc = self.run_main(REPLY)
        rc.assert_not_called()
        self.assertEqual(self.state.read_bytes(), before)
        self.assertFalse(self.tips.exists())

    def test_every_tip_invalid_is_a_failure(self):
        # Schema drift (e.g. plain-string sources) must not burn the batch: treat as Claude failure.
        self.assert_failure_leaves_everything(
            '{"tips": [{"title": "x", "body": "b", "category": "money", "sources": ["https://x.com"]}]}')

    def test_empty_tip_list_is_success(self):
        code, _ = self.run_main('{"tips": []}')
        self.assertFalse(code)
        self.assertEqual(json.loads(self.tips.read_text())["tips"], [])
        self.assertEqual(set(json.loads(self.state.read_text())["seen"]), {"rd_aaa", "nw_gamespot tips"})
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])

    def test_publish_failure_notifies_failure_not_success(self):
        self.publish.return_value = False
        code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.assertEqual(self.notes, ["site publish failed — see run.log"])
        self.assertIn("rd_aaa", json.loads(self.state.read_text())["seen"])  # tips still saved

    def test_publish_exception_counts_as_failure(self):
        self.publish.side_effect = RuntimeError("boom")
        code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.assertEqual(self.notes, ["site publish failed — see run.log"])

    def seen_everything(self):
        self.state.write_text(json.dumps({"seen": {"rd_aaa": 9e12, "nw_gamespot tips": 9e12}, "last_run": 1}))

    def test_nothing_new_publishes_once_silently(self):
        self.seen_everything()
        code, rc = self.run_main(REPLY)
        self.assertFalse(code)
        rc.assert_not_called()
        self.publish.assert_called_once_with(gta6_tips.log)
        self.assertEqual(self.notes, [])
        self.assertGreater(json.loads(self.state.read_text())["last_run"], 1)

    def test_nothing_new_publish_failure_notifies(self):
        self.seen_everything()
        self.publish.return_value = False
        code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.publish.assert_called_once_with(gta6_tips.log)
        self.assertEqual(self.notes, ["site publish failed — see run.log"])

    def test_no_llm_nothing_new_does_not_publish(self):
        self.seen_everything()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--no-llm"]):
            self.run_main(REPLY)
        self.publish.assert_not_called()

    def test_spoiler_prompt_keeps_title_spoiler_free(self):
        self.assertIn("title must not reveal", gta6_tips.RULES)

    def test_prompt_covers_steps_and_instagram(self):
        p = gta6_tips.PROMPT
        self.assertIn('"steps":null', p)  # in the output schema
        self.assertIn("Instagram reels", p)
        self.assertIn('"transcript" is a speech-to-text of the reel', p)
        self.assertIn('"text" is its caption', p)
        self.assertIn("Tips spoken in the reel count", p)
        self.assertIn('Ignore "comment X for the link"', p)
        self.assertIn("promo", p)
        self.assertIn('"Instagram: @user"', p)

    def test_prompt_demands_specifics_and_steps(self):
        """C3: specifics, steps whenever ≥2 concrete actions, 2-12 steps ≤25 words, 1-4 sentence body,
        one tip per distinct tip, never invent; the old "steps are rare" wording is gone."""
        p = " ".join(gta6_tips.PROMPT.split())  # line wrapping is not wording
        for want in ("menu path", "button or input", "exact location", "prerequisites", "amounts",
                     "body: 1-4 plain sentences",
                     "steps: REQUIRED whenever the tip is something the player does and the source gives at least 2 "
                     "concrete actions",
                     "in the order the source gives them", "2-12 imperative steps", "at most 25 words",
                     "one tip per distinct tip, each with its own steps",
                     "Never invent", "the source doesn't give",
                     'Bad: {"title":"Call Joey to fix your car"'):
            self.assertIn(want, p)
        for gone in ("ONLY when the source gives a real step-by-step procedure", "2-8 short", "at most 20 words",
                     "1-3 sentences", "1-3 plain sentences"):
            self.assertNotIn(gone, p)
        # spoiler rules unchanged
        self.assertIn('story/mission/character/ending/plot reveals get "spoiler": true', p)
        self.assertIn("title must not reveal", p)

    def test_prompt_examples_hold_no_real_looking_game_facts(self):
        """The model copies examples: a menu path or setting in them must be a <placeholder>, never a real name."""
        p = " ".join(gta6_tips.PROMPT.split())
        bare = re.sub(r"<[^<>]*>", "<>", p)  # placeholders don't count
        self.assertIsNone(re.search(r"\w+ ?> ?[A-Z]\w+", bare), "a menu path like 'Settings > Display'")
        for fact in ("Motion Blur", "Settings", "Display", "pause menu"):
            self.assertNotIn(fact, p)
        self.assertIn('"Open <menu>, go to <submenu> and set <option> to <value>"', p)

    def test_prompt_asks_for_chapter_and_missable_never_guessed(self):
        """Story progress: chapter only when the source explicitly names one, never guessed; missable only for a
        point of no return. Both are in the output schema."""
        p = " ".join(gta6_tips.PROMPT.split())
        self.assertIn('"chapter":null,"missable":false', p)  # in the output schema
        for want in ("chapter: an integer 1-30", "the earliest story chapter the tip applies from",
                     "ONLY when the source explicitly names a chapter", "never guess", 'Otherwise "chapter": null',
                     "missable: true only when", "lost, disappears or can't be gone back for",
                     'Otherwise "missable": false'):
            self.assertIn(want, p)
        # the dense prompt is the same prompt plus one line
        self.assertIn("ONLY when the source explicitly names a chapter",
                      " ".join(gta6_tips.dense_prompt({"id": "nw_x", "title": "10 GTA 6 tips"}).split()))

    def test_reply_tags_reach_the_store(self):
        reply = json.dumps({"tips": [
            {"title": "Grab the bonus car before Chapter 3 ends", "body": "It is gone once Chapter 3 is over.",
             "category": "driving", "spoiler": False, "hint": None, "unverified": False, "chapter": 2,
             "missable": True, "sources": [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/aaa"}],
             "same_as": None},
            {"title": "A tip with a bad chapter", "body": "Body.", "category": "money", "spoiler": False,
             "hint": None, "chapter": "Chapter 2", "missable": "yes",
             "sources": [{"name": "r/GTA6", "url": "https://www.reddit.com/comments/aaa"}]}]})
        with mock.patch.object(gta6_tips, "run_claude", return_value=reply):
            tips = gta6_tips.claude_json("HEAD", "[]", tips_store.empty())
        store, added, _ = tips_store.merge(tips_store.empty(), tips, "2026-11-19T00:00:00Z")
        by = {t["title"]: t for t in store["tips"]}
        self.assertEqual((added, by["Grab the bonus car before Chapter 3 ends"]["chapter"]), (2, 2))
        self.assertIs(by["Grab the bonus car before Chapter 3 ends"]["missable"], True)
        self.assertEqual((by["A tip with a bad chapter"]["chapter"], by["A tip with a bad chapter"]["missable"]),
                         (None, False))


FOUND = {"body": None, "steps": ["Open the map", "Pick a shop with no guard icon", "Rob it at night"],
         "spoiler": False, "source_name": "IGN", "source_url": "https://www.ign.com/wikis/gta-6/shops"}


def old_tip(n, **kw):
    """A stored tip from an earlier run, eligible for enrichment unless kw says otherwise."""
    title = f"Older tip number {n}"
    t = {"id": tips_store.make_id(title), "title": title, "body": "Short body.", "category": "money",
         "spoiler": False, "hint": None, "unverified": False, "steps": None, "steps_source": None,
         "enrich_tried": None, "sources": [{"name": "r/GTA6", "url": f"https://www.reddit.com/comments/old{n}"}],
         "first_seen": f"2026-10-{n + 1:02d}T00:00:00Z", "last_seen": f"2026-10-{n + 1:02d}T00:00:00Z"}
    t.update(kw)
    return t


def enrich_title(prompt):
    return json.loads(prompt.split("TIP:\n", 1)[1].split("\n", 1)[0])["title"]


class EnrichMainTest(MainBase):
    """C5/C7/C8/C10: enrichment after the save, before publish; --enrich-backfill."""

    def write_store(self, tips):
        tips_store.save(self.tips, {"updated": None, "tips": tips}, "2026-10-31T00:00:00Z")

    def test_runs_after_save_before_publish(self):
        self.enrich_answer = json.dumps(FOUND)
        at_publish = []
        self.publish.side_effect = lambda log: at_publish.append(json.loads(self.tips.read_text())) or True
        code, _ = self.run_main(REPLY)
        self.assertFalse(code)
        self.assertEqual([enrich_title(p) for p in self.enrich_prompts], ["Rob low-security shops first"])  # spoiler not sent
        tip = {t["title"]: t for t in at_publish[0]["tips"]}["Rob low-security shops first"]
        self.assertEqual(tip["steps"], FOUND["steps"])
        self.assertEqual(tip["steps_source"], {"name": "IGN", "url": FOUND["source_url"]})
        self.assertRegex(tip["enrich_tried"], r"^\d{4}-\d{2}-\d{2}T")
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/aaa", FOUND["source_url"]])
        self.assertIsNone({t["title"]: t for t in at_publish[0]["tips"]}["Gear Up ambush"]["enrich_tried"])
        assert_contract(self, at_publish[0])
        self.publish.assert_called_once()

    def test_regular_run_enriches_at_most_15_new_first_then_oldest(self):
        self.write_store([old_tip(n) for n in range(20)])
        self.enrich_answer = '{"steps": null}'
        with mock.patch.object(gta6_tips, "log") as log:
            self.run_main(REPLY)
        self.assertEqual(len(self.enrich_prompts), 15)
        tried = {t["title"] for t in json.loads(self.tips.read_text())["tips"] if t["enrich_tried"]}
        self.assertEqual(tried, {"Rob low-security shops first"} | {f"Older tip number {n}" for n in range(14)})
        self.assertIn("enrich: 15 tried → 0 got steps, 0 got a longer body",
                      [" ".join(map(str, c.args)) for c in log.call_args_list])

    def test_enrichment_crash_keeps_saved_tips_and_publishes(self):
        with mock.patch.object(gta6_tips.enrich, "run", side_effect=RuntimeError("boom")), \
                mock.patch.object(gta6_tips, "log") as log:
            code, _ = self.run_main(REPLY)
        self.assertFalse(code)
        self.publish.assert_called_once()
        self.assertEqual(len(json.loads(self.tips.read_text())["tips"]), 2)
        self.assertTrue(any("enrich failed" in " ".join(map(str, c.args)) for c in log.call_args_list))
        self.assertTrue(json.loads(self.state.read_text())["seen"])

    def test_cli_failure_leaves_tips_untried(self):
        self.run_main(REPLY)  # default stub: the enrichment CLI fails
        self.assertEqual(len(self.enrich_prompts), 1)
        self.assertTrue(all(t["enrich_tried"] is None for t in json.loads(self.tips.read_text())["tips"]))
        self.publish.assert_called_once()

    def test_no_llm_and_failed_tips_calls_skip_enrichment(self):
        self.write_store([old_tip(0)])
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--no-llm"]):
            self.run_main(REPLY)
        self.run_main(None)  # every tips call fails: nothing saved, no enrichment
        self.assertEqual(self.enrich_prompts, [])

    def test_backfill_enriches_all_eligible_publishes_once_without_scraping(self):
        four = ["a one", "b two", "c three", "d four"]
        self.write_store([old_tip(n) for n in range(7)] + [
            old_tip(7, spoiler=True, hint="a late mission"), old_tip(8, enrich_tried="2026-11-01T00:00:00Z"),
            old_tip(9, steps=four, body="x" * 220)])
        self.enrich_answer = lambda p: json.dumps(FOUND) if enrich_title(p).endswith("number 0") else '{"steps": null}'
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), \
                mock.patch.object(gta6_tips, "log") as log:
            code, rc = self.run_main(REPLY)
        self.assertFalse(code)
        rc.assert_not_called()
        for scraper in (gta6_tips.reddit, gta6_tips.news, gta6_tips.youtube, gta6_tips.instagram.collect):
            scraper.assert_not_called()
        self.assertEqual(self.triage_prompts, [])
        self.assertFalse(self.state.exists())
        self.assertEqual(sorted(map(enrich_title, self.enrich_prompts)), [f"Older tip number {n}" for n in range(7)])
        self.publish.assert_called_once()
        lines = [" ".join(map(str, c.args)) for c in log.call_args_list]
        for want in ("enrich backfill: 3/7 (1 improved)", "enrich backfill: 6/7 (1 improved)",
                     "enrich backfill: 7/7 (1 improved)"):
            self.assertIn(want, lines)
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        by = {t["title"]: t for t in store["tips"]}
        self.assertEqual(by["Older tip number 0"]["steps"], FOUND["steps"])
        self.assertIsNone(by["Older tip number 7"]["enrich_tried"])
        # resumable: a second backfill has nothing left to send, and still publishes once
        self.enrich_prompts.clear()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), mock.patch.object(gta6_tips, "log"):
            self.run_main(REPLY)
        self.assertEqual(self.enrich_prompts, [])
        self.assertEqual(self.publish.call_count, 2)

    def test_a_held_lock_keeps_a_second_run_out(self):
        """The job and --enrich-backfill never write tips.json at the same time."""
        self.write_store([old_tip(0)])
        before = self.tips.read_text()
        held = gta6_tips.run_lock()
        self.assertIsNotNone(held)
        try:
            self.assertIsNone(gta6_tips.run_lock())
            with mock.patch.object(gta6_tips, "log"):
                code, rc = self.run_main(REPLY)  # the 12h job: skips quietly, retried next run
                self.assertEqual(code, 0)
                with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]):
                    self.assertEqual(self.run_main(REPLY)[0], 1)
        finally:
            held.close()
        gta6_tips.reddit.assert_not_called()
        rc.assert_not_called()
        self.assertEqual((self.enrich_prompts, self.tips.read_text()), ([], before))
        self.assertFalse(self.state.exists())
        self.publish.assert_not_called()
        # released: the next run gets in, and frees the lock again when it is done
        self.run_main(REPLY)
        self.publish.assert_called_once()
        lock = gta6_tips.run_lock()
        self.assertIsNotNone(lock)
        lock.close()

    def test_lock_released_when_a_run_crashes(self):
        with mock.patch.object(gta6_tips, "reddit", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.run_main(REPLY)
        lock = gta6_tips.run_lock()
        self.assertIsNotNone(lock)
        lock.close()

    def test_no_llm_runs_even_while_locked(self):
        held = gta6_tips.run_lock()
        try:
            with mock.patch.object(sys, "argv", ["gta6_tips.py", "--no-llm"]):
                self.run_main(REPLY)
        finally:
            held.close()
        gta6_tips.reddit.assert_called_once()

    def test_backfill_no_llm_sends_and_publishes_nothing(self):
        self.write_store([old_tip(0)])
        before = self.tips.read_text()
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill", "--no-llm"]):
            self.run_main(REPLY)
        self.assertEqual((self.enrich_prompts, self.tips.read_text()), ([], before))
        self.publish.assert_not_called()

    def test_backfill_unreadable_store_fails_without_publish(self):
        self.tips.parent.mkdir(parents=True, exist_ok=True)
        self.tips.write_text("{broken")
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]):
            code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.assertEqual(self.tips.read_text(), "{broken")
        self.publish.assert_not_called()

    def test_backfill_crash_mid_way_keeps_batches_and_fails(self):
        self.write_store([old_tip(n) for n in range(5)])
        self.enrich_answer = '{"steps": null}'
        real_save, calls = tips_store.save, []

        def save(path, store, now):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return real_save(path, store, now)

        with mock.patch.object(tips_store, "save", side_effect=save), \
                mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), mock.patch.object(gta6_tips, "log"):
            code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.assertEqual(sum(bool(t["enrich_tried"]) for t in json.loads(self.tips.read_text())["tips"]), 3)
        self.publish.assert_called_once()  # what was saved still goes out

    def test_backfill_stopped_by_an_outage_exits_nonzero_and_says_so(self):
        """C15: every call failing stops the backfill early; the exit code is 1, the log says to rerun, the tips
        stay untried, and nothing already saved is lost (one publish still goes out)."""
        self.write_store([old_tip(n) for n in range(7)])
        self.enrich_answer = None  # every claude call fails
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), \
                mock.patch.object(gta6_tips, "log") as log:
            code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        lines = [" ".join(map(str, c.args)) for c in log.call_args_list]
        self.assertIn("enrich backfill: stopped early (outage) — rerun to resume", lines)
        self.assertEqual(len(self.enrich_prompts), 3)  # one batch, then it stopped
        self.assertTrue(all(t["enrich_tried"] is None for t in json.loads(self.tips.read_text())["tips"]))
        side = self.tips.parent / "enrich_attempts.json"
        self.assertEqual(json.loads(side.read_text()) if side.exists() else {}, {})  # C12: no record
        self.publish.assert_called_once()

    def test_backfill_stopped_by_a_usage_limit_after_answers_also_exits_nonzero(self):
        self.write_store([old_tip(n) for n in range(9)])
        self.enrich_answer = lambda p: '{"steps": null}' if int(enrich_title(p)[-1]) < 3 else None
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), \
                mock.patch.object(gta6_tips, "log") as log:
            code, _ = self.run_main(REPLY)
        self.assertEqual(code, 1)
        self.assertIn("enrich backfill: stopped early (outage) — rerun to resume",
                      [" ".join(map(str, c.args)) for c in log.call_args_list])
        self.assertEqual(len(self.enrich_prompts), 6)  # the third batch is never sent

    def test_backfill_that_finishes_exits_zero_without_the_outage_line(self):
        self.write_store([old_tip(n) for n in range(2)])
        self.enrich_answer = '{"steps": null}'
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--enrich-backfill"]), \
                mock.patch.object(gta6_tips, "log") as log:
            code, _ = self.run_main(REPLY)
        self.assertFalse(code)
        self.assertFalse(any("stopped early" in " ".join(map(str, c.args)) for c in log.call_args_list))


IG_TIP = {"title": "Pier shop pays double at night", "body": "Rob the pier shop after midnight.",
          "category": "money", "spoiler": False, "hint": None, "unverified": False,
          "steps": ["Drive to the pier", "Wait until midnight", "Rob the shop"],
          "sources": [{"name": "Instagram: @gamer", "url": "https://www.instagram.com/reel/r1/"}], "same_as": None}


class InstagramMainTest(MainBase):
    """main() with the real instagram module; every CLI it drives is stubbed by FakeRun."""

    def setUp(self):
        super().setUp()
        self.root = Path(self.dir.name)
        self.accounts_file = self.root / "data" / "creators.json"
        for p in (mock.patch.object(gta6_tips.instagram, "collect", REAL_COLLECT),
                  mock.patch.object(gta6_tips.time, "time", return_value=NOW),
                  mock.patch.object(instagram.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def run_ig(self, api, reply, argv=("gta6_tips.py",), **fake_kw):
        self.fake = FakeRun({"mediaInfo": media_info, **api}, **fake_kw)
        with mock.patch.object(instagram.subprocess, "run", self.fake), mock.patch.object(sys, "argv", list(argv)):
            return self.run_main(reply)

    @staticmethod
    def search(*reels):
        return {"keywordSearch": lambda a: ok(list(reels)) if a["q"] == "gta 6 tips" else ok([])}

    @staticmethod
    def sent_data(rc):
        """Every item of every tips call, in call order."""
        return [i for c in rc.call_args_list for i in json.loads(c.args[0].split("DATA:\n", 1)[1])]

    def seen(self):
        return set(json.loads(self.state.read_text())["seen"])

    def test_reel_transcribed_sent_to_claude_seen_and_watchlist(self):
        code, rc = self.run_ig(self.search(reel("r1"), reel("r2", likes=3000)), json.dumps({"tips": [IG_TIP]}))
        self.assertFalse(code)
        data = self.sent_data(rc)
        ig = [i for i in data if i["id"].startswith("ig_")]
        self.assertEqual([i["id"] for i in ig], ["ig_r1", "ig_r2"])
        self.assertEqual(ig[0]["transcript"], "Go to the pier. r1")
        self.assertEqual((ig[0]["text"], ig[0]["score"], ig[0]["source"], ig[0]["url"]),
                         ("GTA 6 tip: rob the pier shop at night", 5000, "Instagram: @gamer",
                          "https://www.instagram.com/reel/r1/"))
        self.assertIn("plays", ig[0])
        for k in gta6_tips.INTERNAL:  # bookkeeping fields stay out of the prompt
            self.assertNotIn(k, ig[0])
        self.assertIn("rd_aaa", [i["id"] for i in data])  # other sources still there
        calls = [[i["id"] for i in json.loads(c.args[0].split("DATA:\n", 1)[1])] for c in rc.call_args_list]
        self.assertEqual(calls, [["rd_aaa", "nw_gamespot tips"], ["ig_r1", "ig_r2"]])  # reels in their own call
        self.assertEqual(self.seen(), {"rd_aaa", "nw_gamespot tips", "ig_r1", "ig_r2"})
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual(store["tips"][0]["steps"], IG_TIP["steps"])
        saved = json.loads(self.accounts_file.read_text())
        gamer = saved["creators"]["instagram:gamer"]
        self.assertEqual((gamer["status"], gamer["checked"], gamer["tips_accepted"]), ("candidate", 2, 1))
        self.assertEqual(saved["queries"], {"instagram:gta 6 tips": {"sent": 2, "accepted": 1}})
        self.assertEqual(len(self.fake.tmpdirs), 2)
        for d in self.fake.tmpdirs:
            self.assertFalse(Path(d).exists())

    def test_cap_30_rest_not_seen(self):
        reels = [reel(f"c{n:02d}", likes=100000 - n) for n in range(35)]
        self.run_ig(self.search(*reels), '{"tips": []}')
        self.assertEqual(self.fake.ops().count("mediaInfo"), 30)
        self.assertEqual({k for k in self.seen() if k.startswith("ig_")}, {f"ig_c{n:02d}" for n in range(30)})

    def test_failed_reel_not_seen_others_are(self):
        self.run_ig(self.search(reel("good"), reel("bad")), '{"tips": []}', whisper_fail={"bad"})
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])  # partial failure: logged, no notice
        self.assertEqual(json.loads(self.state.read_text())["fail_counts"], {"ig_bad": {"n": 1, "first": NOW}})
        seen = self.seen()
        self.assertIn("ig_good", seen)
        self.assertNotIn("ig_bad", seen)
        self.assertIn("rd_aaa", seen)
        self.assertEqual(len(self.fake.tmpdirs), 2)
        for d in self.fake.tmpdirs:
            self.assertFalse(Path(d).exists())

    def test_auth_skips_instagram_others_continue_notify_once(self):
        code, rc = self.run_ig({"keywordSearch": {"ok": False, "class": "auth", "reason": "login required"}},
                               '{"tips": []}')
        self.assertFalse(code)
        self.assertEqual(sorted(i["id"] for i in self.sent_data(rc)), ["nw_gamespot tips", "rd_aaa"])
        self.assertEqual(self.fake.ops(), ["keywordSearch"] * 2)  # re-import + one retry, then stopped
        self.assertEqual(len(self.fake.logins), 1)
        self.assertEqual(self.notes, ["Instagram needs you — open the scraper.s Chrome profile, check instagram.com",
                                      "0 new tips, 0 updated"])

    def test_auth_fixed_by_reimport_no_notice(self):
        state = {"auth": True}

        def search(a):
            if state["auth"]:
                return {"ok": False, "class": "auth"}
            return ok([reel("r1")]) if a["q"] == "gta 6 tips" else ok([])
        code, rc = self.run_ig({"keywordSearch": search}, '{"tips": []}',
                               on_login=lambda fake: state.update(auth=False))
        self.assertFalse(code)
        self.assertIn("ig_r1", [i["id"] for i in self.sent_data(rc)])
        self.assertEqual(len(self.fake.logins), 1)
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])

    def test_auth_during_transcribe_keeps_done_reels_notifies_once(self):
        def mi(a):
            return {"ok": False, "class": "blocked"} if a["code"] == "r2" else media_info(a)
        self.run_ig({**self.search(reel("r1"), reel("r2", likes=3000), reel("r3", likes=2000)), "mediaInfo": mi},
                    '{"tips": []}')
        self.assertEqual({k for k in self.seen() if k.startswith("ig_")}, {"ig_r1"})
        self.assertEqual(self.fake.ops().count("mediaInfo"), 3)  # r1, r2, r2 again after the re-import
        self.assertEqual(self.notes.count(instagram.LOGIN_NOTICE), 1)

    def test_rate_stops_without_login_notice(self):
        self.run_ig({"keywordSearch": {"ok": False, "class": "rate"}}, '{"tips": []}')
        self.assertEqual(self.fake.ops(), ["keywordSearch"])
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])

    def test_all_reels_fail_notifies_once_others_continue(self):
        code, rc = self.run_ig(self.search(reel("a"), reel("b")), '{"tips": []}', curl_fail={"a", "b"})
        self.assertFalse(code)
        self.assertEqual(sorted(i["id"] for i in self.sent_data(rc)), ["nw_gamespot tips", "rd_aaa"])
        self.assertEqual(self.notes, ["Video transcripts: all 2 failed — see run.log", "0 new tips, 0 updated"])

    def test_transcribe_crash_isolated_and_notified(self):
        with mock.patch.object(gta6_tips.instagram, "transcribe", side_effect=RuntimeError("boom")):
            code, rc = self.run_ig(self.search(reel("a")), '{"tips": []}')
        self.assertFalse(code)
        self.assertEqual(sorted(i["id"] for i in self.sent_data(rc)), ["nw_gamespot tips", "rd_aaa"])
        self.assertNotIn("ig_a", self.seen())
        self.assertEqual(self.notes[0], "Video transcripts: all 1 failed — see run.log")

    def test_collect_crash_isolated(self):
        with mock.patch.object(gta6_tips.instagram, "collect", side_effect=RuntimeError("boom")):
            code, rc = self.run_ig({}, '{"tips": []}')
        self.assertFalse(code)
        self.assertEqual(sorted(i["id"] for i in self.sent_data(rc)), ["nw_gamespot tips", "rd_aaa"])

    def test_no_llm_logs_candidates_no_download_no_watchlist(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        before = self.state.read_bytes()
        with mock.patch.object(gta6_tips, "log") as log:
            _, rc = self.run_ig(self.search(reel("r1")), REPLY, argv=("gta6_tips.py", "--no-llm"))
        rc.assert_not_called()
        self.assertEqual([c[0] for c in self.fake.calls], [instagram.API] * 5)  # searches only: no download
        self.assertEqual(self.fake.ops(), ["keywordSearch"] * 5)
        self.assertTrue(any("Instagram: @gamer" in " ".join(map(str, c.args)) for c in log.call_args_list))
        self.assertFalse(self.accounts_file.exists())
        self.assertEqual(self.state.read_bytes(), before)

    def test_no_llm_never_reimports_the_session(self):
        self.run_ig({"keywordSearch": {"ok": False, "class": "auth"}}, REPLY, argv=("gta6_tips.py", "--no-llm"))
        self.assertEqual(self.fake.logins, [])
        self.assertEqual(self.fake.ops(), ["keywordSearch"])

    def save_watch(self, **accounts):
        """creators.json with Instagram entries {username: {id, status, checked, tips_accepted, ...}}."""
        creators.save(self.accounts_file, {"queries": {}, "creators": {
            "instagram:" + u: {"platform": "instagram", "handle": u, **a} for u, a in accounts.items()}})

    def watch(self, user):
        return creators.load(self.accounts_file)["creators"]["instagram:" + user]

    def test_watched_account_polled_and_promotion_logged(self):
        base = {"added": "2027-01-01T00:00:00Z", "status_changed": "2027-01-01T00:00:00Z",
                "last_tip": "2027-01-10T00:00:00Z"}
        self.save_watch(pro={**base, "id": "77", "status": "watching", "checked": 2, "tips_accepted": 2, "since_tip": 2},
                        gamer={**base, "id": "id_gamer", "status": "candidate", "checked": 1, "tips_accepted": 1,
                               "tip_videos": 1, "since_tip": 0})
        api = {**self.search(reel("r1")), "userReels": lambda a: ok([{
            "code": "p1", "play_count": 50, "like_count": 3, "comment_count": 0, "taken_at": NOW - 3600,
            "caption": "quick one"}]) if a == {"user_id": "77"} else ok([])}
        with mock.patch.object(gta6_tips, "log") as log:
            _, rc = self.run_ig(api, json.dumps({"tips": [IG_TIP]}))
        self.assertEqual(self.fake.ops()[0], "userReels")
        self.assertIn("ig_p1", [i["id"] for i in self.sent_data(rc)])  # watched: no likes floor, no keyword
        self.assertEqual(self.watch("gamer")["status"], "watching")
        self.assertEqual(self.watch("pro")["checked"], 3)
        logged = [" ".join(map(str, c.args)) for c in log.call_args_list]
        self.assertIn("watchlist: instagram @gamer candidate→watching", logged)
        self.assertIn("query yield (sent → tips): instagram:gta 6 tips 1 → 1; instagram:watch 1 → 0", logged)

    def stale_watcher(self):
        old = "2026-11-01T00:00:00Z"  # > 30 days before NOW
        self.save_watch(pro={"id": "77", "status": "watching", "added": old, "status_changed": old, "checked": 4,
                             "tips_accepted": 2, "last_tip": old, "since_tip": 1})

    def test_stale_watcher_dropped_on_a_run_without_new_reels(self):
        self.stale_watcher()
        self.run_ig({"userReels": ok([]), "keywordSearch": ok([])}, '{"tips": []}')
        self.assertEqual(self.watch("pro")["status"], "dropped")

    def test_user_reels_drift_does_not_drop_watchers(self):
        self.stale_watcher()
        self.run_ig({"userReels": {"ok": False, "class": "drift"}, "keywordSearch": ok([])}, '{"tips": []}')
        self.assertEqual(self.watch("pro")["status"], "watching")

    def test_legacy_ig_accounts_migrated_and_used(self):
        legacy = self.root / "data" / "ig_accounts.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"accounts": {"pro": {
            "user_id": "77", "status": "watching", "added": "2027-01-10T00:00:00Z",
            "status_changed": "2027-01-10T00:00:00Z", "reels_checked": 1, "tips_accepted": 2,
            "last_tip": "2027-01-10T00:00:00Z", "reels_since_tip": 1}}}))
        self.run_ig({"userReels": ok([]), "keywordSearch": ok([])}, '{"tips": []}')
        self.assertEqual(self.fake.ops()[0], "userReels")  # the migrated watcher is polled
        self.assertFalse(legacy.exists())
        self.assertTrue((self.root / "data" / "ig_accounts.json.bak").exists())
        self.assertEqual((self.watch("pro")["id"], self.watch("pro")["status"]), ("77", "watching"))

    def test_no_llm_does_not_migrate(self):
        legacy = self.root / "data" / "ig_accounts.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"accounts": {"pro": {"user_id": "77", "status": "watching"}}}))
        self.run_ig({"userReels": ok([]), "keywordSearch": ok([])}, REPLY, argv=("gta6_tips.py", "--no-llm"))
        self.assertEqual(self.fake.ops()[0], "userReels")  # still read for the dry run
        self.assertTrue(legacy.exists())
        self.assertFalse(self.accounts_file.exists())

    def test_login_outage_does_not_drop_watchers(self):
        self.stale_watcher()
        before = self.accounts_file.read_bytes()
        self.run_ig({"userReels": {"ok": False, "class": "auth"}}, '{"tips": []}')
        self.assertEqual(self.accounts_file.read_bytes(), before)

    def test_claude_failure_leaves_reels_unseen_and_watchlist_alone(self):
        code, _ = self.run_ig(self.search(reel("r1")), None)
        self.assertEqual(code, 1)
        self.assertFalse(self.state.exists())
        self.assertFalse(self.accounts_file.exists())

    def test_all_reels_failed_no_strikes_youtube_still_counted(self):
        yt = FakeYt({"bbbbbbbbbbb": {"fail": True}}, default={"auto": ["en"]})
        with mock.patch.object(gta6_tips, "youtube", return_value=[ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")]), \
                mock.patch.object(gta6_tips, "log") as log:
            self.run_ig(self.search(reel("a"), reel("b")), '{"tips": []}', curl_fail={"a", "b"}, fallback=yt)
        self.assertEqual(json.loads(self.state.read_text())["fail_counts"], {"yt_bbbbbbbbbbb": {"n": 1, "first": NOW}})
        lines = [" ".join(map(str, c.args)) for c in log.call_args_list]
        self.assertIn("instagram: all 2 video attempts failed (outage?); no strikes added", lines)
        self.assertFalse(any("youtube: all" in l for l in lines))

    def test_transcribe_crash_adds_no_strikes(self):
        with mock.patch.object(gta6_tips.instagram, "transcribe", side_effect=RuntimeError("boom")):
            self.run_ig(self.search(reel("a")), '{"tips": []}')
        self.assertEqual(json.loads(self.state.read_text())["fail_counts"], {})


DM_TIP = {**IG_TIP, "title": "Hide the car in the car wash",
          "sources": [{"name": "Instagram: @creator1", "url": "https://www.instagram.com/reel/d1/"}]}


class DmMainTest(MainBase):
    """main() with the real instagram.collect + dm_reels; FakeRun answers directInbox/directThread/mediaInfo."""

    def setUp(self):
        super().setUp()
        self.root = Path(self.dir.name)
        for p in (mock.patch.object(gta6_tips.instagram, "collect", REAL_COLLECT),
                  mock.patch.object(gta6_tips.instagram, "dm_reels", REAL_DM),
                  mock.patch.object(gta6_tips.time, "time", return_value=NOW),
                  mock.patch.object(instagram.time, "sleep")):
            p.start()
            self.addCleanup(p.stop)

    def run_dm(self, msgs, reply='{"tips": []}', api=None, argv=("gta6_tips.py",), **fake_kw):
        self.fake = FakeRun({"keywordSearch": ok([]), "directInbox": inbox(), "directThread": thread(*msgs),
                             "mediaInfo": dm_media(), **(api or {})}, **fake_kw)
        with mock.patch.object(instagram.subprocess, "run", self.fake), mock.patch.object(sys, "argv", list(argv)), \
                mock.patch.object(gta6_tips, "log") as log, mock.patch.object(instagram, "log") as ig_log:
            code, rc = self.run_main(reply)
        self.logged = [" ".join(map(str, c.args)) for c in log.call_args_list + ig_log.call_args_list]
        return code, rc

    def sent(self, rc):
        return [i for c in rc.call_args_list for i in json.loads(c.args[0].split("DATA:\n", 1)[1])]

    def seen(self):
        return set(json.loads(self.state.read_text())["seen"])

    def media_codes(self):
        return [c[4][len("code="):] for c in self.fake.calls if c[0] == instagram.API and c[3] == "mediaInfo"]

    def test_dm_reels_bypass_filters_transcribed_sent_seen_credited(self):
        # old (200 days), 3 likes, no GTA 6 words, triage keeps nothing and the Instagram cap is 0: still sent
        real_triage = video_triage.triage
        search = {"keywordSearch": lambda a: ok([reel("s1")]) if a["q"] == "gta 6 tips" else ok([])}
        with mock.patch.object(gta6_tips.video_triage, "triage",
                               side_effect=lambda *a, **k: real_triage(*a, **{**k, "caps": {"instagram": 0}})):
            self.keep = []
            code, rc = self.run_dm([dm(2, "d2"), dm(1, "d1")], json.dumps({"tips": [DM_TIP]}), api=search)
        self.assertFalse(code)
        ig = [i for i in self.sent(rc) if i["id"].startswith("ig_")]
        self.assertEqual([i["id"] for i in ig], ["ig_d1", "ig_d2"])  # oldest share first; s1 lost triage/cap
        self.assertEqual((ig[0]["source"], ig[0]["text"], ig[0]["transcript"], ig[0]["score"]),
                         ("Instagram: @creator1", "lol watch this", "Go to the pier. d1", 3))
        self.assertTrue(all("ig_d" not in p for p in self.triage_prompts))  # never triaged
        self.assertTrue(self.triage_prompts)  # ...while the search reel was
        self.assertEqual(self.media_codes(), ["d1", "d2", "d1", "d2"])  # dm_reels' lookup, then transcribe's
        self.assertEqual(len(self.fake.videos), 2)
        self.assertTrue({"ig_d1", "ig_d2", "rd_aaa"} <= self.seen())
        watch = creators.load(self.root / "data" / "creators.json")
        self.assertEqual((watch["creators"]["instagram:creator1"]["checked"],
                          watch["creators"]["instagram:creator1"]["tips_accepted"]), (2, 1))
        self.assertEqual(watch["queries"]["instagram:dm:curator_account"], {"sent": 2, "accepted": 1})
        self.assertIn("instagram dm @curator_account: 2 new reels (of 2 shared)", self.logged)

    def test_seen_and_bob_shares_not_fetched(self):
        self.state.write_text(json.dumps({"seen": {"ig_old": NOW - 3600}, "last_run": NOW - 3600}))
        self.run_dm([dm(1, "old"), dm(2, "bob1", sender=BOB_FBID), dm(3, "new1")])
        self.assertEqual(self.media_codes(), ["new1", "new1"])
        self.assertIn("ig_new1", self.seen())
        self.assertNotIn("ig_bob1", self.seen())

    def test_dm_reel_also_found_by_search_goes_as_dm(self):
        search = {"keywordSearch": lambda a: ok([reel("d1")]) if a["q"] == "gta 6 tips" else ok([])}
        _, rc = self.run_dm([dm(1, "d1")], api=search)
        ig = [i for i in self.sent(rc) if i["id"] == "ig_d1"]
        # one item: what collect knows wins (caption, creator), it goes as a DM reel (query, no triage)
        self.assertEqual([(i["text"], i["source"]) for i in ig],
                         [("GTA 6 tip: rob the pier shop at night", "Instagram: @gamer")])
        self.assertEqual(list(creators.load(self.root / "data" / "creators.json")["queries"]),
                         ["instagram:dm:curator_account"])
        self.assertEqual(self.triage_prompts, [])  # it was the only video: nothing to triage

    def test_failed_dm_lookup_keeps_the_collected_creator(self):
        asked = []

        def mi(a):  # dm_reels' lookup fails, transcribe's works
            asked.append(a["code"])
            return {"ok": False, "class": "drift"} if len(asked) == 1 else dm_media()(a)
        _, rc = self.run_dm([dm(1, "d1", creator=None)], json.dumps({"tips": [DM_TIP]}), api={
            "keywordSearch": lambda a: ok([reel("d1", user="realone")]) if a["q"] == "gta 6 tips" else ok([]),
            "mediaInfo": mi})
        ig = [i for i in self.sent(rc) if i["id"] == "ig_d1"]
        self.assertEqual([i["source"] for i in ig], ["Instagram: @realone"])
        self.assertEqual(list(creators.load(self.root / "data" / "creators.json")["creators"]), ["instagram:realone"])

    def test_pre_seen_share_recorded_even_when_the_tips_call_fails(self):
        self.run_dm([], api={"keywordSearch": lambda a: ok([reel("d1")]) if a["q"] == "gta 6 tips" else ok([])})
        state = json.loads(self.state.read_text())
        state["seen"] = {"ig_d1": state["seen"]["ig_d1"]}  # Reddit/news new again: run 2 makes a tips call
        self.state.write_text(json.dumps(state))
        code, rc = self.run_dm([dm(1, "d1")], None)  # ...which fails: no video bookkeeping changed either
        self.assertEqual((code, rc.call_count), (1, 1))
        self.assertEqual(json.loads(self.state.read_text())["dm_seen"], ["ig_d1"])

    def test_taken_dm_reels_not_taken_again_after_the_seen_window(self):
        self.run_dm([dm(1, "d1")])
        self.assertEqual(json.loads(self.state.read_text())["dm_seen"], ["ig_d1"])
        with mock.patch.object(gta6_tips.time, "time", return_value=NOW + 15 * 86400):
            _, rc = self.run_dm([dm(1, "d1"), dm(2, "d2")])
        self.assertEqual(self.media_codes(), ["d2", "d2"])  # seen pruned ig_d1, dm_seen still has it
        self.assertEqual([i["id"] for i in self.sent(rc) if i["id"].startswith("ig_")], ["ig_d2"])
        self.assertEqual(json.loads(self.state.read_text())["dm_seen"], ["ig_d1", "ig_d2"])

    def test_dead_dm_reel_given_up_after_fail_limit(self):
        dead = lambda a: ok([]) if a["code"] == "gone" else dm_media()(a)  # deleted reel: never in the feed
        for n in range(gta6_tips.FAIL_LIMIT):  # each run also takes a good share, so it is no outage
            self.run_dm([dm(0, "gone")] + [dm(k + 1, f"ok{k}") for k in range(n + 1)], api={"mediaInfo": dead})
        state = json.loads(self.state.read_text())
        self.assertIn("ig_gone", state["dm_seen"])
        self.assertNotIn("ig_gone", state["fail_counts"])
        self.run_dm([dm(0, "gone")], api={"mediaInfo": dead})
        self.assertNotIn("gone", self.media_codes())

    def test_lone_photo_post_struck_every_run_and_given_up_however_rare_the_runs(self):
        def photo(a):  # a /p/ image post: mediaInfo knows it, but it has no video to transcribe
            return ok([{"node": {"media": {"code": a["code"], "media_type": 1, "caption": {"text": "tips list"},
                                           "user": {"username": "creator1", "pk": "pk1"}}}}])
        for n in range(gta6_tips.FAIL_LIMIT):  # the only Instagram video of each run (no outage pass), 20 days apart
            with mock.patch.object(gta6_tips.time, "time", return_value=NOW + n * 20 * 86400):
                self.run_dm([dm(1, url="https://www.instagram.com/p/pic1/")], api={"mediaInfo": photo})
            if n < gta6_tips.FAIL_LIMIT - 1:
                self.assertEqual(json.loads(self.state.read_text())["fail_counts"]["ig_pic1"]["n"], n + 1)
        state = json.loads(self.state.read_text())
        self.assertEqual((state["dm_seen"], state["fail_counts"]), (["ig_pic1"], {}))
        with mock.patch.object(gta6_tips.time, "time", return_value=NOW + 80 * 86400):
            self.run_dm([dm(1, url="https://www.instagram.com/p/pic1/")], api={"mediaInfo": photo})
        self.assertEqual(self.media_codes(), [])

    def test_share_seen_by_another_path_recorded_in_dm_seen(self):
        self.run_dm([], api={"keywordSearch": lambda a: ok([reel("d1")]) if a["q"] == "gta 6 tips" else ok([])})
        self.assertIn("ig_d1", self.seen())  # taken from the search
        self.run_dm([dm(1, "d1")])
        self.assertEqual(self.media_codes(), [])
        self.assertEqual(json.loads(self.state.read_text())["dm_seen"], ["ig_d1"])
        with mock.patch.object(gta6_tips.time, "time", return_value=NOW + 15 * 86400):
            self.run_dm([dm(1, "d1")])
        self.assertEqual(self.media_codes(), [])  # the seen prune does not bring it back

    def test_failed_dm_lookup_keeps_the_collected_caption(self):
        asked = []

        def mi(a):  # dm_reels' lookup fails, transcribe's works
            asked.append(a["code"])
            return {"ok": False, "class": "drift"} if len(asked) == 1 else dm_media()(a)
        cap = "GTA 6 tip: hide in the car wash"
        _, rc = self.run_dm([dm(1, "d1")], api={
            "keywordSearch": lambda a: ok([reel("d1", caption=cap)]) if a["q"] == "gta 6 tips" else ok([]),
            "mediaInfo": mi})
        ig = [i for i in self.sent(rc) if i["id"] == "ig_d1"]
        self.assertEqual([(i["text"], i["title"]) for i in ig], [(cap, cap)])

    def test_failed_dm_reel_not_seen_and_struck(self):
        self.run_dm([dm(1, "d1"), dm(2, "d2")], whisper_fail={"d1"})
        self.assertNotIn("ig_d1", self.seen())
        self.assertIn("ig_d2", self.seen())
        self.assertEqual(json.loads(self.state.read_text())["fail_counts"],
                         {"ig_d1": {"n": 1, "first": NOW, "dm": True}})  # a DM reel's strikes never expire

    def test_auth_on_dm_stops_instagram_one_notice_others_continue(self):
        search = {"keywordSearch": lambda a: ok([reel("s1")]) if a["q"] == "gta 6 tips" else ok([])}
        code, rc = self.run_dm([dm(1, "d1")], api={**search, "directInbox": {"ok": False, "class": "auth"}})
        self.assertFalse(code)
        self.assertEqual(sorted(i["id"] for i in self.sent(rc)), ["nw_gamespot tips", "rd_aaa"])
        self.assertEqual(self.media_codes(), [])  # the search reel waits too: no Instagram call after the Stop
        self.assertEqual(self.fake.ops()[-2:], ["directInbox", "directInbox"])  # re-import + one retry
        self.assertEqual(self.notes, [instagram.LOGIN_NOTICE, "0 new tips, 0 updated"])
        self.assertNotIn("ig_s1", self.seen())

    def test_rate_on_thread_stops_without_notice(self):
        self.run_dm([dm(1, "d1")], api={"directThread": {"ok": False, "class": "rate"}})
        self.assertEqual(self.media_codes(), [])
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])
        self.assertIn("instagram stopped for this run: rate", self.logged)

    def test_collect_stop_skips_dm_calls(self):
        self.run_dm([dm(1, "d1")], api={"keywordSearch": {"ok": False, "class": "rate"}})
        self.assertNotIn("directInbox", self.fake.ops())

    def test_dm_failure_or_no_chat_run_continues(self):
        for api in ({"directInbox": {"ok": False, "class": "drift"}}, {"directInbox": inbox(
                {"thread_key": "o1", "is_group": False, "usernames": ["pal"], "user_fbids": ["pal"]})}):
            if self.state.exists():
                self.state.unlink()
            code, rc = self.run_dm([dm(1, "d1")], api=api)
            self.assertFalse(code)
            self.assertEqual(sorted(i["id"] for i in self.sent(rc)), ["nw_gamespot tips", "rd_aaa"])
            self.assertEqual(self.notes[-1], "0 new tips, 0 updated")
        self.assertIn("instagram dm: no chat with @curator_account", self.logged)

    def test_dm_crash_isolated(self):
        with mock.patch.object(gta6_tips.instagram, "dm_reels", side_effect=RuntimeError("boom")):
            code, rc = self.run_dm([])
        self.assertFalse(code)
        self.assertIn("instagram dm failed: boom", self.logged)
        self.assertEqual(sorted(i["id"] for i in self.sent(rc)), ["nw_gamespot tips", "rd_aaa"])

    def test_opted_out_creator_dropped_before_any_fetch(self):
        import optout
        optout.save(self.root / "data" / "optout.json", optout.add(optout.empty(), [
            optout.parse_entry("instagram:@nope")], "2026-11-25T00:00:00Z")[0])
        _, rc = self.run_dm([dm(1, "d1", creator="nope"), dm(2, "d2")])
        self.assertEqual(self.media_codes(), ["d2", "d2"])  # d1: no mediaInfo, no download
        self.assertEqual([i["id"] for i in self.sent(rc) if i["id"].startswith("ig_")], ["ig_d2"])
        self.assertNotIn("ig_d1", self.seen())

    def test_opted_out_owner_learned_from_media_dropped_before_download(self):
        import optout
        optout.save(self.root / "data" / "optout.json", optout.add(optout.empty(), [
            optout.parse_entry("instagram:@creator1")], "2026-11-25T00:00:00Z")[0])
        _, rc = self.run_dm([dm(1, "d1", creator="reposter")])  # shared_from differs from the reel's owner
        self.assertEqual(self.media_codes(), ["d1"])  # dm_reels' lookup only
        self.assertEqual(self.fake.videos, [])
        self.assertFalse([i for i in self.sent(rc) if i["id"].startswith("ig_")])
        self.assertIn("ig_d1", self.seen())  # not looked up again next run
        self.assertEqual(json.loads(self.state.read_text())["dm_seen"], ["ig_d1"])

    def test_no_llm_lists_dm_reels_no_media_info_no_download(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        before = self.state.read_bytes()
        _, rc = self.run_dm([dm(1, "d1", creator="maker")], argv=("gta6_tips.py", "--no-llm"))
        rc.assert_not_called()
        self.assertEqual(self.fake.ops(), ["keywordSearch"] * 5 + ["directInbox", "directThread"])
        self.assertEqual(self.fake.logins, [])
        self.assertIn("instagram dm @curator_account: 1 new reels (of 1 shared)", self.logged)
        self.assertIn("  Instagram: @maker: Instagram reel by @maker", self.logged)
        self.assertEqual(self.state.read_bytes(), before)


def ytv(vid, views=1000, title="GTA 6 beginner tips", short=False, duration=300, channel="Chan", channel_id="UCchan",
        query="GTA 6 tips and tricks", age_h=5):
    return {"id": "yt_" + vid, "platform": "youtube_short" if short else "youtube", "source": "YouTube: " + channel,
            "title": title, "views": views, "age": f"{age_h}h ago", "text": "", "channel": channel,
            "channel_id": channel_id, "watched": False, "query": query, "posted": NOW - age_h * 3600,
            "duration": duration,
            "url": f"https://www.youtube.com/shorts/{vid}" if short else f"https://www.youtube.com/watch?v={vid}"}


def yt_tip(vid):
    return {"title": "Lose the cops under bridges", "body": "Park under a bridge to break line of sight.",
            "category": "driving", "spoiler": False, "hint": None, "unverified": False, "steps": None,
            "sources": [{"name": "YouTube: Chan", "url": f"https://www.youtube.com/watch?v={vid}"}], "same_as": None}


class VideoBase(MainBase):
    """main() with the real triage + youtube_text; yt-dlp/whisper stubbed by FakeYt, the triage call by triage_reply."""

    def setUp(self):
        super().setUp()
        self.root = Path(self.dir.name)
        self.creators_file = self.root / "data" / "creators.json"
        self.log = mock.Mock()  # one log for every module main() drives
        for p in (mock.patch.object(gta6_tips.time, "time", return_value=NOW),
                  mock.patch.object(gta6_tips.time, "sleep"),
                  *(mock.patch.object(m, "log", self.log) for m in (gta6_tips, video_triage, youtube_text, creators))):
            p.start()
            self.addCleanup(p.stop)

    @property
    def logged(self):
        return [" ".join(map(str, c.args)) for c in self.log.call_args_list]

    def triage_reply(self, prompt):
        self.calls_at_triage = len(self.fake.calls)
        return super().triage_reply(prompt)

    def run_yt(self, videos, reply='{"tips": []}', argv=("gta6_tips.py",), fake=None, **fake_kw):
        self.fake = fake or FakeYt(**fake_kw)
        with mock.patch.object(gta6_tips, "youtube", return_value=videos), \
                mock.patch.object(youtube_text.subprocess, "run", self.fake), mock.patch.object(sys, "argv", list(argv)):
            return self.run_main(reply)

    def sent(self, rc):
        """Every item of every tips call, by id."""
        return {i["id"]: i for c in rc.call_args_list for i in json.loads(c.args[0].split("DATA:\n", 1)[1])}

    def state_json(self):
        return json.loads(self.state.read_text())

    def caption_ids(self):
        return [re.search(r"([A-Za-z0-9_-]{11})$", c[-1]).group(1) for c in self.fake.calls
                if c[0] == youtube_text.YTDLP and "--write-subs" in c]


class VideoMainTest(VideoBase):
    def test_captions_sent_as_transcript_seen_and_channel_tracked(self):
        code, rc = self.run_yt([ytv("aaaaaaaaaaa", views=5000), ytv("bbbbbbbbbbb")], json.dumps({"tips": [yt_tip("aaaaaaaaaaa")]}),
                               default={"auto": ["en-orig", "en"]})
        self.assertFalse(code)
        self.assertEqual(self.calls_at_triage, 0)  # triage before any caption fetch
        sent = self.sent(rc)
        self.assertEqual(sent["yt_aaaaaaaaaaa"]["transcript"], "auto en-orig words")
        self.assertEqual(sent["yt_aaaaaaaaaaa"]["views"], 5000)
        for k in gta6_tips.INTERNAL:
            self.assertNotIn(k, sent["yt_aaaaaaaaaaa"])
        self.assertEqual(set(self.state_json()["seen"]), {"rd_aaa", "nw_gamespot tips", "yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"})
        saved = json.loads(self.creators_file.read_text())
        self.assertEqual((saved["creators"]["youtube:UCchan"]["checked"], saved["creators"]["youtube:UCchan"]["tips_accepted"]),
                         (2, 1))
        self.assertEqual(saved["queries"], {"youtube:GTA 6 tips and tricks": {"sent": 2, "accepted": 1}})
        self.assertIn("videos: 2 candidates → 2 rule-kept → 2 triage-kept → 2 transcribed", self.logged)

    def test_top_6_long_videos_rest_not_seen(self):
        vids = [ytv(f"v{n:010d}", views=100000 - n * 1000) for n in range(12)]
        self.run_yt(vids, default={"auto": ["en"]})
        self.assertEqual(self.caption_ids(), [f"v{n:010d}" for n in range(6)])  # best (most views) first
        seen = set(self.state_json()["seen"])
        self.assertTrue({f"yt_v{n:010d}" for n in range(6)} <= seen)
        self.assertFalse({f"yt_v{n:010d}" for n in range(6, 12)} & seen)  # over the cap: back next run

    def test_triage_picks_order_rejects_seen_over_cap_not(self):
        vids = [ytv(f"v{n:010d}") for n in range(12)] + [ytv("junktrailer", title="GTA 6 trailer 3 reaction")]
        self.keep = [f"yt_v{n:010d}" for n in range(11, -1, -1) if n != 5]  # 11 picks, best = v11; v5 dropped
        self.run_yt(vids, default={"auto": ["en"]})
        self.assertEqual(self.caption_ids(), [f"v{n:010d}" for n in range(11, 5, -1)])
        seen = set(self.state_json()["seen"])
        self.assertIn("yt_v0000000005", seen)   # rejected by triage → never re-triaged
        self.assertIn("yt_junktrailer", seen)   # rejected by the rules
        self.assertNotIn("yt_v0000000000", seen)  # picked but over the cap
        rows = json.loads(self.triage_prompts[0].split("DATA:\n", 1)[1])
        self.assertEqual(len(rows), 12)  # the junk one never reaches the call
        self.assertIn("videos: 13 candidates → 12 rule-kept → 11 triage-kept → 6 transcribed", self.logged)

    def test_triage_failure_falls_back_to_rule_order(self):
        vids = [ytv("lowlowlowlo", views=10, title="GTA 6 clip"), ytv("highhighhig", views=90000)]
        self.keep = None
        code, rc = self.run_yt(vids, default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertEqual(self.caption_ids(), ["highhighhig", "lowlowlowlo"])
        self.assertEqual(len(self.triage_prompts), 1)
        self.assertIn("video triage: Claude failed or gave invalid output; using rule-score order", self.logged)
        self.assertEqual(set(self.sent(rc)) - {"rd_aaa", "nw_gamespot tips"}, {"yt_highhighhig", "yt_lowlowlowlo"})

    def test_whisper_cap_3_failures_not_seen(self):
        vids = [ytv(f"w{n:010d}", views=9000 - n) for n in range(5)] + [ytv("brokenbroke", views=1)]
        self.run_yt(vids, fake=FakeYt({"brokenbroke": {"fail": True}}, default={"duration": 300}))
        self.assertEqual([c[0] for c in self.fake.calls].count(gta6_tips.instagram.WHISPER), 3)
        seen = set(self.state_json()["seen"])
        self.assertTrue({f"yt_w{n:010d}" for n in range(3)} <= seen)
        self.assertFalse({"yt_w0000000003", "yt_w0000000004", "yt_brokenbroke"} & seen)
        self.assertEqual(self.state_json()["fail_counts"], {"yt_brokenbroke": {"n": 1, "first": NOW}})
        self.assertEqual(self.notes, ["0 new tips, 0 updated"])

    def test_too_long_without_captions_marked_seen(self):
        self.run_yt([ytv("longlonglon", duration=None)], fake=FakeYt({"longlonglon": {"duration": 3600}}))
        self.assertIn("yt_longlonglon", self.state_json()["seen"])
        self.assertNotIn(gta6_tips.instagram.WHISPER, [c[0] for c in self.fake.calls])

    def test_fail_budget_counts_runs_keeps_first(self):
        # a working video each run: YouTube was up, so the broken one's failure is its own (C16)
        def broken():
            return FakeYt({"brokenbroke": {"fail": True}}, default={"auto": ["en"]})
        self.run_yt([ytv("brokenbroke"), ytv("finefinefin")], fake=broken())
        self.assertEqual(self.state_json()["fail_counts"], {"yt_brokenbroke": {"n": 1, "first": NOW}})
        with mock.patch.object(gta6_tips.time, "time", return_value=NOW + 3600):
            self.state.write_text(json.dumps({**self.state_json(), "seen": {}}))
            self.run_yt([ytv("brokenbroke"), ytv("finefinefin")], fake=broken())
        self.assertEqual(self.state_json()["fail_counts"], {"yt_brokenbroke": {"n": 2, "first": NOW}})
        self.assertNotIn("yt_brokenbroke", self.state_json()["seen"])

    def test_fail_budget_gives_up_after_3_runs_and_prunes_by_age(self):
        day = 86400
        self.state.write_text(json.dumps({"seen": {"yt_seenseen00": NOW}, "last_run": 1, "fail_counts": {
            "yt_brokenbroke": {"n": 2, "first": NOW - day},
            "yt_missingrun": {"n": 1, "first": NOW - 13 * day},   # not a candidate this run: kept (outage-safe)
            "ig_stale": {"n": 2, "first": NOW - 14 * day},         # 14 days old: pruned like seen
            "yt_seenseen00": {"n": 1, "first": NOW},               # seen: pruned
            "yt_badshape0": 2}}))                                   # old/odd shape: dropped
        self.run_yt([ytv("brokenbroke"), ytv("finefinefin")],
                    fake=FakeYt({"brokenbroke": {"fail": True}}, default={"auto": ["en"]}))
        state = self.state_json()
        self.assertIn("yt_brokenbroke", state["seen"])  # 3rd failure: given up
        self.assertEqual(state["fail_counts"], {"yt_missingrun": {"n": 1, "first": NOW - 13 * day}})
        self.assertTrue(any("yt_brokenbroke: failed 3 runs, giving up" in line for line in self.logged))

    def test_success_clears_fail_count(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1,
                                          "fail_counts": {"yt_finefinefin": {"n": 2, "first": NOW}}}))
        self.run_yt([ytv("finefinefin")], default={"auto": ["en"]})
        self.assertEqual(self.state_json()["fail_counts"], {})

    def test_all_videos_failed_notifies_once(self):
        self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")], default={"fail": True})
        self.assertEqual(self.notes, ["Video transcripts: all 2 failed — see run.log", "0 new tips, 0 updated"])

    def test_nothing_else_new_still_saves_rejects_and_counts(self):
        self.state.write_text(json.dumps({"seen": {"rd_aaa": NOW, "nw_gamespot tips": NOW}, "last_run": 1}))
        self.keep = ["yt_bbbbbbbbbbb", "yt_longlonglon"]
        code, rc = self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb"), ytv("junkjunkjun", title="GTA 6 trailer"),
                                ytv("longlonglon", duration=None)],
                               fake=FakeYt({"bbbbbbbbbbb": {"fail": True}, "longlonglon": {"duration": 3600}}))
        rc.assert_not_called()  # one pick failed, the other is too long without captions: nothing to send
        self.assertFalse(code)
        state = self.state_json()
        self.assertTrue({"yt_aaaaaaaaaaa", "yt_junkjunkjun", "yt_longlonglon"} <= set(state["seen"]))  # rejects + skip
        self.assertEqual(state["fail_counts"], {"yt_bbbbbbbbbbb": {"n": 1, "first": NOW}})

    def test_transcribed_videos_always_in_the_batch(self):
        many = [{"id": f"rd_{n:03d}", "source": "r/GTA6", "title": f"tip {n}", "text": "", "score": 1000 - n,
                 "comments": 1, "url": f"https://www.reddit.com/comments/{n}"} for n in range(260)]
        with mock.patch.object(gta6_tips, "reddit", return_value=(many, False)), \
                mock.patch.object(gta6_tips, "MAX_CHUNKS", 9):  # 9 x 30 items: only the 250 cap cuts here
            _, rc = self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")], default={"auto": ["en"]})
        sent = self.sent(rc)
        self.assertTrue({"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"} <= set(sent))
        self.assertEqual(len(sent), 250)
        self.assertIn("rd_000", sent)  # the rest still highest-score first
        self.assertNotIn("rd_259", sent)
        self.assertTrue({"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"} <= set(self.state_json()["seen"]))

    def test_claude_failure_keeps_video_bookkeeping_only(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        self.keep = ["yt_finefinefin", "yt_brokenbroke"]
        code, _ = self.run_yt([ytv("finefinefin"), ytv("brokenbroke"), ytv("rejectedrej")], None,
                              fake=FakeYt({"brokenbroke": {"fail": True}}, default={"auto": ["en"]}))
        self.assertEqual(code, 1)
        state = self.state_json()
        self.assertEqual(state["fail_counts"], {"yt_brokenbroke": {"n": 1, "first": NOW}})
        self.assertEqual(set(state["seen"]), {"yt_rejectedrej"})  # the batch itself stays unseen
        self.assertEqual(state["last_run"], 1)

    def test_watched_listing_without_views_keeps_search_views(self):
        search = ytv("aaaaaaaaaaa", views=50000)
        watched = {**search, "views": 0, "watched": True, "query": "watch", "age": None, "posted": None}
        merged = gta6_tips.merge_youtube([search], [watched])
        self.assertEqual((merged[0]["views"], merged[0]["watched"], merged[0]["query"], merged[0]["posted"]),
                         (50000, True, "watch", search["posted"]))

    def test_failed_migration_does_not_stop_the_run(self):
        legacy = self.root / "data" / "ig_accounts.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text(json.dumps({"accounts": {"pro": {"user_id": "77", "status": "watching"}}}))
        with mock.patch.object(creators, "save", side_effect=OSError("disk full")):
            code, rc = self.run_yt([])
        self.assertFalse(code)
        rc.assert_called_once()
        self.assertTrue(legacy.exists())
        self.assertTrue(any("migration from ig_accounts.json failed" in line for line in self.logged))

    def test_no_llm_no_triage_call_no_caption_fetch(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        before = self.state.read_bytes()
        _, rc = self.run_yt([ytv("aaaaaaaaaaa")], REPLY, argv=("gta6_tips.py", "--no-llm"))
        rc.assert_not_called()
        self.assertEqual((self.fake.calls, self.triage_prompts), ([], []))
        self.assertTrue(any("YouTube: Chan: GTA 6 beginner tips" in line for line in self.logged))
        self.assertEqual(self.state.read_bytes(), before)

    def test_prompt_covers_youtube_transcripts(self):
        p = gta6_tips.PROMPT
        self.assertIn('YouTube videos and Shorts (source "YouTube: <channel>"): "transcript" is the video\'s captions', p)
        self.assertIn("Spoken tips\n  count as much as written ones", p)
        self.assertIn("Ignore sponsor reads, subscribe/like/bell asks", p)
        self.assertIn("the steps rule applies to it", p)


class TriageAskTest(unittest.TestCase):
    def test_one_haiku_call_with_the_shared_runner_and_token(self):
        done = subprocess.CompletedProcess([], 0, stdout='{"keep": []}', stderr="")
        with mock.patch.object(gta6_tips.subprocess, "run", return_value=done) as run:
            self.assertEqual(gta6_tips.triage_ask("prompt"), '{"keep": []}')
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:2], [gta6_tips.CLAUDE, "-p"])
        self.assertEqual(cmd[cmd.index("--model") + 1], "haiku")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        self.assertEqual(run.call_args.kwargs["input"], "prompt")
        self.assertEqual(run.call_args.kwargs["timeout"], 300)
        self.assertEqual(set(run.call_args.kwargs["env"]) - {"CLAUDE_CODE_OAUTH_TOKEN"}, {"HOME", "USER", "LOGNAME", "PATH"})


class ShortsAndChannelsMainTest(VideoBase):
    """C14 / C13 through main(): the real youtube() on a captured search page, watched channels via yt-dlp."""

    def run_search(self, fake, reply='{"tips": []}', search=True):
        body = (Path(__file__).parent / "fixtures" / "youtube" / "search_lockup.html").read_text(encoding="utf-8")
        self.fake = fake
        with mock.patch.object(gta6_tips, "get", return_value=body if search else None), \
                mock.patch.object(youtube_text.subprocess, "run", fake):
            return self.run_main(reply)

    def setUp(self):
        super().setUp()
        p = mock.patch.object(gta6_tips, "youtube", REAL_YOUTUBE)
        p.start()
        self.addCleanup(p.stop)

    def test_search_shorts_capped_15_with_long_videos_capped_6(self):
        code, rc = self.run_search(FakeYt(default={"auto": ["en"], "channel": "Robbin Rams", "channel_id": "UCLX",
                                                   "duration": 40}))
        self.assertFalse(code)
        sent = self.sent(rc)
        shorts = [i for i in sent.values() if i["url"].startswith("https://www.youtube.com/shorts/")]
        longs = [i for i in sent.values() if "/watch?v=" in i["url"]]
        self.assertEqual((len(shorts), len(longs)), (15, 6))
        self.assertTrue(all(s["source"] == "YouTube: Robbin Rams" and s["transcript"] for s in shorts))
        self.assertTrue(any("youtube: 17 videos, 25 shorts" in line for line in self.logged))
        rows = json.loads(self.triage_prompts[0].split("DATA:\n", 1)[1])
        self.assertIn("youtube_short", {r[1] for r in rows})
        saved = json.loads(self.creators_file.read_text())
        self.assertEqual(saved["creators"]["youtube:UCLX"]["checked"], 15)  # Short creators resolved via yt-dlp

    def watch_channel(self, **over):
        creators.save(self.creators_file, {"queries": {}, "creators": {"youtube:UCw": {
            "platform": "youtube", "handle": "Watched", "id": "UCw", "status": "watching",
            "added": "2027-01-01T00:00:00Z", "status_changed": "2027-01-01T00:00:00Z", "checked": 3,
            "tips_accepted": 2, "last_tip": "2027-01-10T00:00:00Z", "since_tip": 0, **over}}})

    def test_watched_channel_uploads_and_shorts_join_and_count(self):
        self.watch_channel()
        listing = {"channel": "Watched", "entries": [
            {"id": "upload00001", "title": "GTA 6 hidden garage", "duration": 400, "view_count": 50, "timestamp": NOW - 3600}]}
        shorts = {"channel": "Watched", "entries": [{"id": "wshort00001", "title": "GTA 6 quick tip", "view_count": 9}]}
        fake = FakeYt(channels={("UCw", "videos"): listing, ("UCw", "shorts"): shorts},
                      default={"auto": ["en"], "channel": "Watched", "channel_id": "UCw"})
        code, rc = self.run_search(fake, json.dumps({"tips": [yt_tip("upload00001")]}), search=False)
        sent = self.sent(rc)
        self.assertEqual(set(sent) - {"rd_aaa", "nw_gamespot tips"}, {"yt_upload00001", "yt_wshort00001"})
        self.assertEqual(sent["yt_upload00001"]["source"], "YouTube: Watched")
        lists = [c for c in fake.calls if "--flat-playlist" in c]
        self.assertEqual([c[-1] for c in lists], ["https://www.youtube.com/channel/UCw/videos",
                                                  "https://www.youtube.com/channel/UCw/shorts"])
        w = json.loads(self.creators_file.read_text())["creators"]["youtube:UCw"]
        self.assertEqual((w["checked"], w["tips_accepted"], w["status"]), (5, 3, "watching"))
        q = json.loads(self.creators_file.read_text())["queries"]
        self.assertEqual(q, {"youtube:watch": {"sent": 2, "accepted": 1}})

    def stale(self):
        self.watch_channel(last_tip="2026-11-01T00:00:00Z", status_changed="2026-11-01T00:00:00Z",
                           added="2026-11-01T00:00:00Z")

    def test_stale_watched_channel_dropped_only_when_listed(self):
        self.stale()
        self.run_search(FakeYt(channels={("UCw", "videos"): "fail", ("UCw", "shorts"): "fail"}), search=False)
        self.assertEqual(creators.load(self.creators_file)["creators"]["youtube:UCw"]["status"], "watching")
        self.assertIn("youtube channel Watched videos: yt-dlp exit 1: ERROR: unavailable", self.logged)
        self.state.unlink()  # reddit/news items new again (a run with nothing new skips the watchlist)
        self.run_search(FakeYt(channels={("UCw", "videos"): {"entries": []}}), search=False)
        self.assertEqual(creators.load(self.creators_file)["creators"]["youtube:UCw"]["status"], "dropped")


def big_rd(n, size, score=None):
    return {"id": f"rd_{n:03d}", "source": "r/GTA6", "title": f"tip {n}", "text": "x" * size,
            "score": 1000 - n if score is None else score, "comments": 1, "url": f"https://www.reddit.com/comments/{n}"}


def rd_tip(n, title=None, same_as=None):
    return {"title": title or f"Reddit tip number {n}", "body": "Do the thing.", "category": "advice", "spoiler": False,
            "hint": None, "unverified": False, "steps": None,
            "sources": [{"name": "r/GTA6", "url": f"https://www.reddit.com/comments/{n}"}], "same_as": same_as}


def wire_len(chunk):
    """Length of the JSON Claude gets for these items (INTERNAL fields stripped), computed independently."""
    return len(json.dumps([{k: v for k, v in i.items() if k not in gta6_tips.INTERNAL} for i in chunk],
                          ensure_ascii=False))


def payload_parts(payload):
    existing, data = payload.split("EXISTING:\n", 1)[1].split("\n\nDATA:\n", 1)
    return json.loads(existing), data


class ChunkBatchTest(unittest.TestCase):
    """C15: chunk_batch splits the batch by serialized size, videos spread, at most 8 chunks of 40k by default."""

    def test_small_batch_is_one_chunk_in_order(self):
        self.assertEqual(gta6_tips.chunk_batch(ITEMS), ([ITEMS], []))

    def test_empty_batch(self):
        self.assertEqual(gta6_tips.chunk_batch([]), ([], []))

    def test_chunks_stay_under_the_limit_cover_everything_keep_order(self):
        items = [big_rd(n, 9000) for n in range(24)]  # ~217k chars of JSON → 6 chunks of 4
        chunks, rest = gta6_tips.chunk_batch(items)
        self.assertEqual(rest, [])
        self.assertEqual(len(chunks), 6)
        for c in chunks:
            self.assertLessEqual(wire_len(c), 40_000)
            self.assertEqual(c, sorted(c, key=items.index))  # batch order (highest signal first) kept inside
        self.assertEqual(sorted(i["id"] for c in chunks for i in c), sorted(i["id"] for i in items))

    def test_limit_counts_the_json_claude_gets_not_internal_fields(self):
        a, b = ({**big_rd(n, 19_000), "channel": "y" * 50_000} for n in range(2))  # "channel" is never sent
        chunks, _ = gta6_tips.chunk_batch([a, b])
        self.assertEqual(len(chunks), 1)
        self.assertLessEqual(wire_len(chunks[0]), 40_000)

    def test_exact_boundary(self):
        base = wire_len([big_rd(0, 0, score=5)]) - 2  # one item without the list brackets
        pad = (40_000 - 2 - 2) // 2 - base  # two items + ", " + "[]" land exactly on 40,000
        a, b = big_rd(0, pad, score=5), big_rd(1, pad, score=5)
        self.assertEqual(wire_len([a, b]), 40_000)
        self.assertEqual(len(gta6_tips.chunk_batch([a, b])[0]), 1)
        b = big_rd(1, pad + 1, score=5)
        self.assertEqual(wire_len([a, b]), 40_001)
        self.assertEqual(len(gta6_tips.chunk_batch([a, b])[0]), 2)

    def test_videos_spread_across_chunks(self):
        vids = [{**ytv(f"v{n:010d}"), "transcript": "w" * 6000} for n in range(4)]
        items = vids + [big_rd(n, 9000) for n in range(12)]
        chunks, rest = gta6_tips.chunk_batch(items)
        self.assertEqual(rest, [])
        self.assertEqual(len(chunks), 4)
        self.assertEqual([sum(gta6_tips.is_video(i) for i in c) for c in chunks], [1, 1, 1, 1])
        for c in chunks:
            self.assertLessEqual(wire_len(c), 40_000)

    def test_oversize_item_goes_alone(self):
        items = [big_rd(0, 1000), big_rd(1, 130_000), big_rd(2, 1000)]
        chunks, rest = gta6_tips.chunk_batch(items)
        self.assertEqual(rest, [])
        self.assertIn([items[1]], chunks)
        self.assertEqual(sorted(i["id"] for c in chunks for i in c), ["rd_000", "rd_001", "rd_002"])

    def test_max_8_chunks_rest_is_the_lowest_signal(self):
        items = [big_rd(n, 16_000) for n in range(19)]  # 2 fit per chunk → 10 chunks needed
        chunks, rest = gta6_tips.chunk_batch(items)
        self.assertEqual(len(chunks), 8)
        self.assertEqual([i["id"] for i in rest], [f"rd_{n:03d}" for n in range(16, 19)])
        for c in chunks:
            self.assertLessEqual(wire_len(c), 40_000)

    def test_random_batches_hold_the_invariants(self):
        import random
        rnd = random.Random(7)
        for _ in range(300):
            items = [big_rd(n, rnd.choice([10, 500, 6000, 12_000, 25_000, 42_000])) for n in range(rnd.randint(0, 40))]
            items = [{**ytv(f"v{n:010d}"), "transcript": "t" * rnd.randint(0, 6500)} if rnd.random() < .3 else i
                     for n, i in enumerate(items)]
            chunks, rest = gta6_tips.chunk_batch(items, most=6)
            self.assertLessEqual(len(chunks), 6)
            got = [i["id"] for c in chunks for i in c] + [i["id"] for i in rest]
            self.assertEqual(sorted(got), sorted(i["id"] for i in items))  # every item exactly once
            for c in chunks:
                self.assertTrue(c)
                self.assertTrue(len(c) == 1 or wire_len(c) <= 40_000)
                self.assertEqual(c, sorted(c, key=items.index))
            if rest:  # only when 6 chunks are really full: nothing left over fits anywhere
                self.assertEqual(len(chunks), 6)
                for i in rest:
                    self.assertTrue(all(wire_len(c + [i]) > 40_000 for c in chunks))
            n_vids = sum(map(gta6_tips.is_video, items))
            if n_vids >= len(chunks):  # spread: every chunk gets a video before any gets a second
                self.assertTrue(all(any(map(gta6_tips.is_video, c)) for c in chunks))


def small_vid(n, transcript=100):
    return {**ytv(f"v{n:010d}"), "transcript": "w" * transcript}


class PlanCallsTest(unittest.TestCase):
    """C4: videos go to their own calls (≤3 videos, ≤90k chars each, ≤12 calls), Reddit/news to ≤8 text chunks."""

    def test_videos_and_text_go_to_separate_calls(self):
        vids = [small_vid(0), small_vid(1)]
        calls, rest = gta6_tips.plan_calls([vids[0]] + ITEMS + [vids[1]])
        self.assertEqual(calls, [("chunk", ITEMS), ("video call", vids)])
        self.assertEqual(rest, [])

    def test_empty_and_one_kind_only(self):
        self.assertEqual(gta6_tips.plan_calls([]), ([], []))
        self.assertEqual(gta6_tips.plan_calls(ITEMS), ([("chunk", ITEMS)], []))
        vids = [small_vid(n) for n in range(2)]
        self.assertEqual(gta6_tips.plan_calls(vids), ([("video call", vids)], []))

    def test_at_most_3_videos_per_call_in_order(self):
        vids = [small_vid(n) for n in range(7)]
        calls, rest = gta6_tips.plan_calls(vids)
        self.assertEqual(rest, [])
        self.assertEqual(len(calls), 3)
        for kind, c in calls:
            self.assertEqual(kind, "video call")
            self.assertLessEqual(len(c), 3)
            self.assertEqual(c, sorted(c, key=vids.index))
        self.assertEqual(sorted(i["id"] for _, c in calls for i in c), sorted(i["id"] for i in vids))

    def test_video_calls_stay_under_90k_chars(self):
        vids = [small_vid(n, 40_000) for n in range(6)]  # 2 fit in 90k, 3 do not
        calls, rest = gta6_tips.plan_calls(vids)
        self.assertEqual((len(calls), rest), (3, []))
        for _, c in calls:
            self.assertLessEqual(wire_len(c), 90_000)
            self.assertEqual(len(c), 2)

    def test_limits_8_text_chunks_and_12_video_calls(self):
        texts = [big_rd(n, 16_000) for n in range(19)]  # 10 text chunks needed
        vids = [small_vid(n) for n in range(40)]  # 14 video calls needed
        calls, rest = gta6_tips.plan_calls(vids + texts)
        kinds = [k for k, _ in calls]
        self.assertEqual(kinds, ["chunk"] * 8 + ["video call"] * 12)
        self.assertEqual({i["id"] for i in rest},
                         {f"rd_{n:03d}" for n in range(16, 19)} | {i["id"] for i in vids[36:]})  # lowest signal out
        for k, c in calls:
            self.assertLessEqual(wire_len(c), 40_000 if k == "chunk" else 90_000)
            self.assertTrue(k == "chunk" or len(c) <= 3)

    def test_random_batches_hold_the_invariants(self):
        import random
        rnd = random.Random(11)
        for _ in range(300):
            items = [small_vid(n, rnd.choice([0, 800, 8000, 20_000, 45_000])) if rnd.random() < .5
                     else big_rd(n, rnd.choice([10, 1000, 6000, 16_000, 45_000])) for n in range(rnd.randint(0, 90))]
            calls, rest = gta6_tips.plan_calls(items)
            got = [i["id"] for _, c in calls for i in c] + [i["id"] for i in rest]
            self.assertEqual(sorted(got), sorted(i["id"] for i in items))  # every item exactly once
            self.assertLessEqual(sum(k == "chunk" for k, _ in calls), 8)
            self.assertLessEqual(sum(k == "video call" for k, _ in calls), 12)
            for k, c in calls:
                self.assertTrue(c)
                self.assertTrue(all(gta6_tips.is_video(i) == (k == "video call") for i in c))  # never mixed
                if k == "video call":
                    self.assertLessEqual(len(c), 3)
                    self.assertTrue(len(c) == 1 or wire_len(c) <= 90_000)
                else:
                    self.assertLessEqual(len(c), 30)
                    self.assertTrue(len(c) == 1 or wire_len(c) <= 40_000)


class ChunkedMainTest(VideoBase):
    """C15: main() sends each chunk as its own call, threading the store through; failures stay per chunk."""

    def run_chunks(self, items, replies, videos=(), argv=("gta6_tips.py",), **fake_kw):
        self.fake, self.payloads = FakeYt(**fake_kw), []
        replies = list(replies)

        def reply(payload, *a, **k):
            self.payloads.append(payload)
            r = replies.pop(0)
            return r(payload) if callable(r) else r

        with mock.patch.object(gta6_tips, "reddit", return_value=(items, False)), \
                mock.patch.object(gta6_tips, "youtube", return_value=list(videos)), \
                mock.patch.object(youtube_text.subprocess, "run", self.fake), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=reply), \
                mock.patch.object(sys, "argv", list(argv)), mock.patch("builtins.print"):
            return gta6_tips.main()

    def sent_ids(self, n):
        return [i["id"] for i in json.loads(payload_parts(self.payloads[n])[1])]

    def test_second_chunk_sees_first_chunks_tips_and_dedupes(self):
        items = [big_rd(n, 16_000) for n in range(4)]

        def second(payload):
            existing = payload_parts(payload)[0]
            return json.dumps({"tips": [rd_tip(1, "Same tip again", same_as=existing[0][0])]})

        code = self.run_chunks(items, [json.dumps({"tips": [rd_tip(0)]}), second])
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 2)
        self.assertEqual(payload_parts(self.payloads[0])[0], [])
        self.assertEqual([e[1] for e in payload_parts(self.payloads[1])[0]], ["Reddit tip number 0"])
        for p in self.payloads:
            self.assertLessEqual(len(payload_parts(p)[1]), 40_000)
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual(len(store["tips"]), 1)  # chunk 2's duplicate became a source on chunk 1's tip
        self.assertEqual(len(store["tips"][0]["sources"]), 2)
        self.assertEqual(set(self.state_json()["seen"]), {i["id"] for i in items} | {"nw_gamespot tips"})
        self.assertEqual(self.state_json()["last_run"], NOW)
        self.assertEqual(self.notes, ["1 new tips, 0 updated"])  # one tip, found twice in one run
        lines = [l for l in self.logged if l.startswith("claude chunk ")]
        self.assertEqual(len(lines), 2, self.logged)
        self.assertTrue(lines[0].startswith("claude chunk 1/2: "), lines)
        self.assertTrue(lines[1].startswith("claude chunk 2/2: "), lines)

    def test_same_run_duplicate_in_a_later_chunk_does_not_confirm(self):
        # "unverified" clears only when a LATER run adds an outlet, never a duplicate from the same batch
        items = [big_rd(n, 16_000) for n in range(4)]
        rumour = {**rd_tip(0, "Hidden pier shop rumour"), "unverified": True}

        def second(payload):
            existing = payload_parts(payload)[0]
            return json.dumps({"tips": [{**rumour, "same_as": existing[0][0], "sources": [
                {"name": "GameSpot", "url": "https://www.gamespot.com/articles/gta-6-tips/"}]}]})

        code = self.run_chunks(items, [json.dumps({"tips": [rumour]}), second])
        self.assertFalse(code)
        [tip] = json.loads(self.tips.read_text())["tips"]
        self.assertEqual(len(tips_store.outlets(tip["sources"])), 2)  # both outlets kept
        self.assertTrue(tip["unverified"])
        self.assertEqual(self.notes, ["1 new tips, 0 updated"])

    def test_leftovers_alone_still_advance_last_run(self):
        # a 9th chunk's worth of lowest-signal items is cut like the 250 cap; only a failed chunk holds last_run
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        self.run_chunks([big_rd(n, 16_000) for n in range(17)], ['{"tips": []}'] * 8)
        self.assertEqual(len(self.payloads), 8)
        self.assertNotIn("rd_016", self.state_json()["seen"])
        self.assertEqual(self.state_json()["last_run"], NOW)

    def test_one_chunk_fails_others_saved_its_items_unseen(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        vids = [ytv("aaaaaaaaaaa", views=9000), ytv("bbbbbbbbbbb", views=10)]
        def first(payload):  # one tip per item it was sent
            ids = [i["id"] for i in json.loads(payload_parts(payload)[1])]
            return json.dumps({"tips": [rd_tip(int(x[3:])) if x.startswith("rd_") else yt_tip(x[3:])
                                        for x in ids if x[:3] in ("rd_", "yt_")]})

        code = self.run_chunks([big_rd(n, 16_000) for n in range(4)], [first, None, first],
                               videos=vids, default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 3)  # 2 text chunks, then 1 video call
        ok_ids, bad_ids, vid_ids = set(self.sent_ids(0)), set(self.sent_ids(1)), set(self.sent_ids(2))
        self.assertEqual(vid_ids, {"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"})
        self.assertFalse(any(x.startswith("yt_") for x in ok_ids | bad_ids))  # videos never ride in text chunks
        state = self.state_json()
        self.assertEqual(set(state["seen"]), ok_ids | vid_ids)  # the failed chunk's items come back next run
        self.assertEqual(state["fail_counts"], {})
        self.assertEqual(state["last_run"], 1)  # keep the failed chunk's posts inside next run's Reddit window
        store = json.loads(self.tips.read_text())
        assert_contract(self, store)
        self.assertEqual(len(store["tips"]), 3)  # chunk 1: two posts; video call: one tip (both videos' yt_tip)
        queries = json.loads(self.creators_file.read_text())["queries"]
        self.assertEqual(queries["youtube:GTA 6 tips and tricks"]["sent"], 2)
        self.publish.assert_called_once()
        self.assertIn("Claude failed on 1 of 3 calls — rest saved", self.notes)
        self.assertTrue(any(l.startswith("claude chunk 2/2: ") and "failed" in l for l in self.logged), self.logged)

    def test_video_call_fails_videos_unseen_no_strike_text_saved(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1,
                                          "fail_counts": {"yt_aaaaaaaaaaa": {"n": 2, "first": NOW - 3600}}}))
        vids = [ytv("aaaaaaaaaaa", views=9000), ytv("bbbbbbbbbbb", views=10)]
        tips = json.dumps({"tips": [rd_tip(0)]})
        code = self.run_chunks([big_rd(0, 1000)], [tips, None], videos=vids, default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 2)
        state = self.state_json()
        self.assertEqual(set(state["seen"]), {"rd_000", "nw_gamespot tips"})  # both videos come back next run
        self.assertEqual(state["fail_counts"], {})  # transcribed fine: a Claude failure is no video strike
        self.assertEqual(state["last_run"], NOW)  # no Reddit post was lost, so the window moves on
        self.assertEqual(len(json.loads(self.tips.read_text())["tips"]), 1)
        self.assertFalse(self.creators_file.exists())  # Claude saw no video: no watchlist/query counts
        self.assertIn("Claude failed on 1 of 2 calls — rest saved", self.notes)
        self.assertTrue(any(l.startswith("claude video call 1/1: 2 videos, ") and "failed" in l
                            for l in self.logged), self.logged)

    def test_one_line_per_call_with_counts(self):
        vids = [ytv("aaaaaaaaaaa", views=9000), ytv("bbbbbbbbbbb", views=10)]

        def per_item(payload):
            ids = [i["id"] for i in json.loads(payload_parts(payload)[1])]
            return json.dumps({"tips": [rd_tip(int(x[3:])) if x.startswith("rd_") else yt_tip(x[3:])
                                        for x in ids if x[:3] in ("rd_", "yt_")]})
        self.run_chunks([big_rd(0, 1000)], [per_item, per_item], videos=vids, default={"auto": ["en"]})
        text = [l for l in self.logged if l.startswith("claude chunk ")]
        video = [l for l in self.logged if l.startswith("claude video call ")]
        self.assertEqual(len(text), 1, self.logged)
        self.assertRegex(text[0], r"^claude chunk 1/1: 2 items, \d+k chars → 1 tips$")
        self.assertEqual(len(video), 1, self.logged)
        self.assertRegex(video[0], r"^claude video call 1/1: 2 videos, \d+k chars → 2 tips$")

    def test_all_calls_fail_with_videos_keeps_only_video_bookkeeping(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        code = self.run_chunks([big_rd(0, 1000)], [None, None], videos=[ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")],
                               default={"auto": ["en"]})
        self.assertEqual(code, 1)
        self.assertEqual(len(self.payloads), 2)
        self.assertFalse(self.tips.exists())
        self.assertEqual(self.state_json(), {"seen": {}, "last_run": 1})
        self.publish.assert_not_called()
        self.assertEqual(self.notes, ["Claude failed — nothing saved, will retry next run"])

    def test_all_chunks_fail_is_the_old_failure(self):
        self.tips.parent.mkdir()
        self.tips.write_text('{"updated": "2026-11-01T00:00:00Z", "tips": []}\n')
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        before_tips, before_state = self.tips.read_bytes(), self.state.read_bytes()
        code = self.run_chunks([big_rd(n, 16_000) for n in range(4)], [None, "garbage"])
        self.assertEqual(len(self.payloads), 2)
        self.assertEqual(code, 1)
        self.assertEqual(self.tips.read_bytes(), before_tips)
        self.assertEqual(self.state.read_bytes(), before_state)
        self.publish.assert_not_called()
        self.assertEqual(self.notes, ["Claude failed — nothing saved, will retry next run"])

    def test_beyond_8_text_chunks_not_seen(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        code = self.run_chunks([big_rd(n, 16_000) for n in range(20)], ['{"tips": []}'] * 8)
        self.assertFalse(code)
        self.assertEqual(len(self.payloads), 8)
        sent = {x for n in range(8) for x in self.sent_ids(n)}
        seen = set(self.state_json()["seen"])
        self.assertEqual(seen, sent)
        self.assertFalse({f"rd_{n:03d}" for n in range(16, 20)} & seen)
        self.assertIn("claude: 4 items over 8 text chunks not sent; they stay unseen", self.logged)

    def test_over_36_videos_cut_by_triage_rank_before_any_download(self):
        # 12 video calls x 3 videos = 36 per run: the lowest-ranked rest is deferred (not seen, no strike, no fetch)
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        vids = [ytv(f"long{n:07d}", views=10_000 - n) for n in range(40)]
        real_triage, picked, fetched = video_triage.triage, [], []

        def triage(*a, **k):
            r = real_triage(*a, **k)
            picked.extend(i["id"] for i in r.selected)
            return r

        def transcribe(selected, state, no_llm, now, curated=frozenset()):  # done in another order than triage's (IG first, then YT)
            fetched.extend(i["id"] for i in selected)
            return [{**i, "transcript": "spoken tip"} for i in reversed(selected)], [], None
        with mock.patch.dict(video_triage.CAPS, {"youtube": 40}), \
                mock.patch.object(gta6_tips.video_triage, "triage", side_effect=triage), \
                mock.patch.object(gta6_tips, "transcribe_videos", side_effect=transcribe):
            code = self.run_chunks([], ['{"tips": []}'] * 13, videos=vids)
        self.assertFalse(code)
        self.assertEqual(len(picked), 40)
        self.assertEqual(fetched, picked[:36])  # the 4 lowest-ranked are never downloaded
        self.assertEqual(len(self.payloads), 13)  # 1 text chunk (the news item) + 12 video calls
        self.assertEqual(self.sent_ids(0), ["nw_gamespot tips"])
        video_ids = [x for n in range(1, 13) for x in self.sent_ids(n)]
        self.assertTrue(all(len(self.sent_ids(n)) <= 3 for n in range(1, 13)))
        self.assertEqual(sorted(video_ids), sorted(picked[:36]))
        state = self.state_json()
        self.assertTrue(set(picked[:36]) <= set(state["seen"]))
        self.assertFalse(set(picked[36:]) & set(state["seen"]))
        self.assertFalse(set(picked[36:]) & set(state["fail_counts"]))
        self.assertIn("videos: 4 over the 36 per-run send limit deferred to a later run", self.logged)
        self.assertFalse(any(l.startswith("claude: ") and "not sent" in l for l in self.logged), self.logged)

    def test_long_videos_trimmed_so_36_always_fit_in_rank_order(self):
        # a transcribed video is never left over (it would be re-downloaded every run): each is trimmed to
        # VIDEO_CHARS / 3 of JSON, so 36 always fit in 12 calls; calls follow triage rank, not transcribe order
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1}))
        vids = [ytv(f"long{n:07d}", views=10_000 - n) for n in range(36)]
        real_triage, picked = video_triage.triage, []

        def triage(*a, **k):
            r = real_triage(*a, **k)
            picked.extend(i["id"] for i in r.selected)
            return r

        def transcribe(selected, state, no_llm, now, curated=frozenset()):  # quotes double in JSON: 40k chars → 80k on the wire
            return [{**i, "transcript": '"' * 40_000} for i in reversed(selected)], [], None
        with mock.patch.dict(video_triage.CAPS, {"youtube": 36}), \
                mock.patch.object(gta6_tips.video_triage, "triage", side_effect=triage), \
                mock.patch.object(gta6_tips, "transcribe_videos", side_effect=transcribe):
            code = self.run_chunks([], ['{"tips": []}'] * 13, videos=vids)
        self.assertFalse(code)
        self.assertEqual(len(picked), 36)
        self.assertEqual(len(self.payloads), 13)  # news chunk + 12 video calls
        sent = [json.loads(payload_parts(p)[1]) for p in self.payloads[1:]]
        for payload, call in zip(self.payloads[1:], sent):
            self.assertEqual(len(call), 3)
            self.assertLessEqual(len(payload_parts(payload)[1]), 90_000)
            for i in call:
                self.assertLessEqual(wire_len([i]), 30_000)
                self.assertGreater(len(i["transcript"]), 10_000)  # trimmed, not emptied
        self.assertEqual([i["id"] for i in sent[0]], [picked[0], picked[12], picked[24]])  # rank spread
        self.assertTrue(set(picked) <= set(self.state_json()["seen"]))
        self.assertFalse(any("not sent" in l for l in self.logged), self.logged)

    def test_fit_video_trims_only_the_transcript_and_only_when_needed(self):
        short = {**ytv("aaaaaaaaaaa"), "transcript": "spoken tip"}
        self.assertIs(gta6_tips.fit_video(short), short)
        big = {**ytv("bbbbbbbbbbb"), "transcript": "\\" * 30_000}
        fit = gta6_tips.fit_video(big)
        self.assertLessEqual(wire_len([fit]), 30_000)
        self.assertGreater(wire_len([fit]), 29_900)  # cut no more than needed
        self.assertEqual({k: v for k, v in fit.items() if k != "transcript"},
                         {k: v for k, v in big.items() if k != "transcript"})
        self.assertTrue(big["transcript"].startswith(fit["transcript"]))
        self.assertEqual(len(big["transcript"]), 30_000)  # input not mutated

    def test_no_llm_logs_the_chunk_plan_and_sends_nothing(self):
        self.run_chunks([big_rd(n, 16_000) for n in range(4)], [], argv=("gta6_tips.py", "--no-llm"))
        self.assertEqual(self.payloads, [])
        self.assertTrue(any(l.startswith("--no-llm:") and "2 text chunks + 0 video calls" in l for l in self.logged),
                        self.logged)


class PlatformOutageTest(VideoBase):
    """C16: when every attempt on a platform failed, no strikes (an outage, e.g. YouTube 429)."""

    def test_all_youtube_failed_adds_no_strikes_and_says_so(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1,
                                          "fail_counts": {"yt_aaaaaaaaaaa": {"n": 2, "first": NOW - 3600}}}))
        self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")], default={"fail": True})
        state = self.state_json()
        self.assertEqual(state["fail_counts"], {"yt_aaaaaaaaaaa": {"n": 2, "first": NOW - 3600}})  # no 3rd strike
        self.assertFalse({"yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"} & set(state["seen"]))
        self.assertIn("youtube: all 2 video attempts failed (outage?); no strikes added", self.logged)
        self.assertEqual(self.notes[0], "Video transcripts: all 2 failed — see run.log")

    def test_partial_youtube_failure_still_strikes(self):
        self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")],
                    fake=FakeYt({"bbbbbbbbbbb": {"fail": True}}, default={"auto": ["en"]}))
        self.assertEqual(self.state_json()["fail_counts"], {"yt_bbbbbbbbbbb": {"n": 1, "first": NOW}})
        self.assertFalse(any("no strikes added" in l for l in self.logged))

    def test_skipped_video_proves_youtube_was_up(self):
        # yt-dlp answered for the long one (no captions, too long → skipped): the other failure is the video's own
        self.run_yt([ytv("longlonglon", duration=None), ytv("bbbbbbbbbbb")],
                    fake=FakeYt({"longlonglon": {"duration": 3600}, "bbbbbbbbbbb": {"fail": True}}))
        self.assertEqual(self.state_json()["fail_counts"], {"yt_bbbbbbbbbbb": {"n": 1, "first": NOW}})


class FinalCheckFixesTest(VideoBase):
    """C17 triage crash isolated, C18 tip sources limited to the chunk's item urls, C19 state before creators."""

    def test_triage_crash_defers_videos_and_run_continues(self):
        self.state.write_text(json.dumps({"seen": {}, "last_run": 1,
                                          "fail_counts": {"yt_aaaaaaaaaaa": {"n": 2, "first": NOW - 3600}}}))
        with mock.patch.object(gta6_tips.video_triage, "triage", side_effect=OverflowError("cannot convert inf")):
            code, rc = self.run_yt([ytv("aaaaaaaaaaa"), ytv("bbbbbbbbbbb")], REPLY, default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertEqual(self.fake.calls, [])  # nothing downloaded or captioned
        self.assertEqual(set(self.sent(rc)), {"rd_aaa", "nw_gamespot tips"})
        state = self.state_json()
        self.assertEqual(set(state["seen"]), {"rd_aaa", "nw_gamespot tips"})  # videos deferred, not seen
        self.assertEqual(state["fail_counts"], {"yt_aaaaaaaaaaa": {"n": 2, "first": NOW - 3600}})  # no strikes
        self.assertTrue(any("video triage failed" in l and "cannot convert inf" in l and "2 videos deferred" in l
                            for l in self.logged), self.logged)
        self.publish.assert_called_once()
        self.assertEqual(len(json.loads(self.tips.read_text())["tips"]), 2)
        self.assertIn("Video triage failed — no videos this run, see run.log", self.notes)

    def test_triage_crash_with_nothing_else_new_still_saves_and_publishes(self):
        with mock.patch.object(gta6_tips, "reddit", return_value=([], False)), \
                mock.patch.object(gta6_tips, "news", return_value=[]), \
                mock.patch.object(gta6_tips.video_triage, "triage", side_effect=ValueError("nan")):
            code, rc = self.run_yt([ytv("aaaaaaaaaaa")])
        self.assertFalse(code)
        rc.assert_not_called()
        self.assertEqual(self.state_json()["seen"], {})
        self.publish.assert_called_once()

    def test_non_finite_metadata_runs_end_to_end(self):
        self.keep = ["yt_aaaaaaaaaaa", "yt_bbbbbbbbbbb"]
        code, rc = self.run_yt([ytv("aaaaaaaaaaa", duration=float("inf"), views=float("nan")),
                                ytv("bbbbbbbbbbb", duration=float("nan"))],
                               json.dumps({"tips": [yt_tip("aaaaaaaaaaa")]}), default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertIn("yt_aaaaaaaaaaa", self.sent(rc))
        self.assertIn("yt_aaaaaaaaaaa", self.state_json()["seen"])

    def tip(self, title, *urls, same_as=None):
        return {"title": title, "body": "Do the thing.", "category": "advice", "spoiler": False, "hint": None,
                "unverified": False, "steps": None, "same_as": same_as,
                "sources": [{"name": "src", "url": u} for u in urls]}

    def test_sources_not_in_the_chunk_are_dropped(self):
        reply = json.dumps({"tips": [
            # equal after scheme / www / trailing slash normalization → kept as Claude gave it
            self.tip("Variant of the reddit url", "http://reddit.com/comments/aaa/"),
            self.tip("Variant of the gamespot url", "https://gamespot.com/articles/gta-6-tips"),
            # a promo link from a caption next to a real one → only the real one is kept
            self.tip("Mixed promo and real", "https://linktr.ee/promo", "https://www.reddit.com/comments/aaa"),
            # only promo / look-alike links → the tip is dropped
            self.tip("Only a promo link", "https://bit.ly/free-money"),
            self.tip("Look-alike path", "https://www.reddit.com/comments/aaab", "https://www.reddit.com/comments/AAA"),
        ]})
        code, _ = self.run_yt([], reply)
        self.assertFalse(code)
        by = {t["title"]: t for t in json.loads(self.tips.read_text())["tips"]}
        self.assertEqual(sorted(by), ["Mixed promo and real", "Variant of the gamespot url", "Variant of the reddit url"])
        # stored as the item's own url, not Claude's variant (no http downgrade, no duplicate of the same page)
        self.assertEqual([s["url"] for s in by["Variant of the reddit url"]["sources"]], ["https://www.reddit.com/comments/aaa"])
        self.assertEqual([s["url"] for s in by["Variant of the gamespot url"]["sources"]],
                         ["https://www.gamespot.com/articles/gta-6-tips/"])
        self.assertEqual([s["url"] for s in by["Mixed promo and real"]["sources"]], ["https://www.reddit.com/comments/aaa"])
        self.assertTrue(any("dropped 4 tip sources not in the data" in l and "2 tips left with none" in l
                            for l in self.logged), self.logged)

    def test_url_from_another_chunk_is_dropped(self):
        items = [big_rd(n, 16_000) for n in range(4)]  # several chunks
        self.fake, payloads, foreign = FakeYt(), [], []

        def reply(payload, *a, **k):
            payloads.append(payload)
            ids = [i["id"] for i in json.loads(payload_parts(payload)[1])]
            if "rd_000" in ids:  # cites its own item and an item that is in a different chunk
                foreign.extend(n for n in range(4) if f"rd_{n:03d}" not in ids)
                return json.dumps({"tips": [self.tip("Own and foreign", "https://www.reddit.com/comments/0",
                                                     f"https://www.reddit.com/comments/{foreign[0]}")]})
            return '{"tips": []}'

        with mock.patch.object(gta6_tips, "reddit", return_value=(items, False)), \
                mock.patch.object(gta6_tips, "youtube", return_value=[]), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=reply), mock.patch("builtins.print"):
            self.assertFalse(gta6_tips.main())
        self.assertGreater(len(payloads), 1)
        self.assertTrue(foreign)  # rd_000's chunk did not hold every item
        (tip,) = json.loads(self.tips.read_text())["tips"]
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/0"])

    def test_same_as_tip_may_recite_its_existing_sources(self):
        self.run_main(REPLY)
        self.state.unlink()
        tid = tips_store.make_id("Rob low-security shops first")
        reply = json.dumps({"tips": [
            self.tip("Shops with no guards", "https://www.gamespot.com/articles/gta-6-tips/",
                     "https://www.reddit.com/comments/aaa", "https://promo.example/x", same_as=tid),
            self.tip("Different tip", "https://www.reddit.com/comments/zzz", same_as=tid)]})
        with mock.patch.object(gta6_tips, "news", return_value=[]):  # gamespot item not in this run
            code, _ = self.run_main(reply)
        self.assertFalse(code)
        (tip,) = [t for t in json.loads(self.tips.read_text())["tips"] if t["id"] == tid]
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/aaa"])
        # the gamespot url was neither in this run's data nor on the same_as tip → not added
        self.assertEqual(len(json.loads(self.tips.read_text())["tips"]), 2)

    def test_existing_source_of_same_as_tip_is_allowed(self):
        self.run_main(REPLY)
        self.state.unlink()
        tid = tips_store.make_id("Rob low-security shops first")
        reply = json.dumps({"tips": [self.tip("Shops", "http://reddit.com/comments/aaa/", same_as=tid)]})
        with mock.patch.object(gta6_tips, "reddit", return_value=([], False)):  # rd_aaa not in this run's data
            code, _ = self.run_main(reply)
        self.assertFalse(code)
        self.assertFalse(any("dropped" in l for l in self.logged), self.logged)
        (tip,) = [t for t in json.loads(self.tips.read_text())["tips"] if t["id"] == tid]
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://www.reddit.com/comments/aaa"])  # one, as stored

    def test_state_written_before_creators(self):
        self.keep = ["yt_aaaaaaaaaaa"]
        at_save = []
        real_save = creators.save

        def save(path, data):
            at_save.append(json.loads(self.state.read_text()) if self.state.exists() else None)
            real_save(path, data)

        with mock.patch.object(gta6_tips.creators, "save", side_effect=save):
            code, _ = self.run_yt([ytv("aaaaaaaaaaa")], json.dumps({"tips": [yt_tip("aaaaaaaaaaa")]}),
                                  default={"auto": ["en"]})
        self.assertFalse(code)
        self.assertEqual(len(at_save), 1)
        self.assertIsNotNone(at_save[0], "creators.json saved before state.json")
        self.assertIn("yt_aaaaaaaaaaa", at_save[0]["seen"])
        self.assertTrue(self.creators_file.exists())


class OwnSourcesTest(unittest.TestCase):
    """C18 unit level: url equality and what is counted as dropped."""

    def test_url_key_equal_forms(self):
        k = gta6_tips._url_key
        same = [("https://x.com/a/?id=1", "https://x.com/a?id=1"), ("https://x.com/a/#t", "http://www.X.com/a#t"),
                ("https://www.reddit.com/comments/aaa", " http://reddit.com/comments/aaa// ")]
        for a, b in same:
            self.assertEqual(k(a), k(b), (a, b))
        differ = [("https://x.com/a?id=1", "https://x.com/a?id=2"), ("https://x.com/a", "https://x.com/a#t"),
                  ("https://x.com/A", "https://x.com/a"), ("https://x.com/a", "https://u@x.com/a"),
                  ("https://x.com/a", "https://x.com:8443/a"), ("https://x.com/a", "https://x.com.evil.com/a"),
                  ("https://x.com/a", "ftp://x.com/a")]
        for a, b in differ:
            self.assertNotEqual(k(a), k(b), (a, b))
        for bad in (None, 3, "", "x.com/a", "https://x.com/a b", "https://x.com/a\nb", "https:///a"):
            self.assertIsNone(k(bad), bad)

    def tip(self, *urls, same_as=None, title="A tip"):
        return {"title": title, "body": "b.", "category": "advice", "spoiler": False, "same_as": same_as,
                "sources": [{"name": "n", "url": u} for u in urls]}

    def test_duplicates_and_malformed_are_not_counted_as_foreign(self):
        items = [{"url": "https://www.reddit.com/comments/aaa"}]
        tips, lost, gone = gta6_tips.own_sources(
            [self.tip("https://www.reddit.com/comments/aaa", "https://www.reddit.com/comments/aaa", "not a url",
                      "http://reddit.com/comments/aaa/")], items, {"tips": []})
        self.assertEqual((lost, gone), (0, 0))
        self.assertEqual(tips[0]["sources"], [{"name": "n", "url": "https://www.reddit.com/comments/aaa"}])

    def test_target_source_spelling_wins(self):
        store = {"tips": [{"id": "t-1", "sources": [{"name": "r", "url": "https://reddit.com/comments/aaa/"}]}]}
        tips, lost, _ = gta6_tips.own_sources([self.tip("https://www.reddit.com/comments/aaa", same_as="t-1")],
                                              [{"url": "https://www.reddit.com/comments/aaa"}], store)
        self.assertEqual(lost, 0)
        self.assertEqual([s["url"] for s in tips[0]["sources"]], ["https://reddit.com/comments/aaa/"])

    def test_prompt_asks_for_the_items_own_url(self):
        self.assertIn('"url" field of the DATA item', gta6_tips.PROMPT)


if __name__ == "__main__":
    unittest.main()
