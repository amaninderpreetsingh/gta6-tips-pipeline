"""--tag-chapters: one-time story-progress tagging (chapter / missable) of the stored tips, claude stubbed."""
import json, sys, unittest
from unittest import mock

import gta6_tips, tips_store
from tests.helpers import assert_contract
from tests.test_pipeline import MainBase

STAMP = "2026-10-31T00:00:00Z"


def tip(n, text="Plain body with nothing about the story.", **kw):
    title = f"Stored tip number {n}"
    t = {"id": tips_store.make_id(title), "title": title, "body": text, "category": "advice",
         "spoiler": False, "hint": None, "unverified": False, "steps": None, "steps_source": None,
         "enrich_tried": None, "chapter": None, "missable": False,
         "sources": [{"name": "r/GTA6", "url": f"https://www.reddit.com/comments/c{n}"}],
         "first_seen": STAMP, "last_seen": STAMP}
    t.update(kw)
    return t


def sent(payload):
    """The tips one --tag-chapters call sent."""
    return json.loads(payload.split("TIPS:\n", 1)[1])


class TagChaptersTest(MainBase):
    def write_store(self, tips):
        tips_store.save(self.tips, {"updated": None, "tips": list(tips)}, STAMP)  # save sorts its list in place

    def stored(self):
        return {t["id"]: t for t in json.loads(self.tips.read_text())["tips"]}

    def run_tag(self, answer, *flags):
        """main() with --tag-chapters; `answer(tips_sent) → reply` stands in for claude. → (exit, payloads, log)."""
        payloads = []

        def claude(payload, *a, **kw):
            payloads.append(payload)
            return answer(sent(payload)) if callable(answer) else answer

        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--tag-chapters", *flags]), \
                mock.patch.object(gta6_tips, "run_claude", side_effect=claude) as rc, \
                mock.patch.object(gta6_tips, "log") as log:
            code = gta6_tips.main()
        self.rc = rc
        return code, payloads, [" ".join(map(str, c.args)) for c in log.call_args_list]

    def test_batches_of_40_with_only_id_title_body_steps_spoilers_included(self):
        tips = [tip(n) for n in range(85)]
        tips[3] = tip(3, spoiler=True, hint="a late mission detail", text="In Chapter 4 a character dies.")
        tips[5] = tip(5, steps=["Open the map", "Pick the garage"])
        self.write_store(tips)
        code, payloads, _ = self.run_tag('{"tags": []}')
        self.assertEqual(code, 0)
        self.assertEqual([len(sent(p)) for p in payloads], [40, 40, 5])
        every = [t for p in payloads for t in sent(p)]
        self.assertEqual(sorted(t["id"] for t in every), sorted(t["id"] for t in tips))
        for t in every:
            self.assertEqual(set(t), {"id", "title", "body", "steps"})
        by = {t["id"]: t for t in every}
        self.assertEqual(by[tips[3]["id"]]["body"], "In Chapter 4 a character dies.")  # spoiler tip sent for tagging
        self.assertEqual(by[tips[5]["id"]]["steps"], ["Open the map", "Pick the garage"])
        for p in payloads:  # the never-guess rule, same wording as the tips prompt
            flat = " ".join(p.split())
            self.assertIn("ONLY when the tip explicitly names a chapter", flat)
            self.assertIn("never guess", flat)
            self.assertIn('{"tags":[{"id":"t-...","chapter":null,"missable":false}]}', flat)
        # nothing scraped, no state written, one publish
        for scraper in (gta6_tips.reddit, gta6_tips.news, gta6_tips.youtube, gta6_tips.instagram.collect):
            scraper.assert_not_called()
        self.assertFalse(self.state.exists())
        self.publish.assert_called_once()

    def test_reply_sets_tags_others_unchanged(self):
        tips = [tip(0, "Buy the boat in Chapter 2."), tip(1, "The safehouse is gone after Chapter 3 ends."),
                tip(2), tip(3, "Chapter 5 opens the casino.", spoiler=True, hint="a mid-game reveal")]
        self.write_store(tips)
        before = self.stored()
        reply = {"tags": [{"id": tips[0]["id"], "chapter": 2, "missable": False},
                          {"id": tips[1]["id"], "chapter": 3, "missable": True},
                          {"id": tips[3]["id"], "chapter": 5, "missable": False}]}
        code, payloads, _ = self.run_tag("Sure:\n```json\n" + json.dumps(reply) + "\n```")
        self.assertEqual((code, len(payloads)), (0, 1))
        after = self.stored()
        want = {0: (2, False), 1: (3, True), 2: (None, False), 3: (5, False)}
        for n, tags in want.items():
            t = after[tips[n]["id"]]
            self.assertEqual((t["chapter"], t["missable"]), tags, n)
            self.assertEqual({k: v for k, v in t.items() if k not in ("chapter", "missable")},
                             {k: v for k, v in before[tips[n]["id"]].items() if k not in ("chapter", "missable")})
        self.assertEqual(after[tips[2]["id"]], before[tips[2]["id"]])
        assert_contract(self, json.loads(self.tips.read_text()))
        self.publish.assert_called_once()

    def test_ids_and_values_are_validated(self):
        self.write_store([tip(n, "Chapters 6, 7, 9 and 30 matter.") for n in range(41)])
        ids = list(self.stored())  # stored order = the batches' order

        def answer(batch):
            if len(batch) == 1:  # the second batch: ids[40]
                self.assertEqual(batch[0]["id"], ids[40])
                return json.dumps({"tags": [{"id": ids[40], "chapter": 7, "missable": True}]})
            return json.dumps({"tags": [
                "not an object", {"chapter": 3}, {"id": "t-ffffffff", "chapter": 3, "missable": True},
                {"id": ids[40], "chapter": 9, "missable": True},  # a real id, but not in this batch
                {"id": ids[0], "chapter": 0, "missable": "true"}, {"id": ids[1], "chapter": 31, "missable": 1},
                {"id": ids[2], "chapter": "3", "missable": None}, {"id": ids[3], "chapter": True},
                {"id": ids[4], "chapter": 2.5}, {"id": ids[5], "chapter": 3.0},
                {"id": ids[6], "chapter": 6, "missable": True}, {"id": ids[7], "chapter": None, "missable": True},
                {"id": ids[8], "chapter": 30}]})

        code, _, _ = self.run_tag(answer)
        self.assertEqual(code, 0)
        after = self.stored()
        got = {n: (after[ids[n]]["chapter"], after[ids[n]]["missable"]) for n in range(41)}
        want = {n: (None, False) for n in range(41)}
        want.update({6: (6, True), 7: (None, True), 8: (30, False), 40: (7, True)})
        self.assertEqual(got, want)
        self.assertEqual(len(after), 41)  # no tip invented for an unknown id
        assert_contract(self, json.loads(self.tips.read_text()))

    def test_a_chapter_the_tip_text_never_names_is_dropped(self):
        """No guessed chapters: Claude only sees the tip, so a chapter number the tip's text doesn't name is a guess."""
        cases = [  # (text, steps, chapter Claude returns, chapter kept)
            ("Go to the docks early for a free car.", None, 3, None),
            ("Ch. 3 unlocks the garage.", None, 3, 3),
            ("Plain body.", ["Finish chapter 4", "Visit the garage"], 4, 4),
            ("Gone once you leave the island.", None, 3, None),
            ("Finish Chapter 3 before buying the boat.", None, 7, None),
            ("Unlike earlier chapters, the shop is open.", None, 5, None),
            ("Works in chapters 2 and 3.", None, 2, 2),
            ("Open from Chapters 4-6.", None, 4, 4),
            ("Only after chapter 12.", None, 1, None),
            ("CHAPTER 10 opens the yard.", None, 10, 10),
            ("Chapter 3, 5 safes in the vault.", None, 5, None),  # a list only after "chapters"
            ("After chapter 2 and 3 more cars.", None, 3, None),
            ("Tune the radio to ch 5.", None, 5, None),  # "ch" alone needs a dot or a digit right after
            ("Ch.7 is where it starts.", None, 7, 7),
            ("Rewards from ch8 on.", None, 8, 8),
        ]
        tips = [tip(n, text, steps=steps) for n, (text, steps, _, _) in enumerate(cases)]
        tips.append(tip(len(cases), "Chapter 2 tip.", chapter=2))  # already set: its dropped guess changes nothing
        self.write_store(tips)
        reply = {"tags": [{"id": t["id"], "chapter": c[2], "missable": n == 3} for n, (t, c) in
                          enumerate(zip(tips, cases))] + [{"id": tips[-1]["id"], "chapter": 9}]}
        code, _, lines = self.run_tag(json.dumps(reply))
        self.assertEqual(code, 0)
        after = self.stored()
        self.assertEqual([after[t["id"]]["chapter"] for t in tips], [c[3] for c in cases] + [2])
        self.assertIs(after[tips[3]["id"]]["missable"], True)  # missable needs no chapter
        self.assertTrue(any("8 chapters dropped" in line for line in lines), lines)

    def test_odd_stored_steps_do_not_stop_the_run(self):
        tips = [tip(0, "Chapter 1 tip.", steps=[1, "Start chapter 2"]), tip(1, "Chapter 3 tip.")]
        self.write_store(tips)
        reply = {"tags": [{"id": tips[0]["id"], "chapter": 2}, {"id": tips[1]["id"], "chapter": 3}]}
        self.assertEqual(self.run_tag(json.dumps(reply))[0], 0)
        after = self.stored()
        self.assertEqual([after[t["id"]]["chapter"] for t in tips], [2, 3])

    def test_a_rerun_never_undoes_a_tag(self):
        """Same rule as merge: a chapter once set stays, missable once true stays."""
        tips = [tip(0, "Chapter 2 and later.", chapter=2), tip(1, "Lost after Chapter 1.", chapter=1, missable=True)]
        self.write_store(tips)
        reply = {"tags": [{"id": tips[0]["id"], "chapter": 4, "missable": False},
                          {"id": tips[1]["id"], "chapter": None, "missable": False}]}
        self.assertEqual(self.run_tag(json.dumps(reply))[0], 0)
        after = self.stored()
        self.assertEqual([(after[t["id"]]["chapter"], after[t["id"]]["missable"]) for t in tips],
                         [(2, False), (1, True)])

    def test_failed_batch_is_logged_and_skipped_exit_1(self):
        self.write_store([tip(n, "Chapter 1 tip.") for n in range(120)])
        first = []
        replies = iter([lambda b: first.append(b[0]["id"]) or json.dumps({"tags": [{"id": b[0]["id"], "chapter": 1}]}),
                        lambda b: None, lambda b: "no json here"])
        code, payloads, lines = self.run_tag(lambda batch: next(replies)(batch))
        self.assertEqual((code, len(payloads)), (1, 3))
        after = self.stored()
        self.assertEqual(sum(t["chapter"] is not None for t in after.values()), 1)
        self.assertEqual(after[first[0]]["chapter"], 1)
        for n in (2, 3):
            self.assertIn(f"tag chapters: batch {n}/3 failed; its tips are unchanged", lines)
        self.assertIn("tag chapters: batch 2/3: the claude call failed", lines)  # not a bad reply
        self.assertIn("tag chapters: batch 3/3: unparseable reply: no json here", lines)
        self.publish.assert_called_once()  # what was saved still goes out

    def test_all_tags_invalid_is_a_failure(self):
        self.write_store([tip(0, "Chapter 1.")])
        code, _, lines = self.run_tag(json.dumps({"tags": [{"id": "t-00000000", "chapter": 1}]}))
        self.assertEqual(code, 1)
        self.assertIn("tag chapters: batch 1/1 failed; its tips are unchanged", lines)

    def test_every_batch_failed_saves_and_publishes_nothing(self):
        self.write_store([tip(n) for n in range(45)])
        before = self.tips.read_text()
        code, payloads, lines = self.run_tag(None)
        self.assertEqual((code, len(payloads)), (1, 2))
        self.assertEqual(self.tips.read_text(), before)
        self.publish.assert_not_called()
        self.assertIn("tag chapters: every batch failed; nothing saved", lines)

    def test_summary_counts_existing_tags_when_nothing_saves(self):
        self.write_store([tip(0, "Chapter 2.", chapter=2, missable=True), tip(1)])
        lines = self.run_tag(None)[2]
        self.assertTrue(any(line.endswith("1 tips with a chapter, 1 missable") for line in lines), lines)

    def test_saved_after_each_batch(self):
        tips = [tip(n, "Chapter 1 tip.") for n in range(81)]
        self.write_store(tips)
        real_save, on_disk = tips_store.save, []

        def save(path, store, now):
            real_save(path, store, now)
            on_disk.append(sum(t["chapter"] == 1 for t in self.stored().values()))

        with mock.patch.object(tips_store, "save", side_effect=save):
            code, _, _ = self.run_tag(lambda batch: json.dumps({"tags": [{"id": t["id"], "chapter": 1}
                                                                          for t in batch]}))
        self.assertEqual((code, on_disk), (0, [40, 80, 81]))

    def test_crash_mid_way_keeps_saved_batches_and_fails(self):
        self.write_store([tip(n, "Chapter 1 tip.") for n in range(81)])
        real_save, calls = tips_store.save, []

        def save(path, store, now):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return real_save(path, store, now)

        with mock.patch.object(tips_store, "save", side_effect=save):
            code, payloads, lines = self.run_tag(lambda batch: json.dumps({"tags": [{"id": t["id"], "chapter": 1}
                                                                                    for t in batch]}))
        self.assertEqual((code, len(payloads)), (1, 2))
        # the summary counts what was saved (and goes out), not the unsaved second batch
        self.assertTrue(any(line.endswith("40 tips with a chapter, 0 missable") for line in lines), lines)
        self.assertEqual(sum(t["chapter"] == 1 for t in self.stored().values()), 40)
        self.publish.assert_called_once()

    def test_no_llm_prints_the_plan_and_writes_nothing(self):
        self.write_store([tip(n) for n in range(85)])
        before = self.tips.read_text()
        held = gta6_tips.run_lock()  # a dry run never waits for or takes the lock
        try:
            code, payloads, lines = self.run_tag('{"tags": []}', "--no-llm")
        finally:
            held.close()
        self.assertEqual((code, payloads), (0, []))
        self.assertEqual(self.tips.read_text(), before)
        self.publish.assert_not_called()
        self.assertIn("--no-llm: 85 tips would go to Claude in 3 batches of ≤40; nothing sent, tips.json unchanged",
                      lines)

    def test_held_lock_keeps_it_out(self):
        self.write_store([tip(0, "Chapter 1.")])
        before = self.tips.read_text()
        held = gta6_tips.run_lock()
        try:
            code, payloads, _ = self.run_tag('{"tags": []}')
        finally:
            held.close()
        self.assertEqual((code, payloads, self.tips.read_text()), (1, [], before))
        self.publish.assert_not_called()

    def test_runs_under_the_lock(self):
        self.write_store([tip(0, "Chapter 1.")])

        def answer(batch):
            self.assertIsNone(gta6_tips.run_lock())  # held by --tag-chapters while it calls claude
            return '{"tags": []}'

        self.assertEqual(self.run_tag(answer)[0], 0)
        lock = gta6_tips.run_lock()  # released afterwards
        self.assertIsNotNone(lock)
        lock.close()

    def test_unreadable_store_fails_without_publish(self):
        self.tips.parent.mkdir(parents=True, exist_ok=True)
        self.tips.write_text("{broken")
        code, payloads, _ = self.run_tag('{"tags": []}')
        self.assertEqual((code, payloads, self.tips.read_text()), (1, [], "{broken"))
        self.publish.assert_not_called()

    def test_publish_failure_exits_1(self):
        self.write_store([tip(0, "Chapter 1.")])
        self.publish.return_value = False
        self.assertEqual(self.run_tag('{"tags": []}')[0], 1)

    def test_not_combined_with_other_one_offs(self):
        with mock.patch.object(sys, "argv", ["gta6_tips.py", "--tag-chapters", "--enrich-backfill"]), \
                mock.patch("sys.stderr"), self.assertRaises(SystemExit):
            gta6_tips.main()


if __name__ == "__main__":
    unittest.main()
