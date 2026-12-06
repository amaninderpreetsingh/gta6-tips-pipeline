import json, os, shutil, tempfile, time, unittest
from pathlib import Path
from unittest import mock

import migrate_digests, tips_store
from tests.helpers import assert_contract

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "digests"


def src(name, url):
    return [{"name": name, "url": url}]


# Stubbed Claude replies, keyed by a line unique to each fixture digest.
REPLIES = {
    "# GTA 6 Tips — 2026-11-18 11:05": {"tips": [
        {"title": "Rob low-security shops first", "body": "Everything in the starting area except the bank is low security.",
         "category": "money", "spoiler": False, "hint": None, "unverified": False,
         "sources": src("GameSpot", "https://www.gamespot.com/articles/gta-6-tips-everything-i-wish-i-knew-before-i-started-playing/"),
         "same_as": None},
        {"title": "Airliners are flyable", "body": "You walk through the interior to reach the cockpit.",
         "category": "driving", "spoiler": False, "hint": None, "unverified": True,
         "sources": src("r/GTA6", "https://www.reddit.com/comments/1xzexp2"), "same_as": None},
        {"title": "Money glitch videos are unverified", "body": "The infinite money clips are likely fake.",
         "category": "glitches", "spoiler": False, "hint": None, "unverified": True, "sources": [], "same_as": None},
        {"title": "Gear Up gun shop ambush", "body": "Three gang members ambush Jason after he buys a longarm.",
         "category": "advice", "spoiler": True, "hint": "an early-game mission detail", "unverified": False,
         "sources": src("Beebom", "https://beebom.com/gta-6-gear-up-mission/"), "same_as": None},
    ]},
    "# GTA 6 Tips — 2026-11-18 11:12": {"tips": [
        {"title": "Grab the Macizo Cigar", "body": "After Pipework, pick up the cigar outside Mandy's house.",
         "category": "exploration", "spoiler": False, "hint": None, "unverified": False,
         "sources": src("Beebom", "https://beebom.com/gta-6-pipework-mandy-rent-mission/"), "same_as": None},
        {"title": "No gold medals", "body": "Missions have no Gold Medal objectives.", "category": "advice",
         "spoiler": False, "hint": None, "unverified": False,
         "sources": src("Beebom", "https://beebom.com/gta-6-pipework-mandy-rent-mission/"), "same_as": None},
        {"title": "Starting-area shops are easy", "body": "Low security shops are the best first jobs.",
         "category": "money", "spoiler": False, "hint": None, "unverified": False,
         "sources": src("Sportskeeda", "https://www.sportskeeda.com/gta/best-gta-6-early-game-tips-know"),
         "same_as": "t-a4e41651"},
        {"title": "Pipework mission plot", "body": "Mandy makes a move on Jason and he refuses.",
         "category": "advice", "spoiler": True, "hint": "a story mission's plot details", "unverified": False,
         "sources": src("Beebom", "https://beebom.com/gta-6-pipework-mandy-rent-mission/"), "same_as": None},
    ]},
}


def fake_claude(payload):
    for marker, reply in REPLIES.items():
        if marker in payload:
            return "```json\n" + json.dumps(reply) + "\n```"
    raise AssertionError("unexpected payload")


