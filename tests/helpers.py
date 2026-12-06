"""Shared test helpers: the data contract as an independent checker."""
import re

CONTRACT_KEYS = {"id", "title", "body", "category", "spoiler", "hint", "unverified", "steps", "steps_source",
                 "enrich_tried", "chapter", "missable", "sources", "first_seen", "last_seen"}
CATS = {"money", "combat", "driving", "exploration", "settings", "glitches", "advice"}
ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def assert_contract(tc, store):
    """Fails `tc` unless `store` matches the data contract in the spec."""
    tc.assertEqual(set(store), {"updated", "tips"})
    tc.assertRegex(store["updated"], ISO)
    ids = [t["id"] for t in store["tips"]]
    tc.assertEqual(len(ids), len(set(ids)), "duplicate ids")
    for t in store["tips"]:
        tc.assertEqual(set(t), CONTRACT_KEYS, t)
        tc.assertRegex(t["id"], r"^t-[0-9a-f]{8}$")
        tc.assertTrue(t["title"] and not t["title"].endswith("."))
        tc.assertTrue(t["body"])
        tc.assertIn(t["category"], CATS)
        tc.assertIsInstance(t["spoiler"], bool)
        tc.assertIsInstance(t["unverified"], bool)
        if t["spoiler"]:
            tc.assertTrue(t["hint"])
        else:
            tc.assertIsNone(t["hint"])
        if t["steps"] is not None:
            tc.assertIsInstance(t["steps"], list)
            tc.assertTrue(2 <= len(t["steps"]) <= 12, t["steps"])
            for step in t["steps"]:
                tc.assertIsInstance(step, str)
                tc.assertTrue(step and step == " ".join(step.split()) and len(step) <= 300, step)
        if t["steps"] is None:
            tc.assertIsNone(t["steps_source"])
        elif t["steps_source"] is not None:
            tc.assertEqual(set(t["steps_source"]), {"name", "url"})
            tc.assertTrue(t["steps_source"]["name"])
            tc.assertRegex(t["steps_source"]["url"], r"^https?://\S+$")
        if t["enrich_tried"] is not None:
            tc.assertRegex(t["enrich_tried"], ISO)
        tc.assertTrue(t["chapter"] is None or (type(t["chapter"]) is int and 1 <= t["chapter"] <= 30), t["chapter"])
        tc.assertIsInstance(t["missable"], bool)
        tc.assertGreaterEqual(len(t["sources"]), 1)
        urls = [s["url"] for s in t["sources"]]
        tc.assertEqual(len(urls), len(set(urls)))
        for s in t["sources"]:
            tc.assertEqual(set(s), {"name", "url"})
            tc.assertRegex(s["url"], r"^https?://")
        tc.assertRegex(t["first_seen"], ISO)
        tc.assertRegex(t["last_seen"], ISO)
        tc.assertLessEqual(t["first_seen"], t["last_seen"])
    firsts = [t["first_seen"] for t in store["tips"]]
    tc.assertEqual(firsts, sorted(firsts, reverse=True), "not sorted by first_seen desc")