class MigrateTest(unittest.TestCase):
    def setUp(self):
        self._tz = os.environ.get("TZ")
        os.environ["TZ"] = "America/Los_Angeles"
        time.tzset()
        self.dir = tempfile.TemporaryDirectory()
        self.digests = Path(self.dir.name) / "digests"
        shutil.copytree(FIXTURES, self.digests)
        self.out = Path(self.dir.name) / "data" / "tips.json"
        self.log = []

    def tearDown(self):
        if self._tz is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = self._tz
        time.tzset()
        self.dir.cleanup()

    def migrate(self, **kw):
        with mock.patch("gta6_tips.run_claude", side_effect=fake_claude) as rc:
            res = migrate_digests.migrate(self.digests, self.out, log=self.log.append, **kw)
        return res, rc

    def test_digest_time_local_to_utc(self):
        self.assertEqual(migrate_digests.digest_time("2026-11-18_1106.md"), "2026-11-18T19:06:00Z")
        self.assertEqual(migrate_digests.digest_time("2026-07-01_0005.md"), "2026-07-01T07:05:00Z")  # PDT

    def test_migrates_both_fixture_digests(self):
        (added, updated, names), rc = self.migrate()
        self.assertEqual(names, ["2026-11-18_1106.md", "2026-11-18_1112.md"])
        self.assertEqual(rc.call_count, 2)
        # 1106: 3 valid (sourceless glitch dropped); 1112: 3 new + 1 same_as the shops tip.
        self.assertEqual((added, updated), (6, 1))
        store = json.loads(self.out.read_text())
        assert_contract(self, store)
        by_title = {t["title"]: t for t in store["tips"]}
        self.assertEqual(len(by_title), 6)
        self.assertNotIn("Money glitch videos are unverified", by_title)
        shops = by_title["Rob low-security shops first"]
        self.assertEqual(shops["id"], "t-a4e41651")
        self.assertEqual((shops["first_seen"], shops["last_seen"]), ("2026-11-18T19:06:00Z", "2026-11-18T19:12:00Z"))
        self.assertEqual(len(shops["sources"]), 2)
        self.assertEqual(by_title["Grab the Macizo Cigar"]["first_seen"], "2026-11-18T19:12:00Z")
        spoilers = {t["title"]: t["hint"] for t in store["tips"] if t["spoiler"]}
        self.assertEqual(spoilers, {"Gear Up gun shop ambush": "an early-game mission detail",
                                    "Pipework mission plot": "a story mission's plot details"})
        self.assertTrue(by_title["Airliners are flyable"]["unverified"])

    def test_payload_carries_digest_and_existing_ids(self):
        _, rc = self.migrate()
        first, second = (c.args[0] for c in rc.call_args_list)
        self.assertIn("Rob low-security shops first.** Check the map", first)
        self.assertIn('"spoiler": true', first)
        self.assertIn('["t-a4e41651", "Rob low-security shops first", "money"]', second)

    def test_idempotent(self):
        self.migrate()
        before = self.out.read_text()
        (added, updated, names), rc = self.migrate()
        self.assertEqual((added, updated, names), (0, 0, []))
        rc.assert_not_called()
        self.assertEqual(self.out.read_text(), before)

    def test_rerun_without_marker_still_adds_nothing(self):
        self.migrate()
        migrate_digests.done_path(self.out).unlink()
        (added, updated, _), _ = self.migrate()
        self.assertEqual((added, updated), (0, 0))
        self.assertEqual(len(tips_store.load(self.out)["tips"]), 6)

    def test_dry_run_writes_nothing(self):
        (added, _, _), _ = self.migrate(dry_run=True)
        self.assertEqual(added, 6)
        self.assertFalse(self.out.exists())
        self.assertFalse(migrate_digests.done_path(self.out).exists())

    def test_claude_failure_writes_nothing(self):
        with mock.patch("gta6_tips.run_claude", return_value=None):
            res = migrate_digests.migrate(self.digests, self.out, log=self.log.append)
        self.assertIsNone(res)
        self.assertFalse(self.out.exists())

    def test_all_invalid_reply_is_a_failure_not_migrated(self):
        drift = json.dumps({"tips": [{"title": "x", "body": "b", "category": "money",
                                      "sources": ["https://x.com"]}]})
        with mock.patch("gta6_tips.run_claude", return_value=drift):
            self.assertIsNone(migrate_digests.migrate(self.digests, self.out, log=self.log.append))
        self.assertFalse(self.out.exists())
        self.assertFalse(migrate_digests.done_path(self.out).exists())

    def test_failure_midway_keeps_finished_digests(self):
        def first_only(payload):
            return fake_claude(payload) if "2026-11-18 11:05" in payload else None
        with mock.patch("gta6_tips.run_claude", side_effect=first_only):
            self.assertIsNone(migrate_digests.migrate(self.digests, self.out, log=self.log.append))
        self.assertEqual(len(tips_store.load(self.out)["tips"]), 3)
        (added, updated, names), rc = self.migrate()  # retry only redoes the failed digest
        self.assertEqual(names, ["2026-11-18_1112.md"])
        self.assertEqual(rc.call_count, 1)
        self.assertEqual((added, updated), (3, 1))

    def test_exception_midway_keeps_finished_digests(self):
        def boom_on_second(payload):
            if "2026-11-18 11:12" in payload:
                raise KeyboardInterrupt
            return fake_claude(payload)
        with mock.patch("gta6_tips.run_claude", side_effect=boom_on_second):
            with self.assertRaises(KeyboardInterrupt):
                migrate_digests.migrate(self.digests, self.out, log=self.log.append)
        self.assertEqual(len(tips_store.load(self.out)["tips"]), 3)
        self.assertEqual(json.loads(migrate_digests.done_path(self.out).read_text()), ["2026-11-18_1106.md"])

    def test_cli(self):
        with mock.patch("gta6_tips.run_claude", side_effect=fake_claude), mock.patch("builtins.print") as pr:
            code = migrate_digests.main(["--digests", str(self.digests), "--out", str(self.out), "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("dry run: 2 digests, 6 tips added, 1 updated", pr.call_args_list[-1].args[0])
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
