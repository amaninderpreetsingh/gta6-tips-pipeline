import copy, json, os, tempfile, unittest
from pathlib import Path
from unittest import mock

import tips_store
from tests.helpers import assert_contract

T1 = "2026-11-18T11:12:00Z"
T2 = "2026-11-18T23:12:00Z"


def raw(title="Rob low-security shops first", **kw):
    tip = {"title": title, "body": "Check the map for each shop's take first.", "category": "money",
           "spoiler": False, "hint": None, "unverified": False,
           "sources": [{"name": "GameSpot", "url": "https://www.gamespot.com/a"}], "same_as": None}
    tip.update(kw)
    return tip


class IdTest(unittest.TestCase):
    def test_id_is_sha1_of_normalized_title(self):
        # printf 'rob low security shops first' | shasum → a4e41651...
        self.assertEqual(tips_store.make_id("Rob low-security shops first"), "t-a4e41651")

    def test_id_stable_across_case_punctuation_spacing(self):
        a = tips_store.make_id("Rob low-security shops first")
        for t in ("rob low security shops first", "  ROB  Low-Security shops first. ", "Rob low security, shops first!"):
            self.assertEqual(tips_store.make_id(t), a, t)
        self.assertNotEqual(tips_store.make_id("Rob high-security shops first"), a)


class CleanTest(unittest.TestCase):
    def test_valid_tip_kept_and_shaped(self):
        t = tips_store.clean_tip(raw(title="Use silencers.", hint="  "))
        self.assertEqual(t["title"], "Use silencers")
        self.assertFalse(t["spoiler"])
        self.assertIsNone(t["hint"])
        self.assertEqual(t["id"], tips_store.make_id("Use silencers"))

    def test_drops_invalid(self):
        bad = {
            "bad category": raw(category="fitness"),
            "missing category": raw(category=None),
            "empty body": raw(body="   "),
            "empty title": raw(title=" . "),
            "spoiler without hint": raw(spoiler=True, hint=""),
            "spoiler null hint": raw(spoiler=True, hint=None),
            "no sources": raw(sources=[]),
            "no http source": raw(sources=[{"name": "x", "url": "ftp://x.com/a"},
                                           {"name": "y", "url": "javascript:alert(1)"},
                                           {"name": "z", "url": "/relative"}]),
            "sources not a list of dicts": raw(sources=["https://x.com"]),
        }
        for why, tip in bad.items():
            self.assertIsNone(tips_store.clean_tip(tip), why)
        self.assertIsNone(tips_store.clean_tip("not a dict"))

    def test_spoiler_with_hint_kept(self):
        t = tips_store.clean_tip(raw(spoiler=True, hint="an early mission detail", category="advice"))
        self.assertTrue(t["spoiler"])
        self.assertEqual(t["hint"], "an early mission detail")

    def test_invalid_sources_dropped_valid_kept_and_deduped(self):
        t = tips_store.clean_tip(raw(sources=[{"name": "A", "url": "https://a.com/1"},
                                              {"name": "A again", "url": "https://a.com/1"},
                                              {"name": "bad", "url": "mailto:x@y.z"},
                                              {"url": "http://b.com/2"}]))
        self.assertEqual(t["sources"], [{"name": "A", "url": "https://a.com/1"},
                                        {"name": "b.com", "url": "http://b.com/2"}])

    def test_loose_spoiler_values_err_on_redacting(self):
        for v in ("true", "True", " yes ", 1, "1"):
            t = tips_store.clean_tip(raw(spoiler=v, hint="the ending", category="advice"))
            self.assertTrue(t["spoiler"], repr(v))
            self.assertEqual(t["hint"], "the ending")
        # A hint is only meant for spoilers: its presence alone redacts the tip.
        t = tips_store.clean_tip(raw(spoiler=False, hint="the ending"))
        self.assertTrue(t["spoiler"])
        # Placeholder hints on a non-spoiler mean "no hint".
        for h in ("null", "None", "N/A", "n/a", "-", "none."):
            t = tips_store.clean_tip(raw(spoiler=False, hint=h))
            self.assertFalse(t["spoiler"], h)
            self.assertIsNone(t["hint"], h)
        self.assertIsNone(tips_store.clean_tip(raw(spoiler=True, hint="N/A")))
        # Truthy spoiler without a hint is still dropped (spoiler rule).
        self.assertIsNone(tips_store.clean_tip(raw(spoiler="true", hint=None)))
        for v in (False, None, "false", 0):
            self.assertFalse(tips_store.clean_tip(raw(spoiler=v, hint=None))["spoiler"], repr(v))

    def test_source_url_must_be_one_token(self):
        self.assertIsNone(tips_store.clean_tip(raw(sources=[{"name": "x", "url": "https://x.com and more"}])))

    def test_category_case_insensitive(self):
        self.assertEqual(tips_store.clean_tip(raw(category="Settings"))["category"], "settings")


class StepsTest(unittest.TestCase):
    def steps(self, v):
        return tips_store.clean_tip(raw(steps=v))["steps"]

    def test_valid_steps_kept_in_order(self):
        self.assertEqual(self.steps(["Open the map", "Pick a shop"]), ["Open the map", "Pick a shop"])
        twelve = [f"Step {i}" for i in range(12)]
        self.assertEqual(self.steps(twelve), twelve)

    def test_whitespace_collapsed_and_blanks_dropped(self):
        self.assertEqual(self.steps(["  Open   the\nmap ", "", "   ", "Pick"]), ["Open the map", "Pick"])

    def test_long_step_truncated_to_300(self):
        out = self.steps(["a" * 400, "b"])
        self.assertEqual(out, ["a" * 300, "b"])

    def test_invalid_steps_become_null_tip_kept(self):
        for bad in (None, "do this then that", {"a": 1}, 5, [], ["only one"], ["one", " "],
                    [f"s{i}" for i in range(13)], ["ok", 3, None], [["a"], ["b"]]):
            t = tips_store.clean_tip(raw(steps=bad))
            self.assertIsNotNone(t, bad)
            self.assertIsNone(t["steps"], bad)

    def test_missing_steps_is_null(self):
        self.assertIsNone(tips_store.clean_tip(raw())["steps"])

    def test_merge_keeps_existing_steps(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=["A one", "B two"])], T1)
        store, _, updated = tips_store.merge(store, [raw(steps=["C three", "D four"],
                                             sources=[{"name": "x", "url": "https://x.com/1"}])], T2)
        self.assertEqual(store["tips"][0]["steps"], ["A one", "B two"])

    def test_merge_fills_null_steps(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        self.assertIsNone(store["tips"][0]["steps"])
        store, _, updated = tips_store.merge(store, [raw(steps=["C three", "D four"])], T2)
        self.assertEqual(store["tips"][0]["steps"], ["C three", "D four"])
        self.assertEqual(updated, 1)

    def test_merge_same_as_fills_and_keeps(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        tid = store["tips"][0]["id"]
        store, _, _ = tips_store.merge(store, [raw("Other title", same_as=tid, steps=["A one", "B two"])], T2)
        self.assertEqual(store["tips"][0]["steps"], ["A one", "B two"])
        store, _, _ = tips_store.merge(store, [raw("Third", same_as=tid, steps=["X x", "Y y"])], T2)
        self.assertEqual(store["tips"][0]["steps"], ["A one", "B two"])

    def test_merge_null_new_steps_does_not_erase(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=["A one", "B two"])], T1)
        store, _, _ = tips_store.merge(store, [raw(steps=None)], T2)
        self.assertEqual(store["tips"][0]["steps"], ["A one", "B two"])


SRC = {"name": "IGN Wiki", "url": "https://www.ign.com/wikis/gta6/car"}
STEPS = ["A one", "B two"]


class StepsSourceTest(unittest.TestCase):
    def src(self, **kw):
        return tips_store.clean_tip(raw(steps=STEPS, **kw), allow_steps_source=True)["steps_source"]

    def test_valid_source_kept_and_name_cleaned(self):
        self.assertEqual(self.src(steps_source=SRC), SRC)
        self.assertEqual(self.src(steps_source={"name": "  IGN \n Wiki ", "url": SRC["url"]}), SRC)
        self.assertEqual(self.src(steps_source={"url": "http://a.com/x"}), {"name": "a.com", "url": "http://a.com/x"})

    def test_invalid_source_becomes_null_steps_kept(self):
        for bad in (None, "https://x.com", [], 5, {}, {"name": "x"}, {"name": "x", "url": "javascript:alert(1)"},
                    {"name": "x", "url": "ftp://x.com/a"}, {"name": "x", "url": "https://a.com/a b"},
                    {"name": "x", "url": 7}):
            t = tips_store.clean_tip(raw(steps=STEPS, steps_source=bad), allow_steps_source=True)
            self.assertIsNone(t["steps_source"], bad)
            self.assertEqual(t["steps"], STEPS)

    def test_missing_source_is_null(self):
        self.assertIsNone(self.src())

    def test_dropped_when_steps_null(self):
        for steps in (None, ["only one"], "text"):
            t = tips_store.clean_tip(raw(steps=steps, steps_source=SRC), allow_steps_source=True)
            self.assertIsNone(t["steps"])
            self.assertIsNone(t["steps_source"])

    def test_merge_source_travels_with_filled_steps(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        store, _, updated = tips_store.merge(store, [raw(steps=STEPS, steps_source=SRC)], T2, allow_steps_source=True)
        self.assertEqual(store["tips"][0]["steps"], STEPS)
        self.assertEqual(store["tips"][0]["steps_source"], SRC)
        self.assertEqual(updated, 1)

    def test_merge_never_sets_source_without_filling_steps(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=STEPS)], T1)
        store, _, updated = tips_store.merge(store, [raw(steps=["C three", "D four"], steps_source=SRC)], T2, allow_steps_source=True)
        self.assertEqual(store["tips"][0]["steps"], STEPS)
        self.assertIsNone(store["tips"][0]["steps_source"])
        # the other direction: new tip carries steps+source, a later one cannot swap the source
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=STEPS, steps_source=SRC)], T1, allow_steps_source=True)
        other = {"name": "Other", "url": "https://o.com/z"}
        store, _, _ = tips_store.merge(store, [raw(steps=["C three", "D four"], steps_source=other)], T2, allow_steps_source=True)
        self.assertEqual(store["tips"][0]["steps_source"], SRC)

    def test_merge_null_new_steps_keeps_source(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=STEPS, steps_source=SRC)], T1, allow_steps_source=True)
        store, _, _ = tips_store.merge(store, [raw(steps=None, steps_source=SRC)], T2, allow_steps_source=True)
        self.assertEqual(store["tips"][0]["steps_source"], SRC)

    def test_merge_fill_with_unsourced_steps_leaves_source_null(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        store, _, _ = tips_store.merge(store, [raw(steps=STEPS)], T2)
        self.assertEqual(store["tips"][0]["steps"], STEPS)
        self.assertIsNone(store["tips"][0]["steps_source"])

    def test_extraction_ignores_raw_steps_source_by_default(self):
        promo = {"name": "Free GTA cash", "url": "https://scam.example/promo"}
        self.assertIsNone(tips_store.clean_tip(raw(steps=STEPS, steps_source=promo))["steps_source"])
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(steps=STEPS, steps_source=promo)], T1)
        self.assertEqual(store["tips"][0]["steps"], STEPS)
        self.assertIsNone(store["tips"][0]["steps_source"])
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        store, _, _ = tips_store.merge(store, [raw(steps=STEPS, steps_source=promo)], T2)
        self.assertIsNone(store["tips"][0]["steps_source"])

    def test_new_tip_has_enrich_tried_null(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        self.assertIn("enrich_tried", store["tips"][0])
        self.assertIsNone(store["tips"][0]["enrich_tried"])

    def test_merge_never_touches_enrich_tried(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        store["tips"][0]["enrich_tried"] = T1
        store, _, updated = tips_store.merge(store, [raw(steps=STEPS)], T2)
        self.assertEqual(store["tips"][0]["enrich_tried"], T1)


class StepsSourceCapsTest(unittest.TestCase):
    """S1 advisory: steps_source name ≤80 chars, url ≤500 chars, a real host."""

    def src(self, source):
        return tips_store.clean_tip(raw(steps=STEPS, steps_source=source), allow_steps_source=True)["steps_source"]

    def test_long_name_cut_to_80(self):
        got = self.src({"name": "N" * 200, "url": SRC["url"]})
        self.assertEqual(got, {"name": "N" * 80, "url": SRC["url"]})

    def test_url_over_500_chars_rejected(self):
        ok = "https://a.com/" + "x" * (500 - len("https://a.com/"))
        self.assertEqual(self.src({"name": "A", "url": ok}), {"name": "A", "url": ok})
        self.assertIsNone(self.src({"name": "A", "url": ok + "y"}))

    def test_odd_hosts_rejected(self):
        for url in ("https://@evil.com/x", "https://:80/x", "https://a b.com", "https://-/x", "https:///x",
                    "https://exa_mple.com/x", "https://[::1/x", "https://user:pw@a.com/x"):
            self.assertIsNone(self.src({"name": "A", "url": url}), url)

    def test_load_applies_caps(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        path = Path(d.name) / "tips.json"
        tip = {**tips_store.clean_tip(raw(steps=STEPS)), "first_seen": T1, "last_seen": T1}
        tip.pop("same_as")
        tip["steps_source"] = {"name": "A", "url": "https://a.com/" + "x" * 600}
        path.write_text(json.dumps({"updated": T1, "tips": [tip]}))
        self.assertIsNone(tips_store.load(path)["tips"][0]["steps_source"])


def stored(**kw):
    """A tip as it sits in the store (after merge)."""
    store, _, _ = tips_store.merge(tips_store.empty(), [raw(**kw)], T1)
    return store["tips"][0]


GUIDE = {"name": "IGN", "url": "https://www.ign.com/wikis/gta-6/fix-car"}
LONG_BODY = ("Call the mechanic from the phone's Contacts app to have your car delivered fixed. "
             "It costs $500 and only works after the first garage is unlocked, and the car shows up nearby.")


class ApplyEnrichmentTest(unittest.TestCase):
    """C9: an enrichment result replaces thinner steps/body and cites its page; never title/id/category/spoiler."""

    def res(self, **kw):
        out = {"body": None, "steps": ["Open the phone", "Pick Contacts", "Call the mechanic"],
               "spoiler": False, "source_name": GUIDE["name"], "source_url": GUIDE["url"]}
        out.update(kw)
        return out

    def test_fills_missing_steps_with_source_and_adds_cited_page(self):
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(), T2), (True, False))
        self.assertEqual(tip["steps"], ["Open the phone", "Pick Contacts", "Call the mechanic"])
        self.assertEqual(tip["steps_source"], GUIDE)
        self.assertEqual(tip["sources"], [{"name": "GameSpot", "url": "https://www.gamespot.com/a"}, GUIDE])
        self.assertEqual(tip["enrich_tried"], T2)

    def test_identity_fields_never_change(self):
        tip = stored()
        keep = {k: tip[k] for k in ("id", "title", "category", "spoiler", "hint", "unverified", "first_seen",
                                    "last_seen")}
        tips_store.apply_enrichment(tip, self.res(body=LONG_BODY, title="New title", category="combat",
                                                  id="t-00000000", hint="x", unverified=True), T2)
        self.assertEqual({k: tip[k] for k in keep}, keep)
        self.assertEqual(tip["body"], LONG_BODY)

    def test_longer_list_replaces_shorter_steps(self):
        tip = stored(steps=["Open phone", "Call"])
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(), T2), (True, False))
        self.assertEqual(len(tip["steps"]), 3)
        self.assertEqual(tip["steps_source"], GUIDE)

    def test_equal_or_shorter_list_keeps_existing_steps(self):
        for new in (["X one", "Y two", "Z three"], ["X one", "Y two"]):
            tip = stored(steps=["A one", "B two", "C three"])
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=new), T2), (False, False))
            self.assertEqual(tip["steps"], ["A one", "B two", "C three"])
            self.assertIsNone(tip["steps_source"])
            self.assertEqual(len(tip["sources"]), 1)  # nothing taken from the page → not cited
            self.assertEqual(tip["enrich_tried"], T2)

    def test_body_replaced_only_when_longer(self):
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=None, body=LONG_BODY), T2), (False, True))
        self.assertEqual(tip["body"], LONG_BODY)
        self.assertIsNone(tip["steps"])
        self.assertIsNone(tip["steps_source"])
        self.assertIn(GUIDE, tip["sources"])
        tip = stored(body=LONG_BODY)
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=None, body="Short."), T2), (False, False))
        self.assertEqual(tip["body"], LONG_BODY)

    def test_body_whitespace_collapsed_and_too_long_rejected(self):
        tip = stored()
        tips_store.apply_enrichment(tip, self.res(steps=None, body="  " + LONG_BODY.replace(" ", "\n  ") + " "), T2)
        self.assertEqual(tip["body"], LONG_BODY)
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=None, body="word " * 300), T2),
                         (False, False))
        self.assertEqual(tip["body"], raw()["body"])
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=None, body=["a long", "list"]), T2),
                         (False, False))

    def test_no_valid_source_applies_nothing(self):
        for bad in ({"source_url": None}, {"source_url": "javascript:alert(1)"}, {"source_url": "ftp://a.com/x"},
                    {"source_url": "https://a.com/" + "x" * 600}, {"source_url": "https://@evil/x"},
                    {"source_url": ["https://a.com"]}):
            tip = stored()
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(body=LONG_BODY, **bad), T2), (False, False),
                             bad)
            self.assertIsNone(tip["steps"])
            self.assertEqual(tip["body"], raw()["body"])
            self.assertEqual(len(tip["sources"]), 1)
            self.assertEqual(tip["enrich_tried"], T2)

    def test_bad_steps_rejected(self):
        for bad in ("Open the phone, call", {"a": 1}, ["only one"], [f"s{n}" for n in range(13)],
                    ["ok", "x" * 301], ["ok", 5], [None, None], ["Open the menu", "[click](https://evil.com)"],
                    ["Open the menu", "Go to https://evil.com"], ["**Open** the menu", "Pick it"]):
            tip = stored()
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=bad), T2), (False, False), bad)
            self.assertIsNone(tip["steps"])

    def test_steps_of_300_chars_and_12_items_accepted(self):
        tip = stored()
        steps = ["x" * 300] + [f"step {n}" for n in range(11)]
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=steps), T2), (True, False))
        self.assertEqual(tip["steps"], steps)

    def test_source_name_with_markup_rejects_the_whole_result(self):
        """C14: the cited name is held to the same no-link/no-markdown rule as steps and body."""
        for name in ("IGN https://evil.example/x", "www.evil.example", "[IGN](https://a.b)", "**IGN**", "`IGN`",
                     "# IGN", "a__b"):
            tip = stored()
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(body=LONG_BODY, source_name=name), T2),
                             (False, False), name)
            self.assertIsNone(tip["steps"], name)
            self.assertIsNone(tip["steps_source"], name)
            self.assertEqual(len(tip["sources"]), 1, name)  # the cited page never joined
            self.assertEqual(tip["enrich_tried"], T2)
        # a name stored in a file with markup is dropped too (steps_source null, steps kept)
        t = tips_store.clean_tip(raw(steps=STEPS, steps_source={"name": "**IGN**", "url": SRC["url"]}),
                                 allow_steps_source=True)
        self.assertIsNone(t["steps_source"])
        self.assertEqual(t["steps"], STEPS)

    def test_cited_page_deduped_and_name_capped(self):
        tip = stored(sources=[{"name": "IGN", "url": "https://ign.com/wikis/gta-6/fix-car/"}])
        tips_store.apply_enrichment(tip, self.res(), T2)
        self.assertEqual(len(tip["sources"]), 1)
        self.assertEqual(tip["steps_source"], GUIDE)
        tip = stored()
        tips_store.apply_enrichment(tip, self.res(source_name="N" * 120), T2)
        self.assertEqual(tip["steps_source"]["name"], "N" * 80)
        self.assertEqual(tip["sources"][-1], {"name": "N" * 80, "url": GUIDE["url"]})
        tip = stored()
        tips_store.apply_enrichment(tip, self.res(source_name=None), T2)
        self.assertEqual(tip["steps_source"]["name"], "ign.com")  # no www.: it would fail the markup check on reload
        reloaded = tips_store._normalize_tip(copy.deepcopy(tip))
        self.assertEqual(reloaded["steps_source"], tip["steps_source"])  # survives save + load
        tip = stored(sources=[{"name": "odd", "url": "https://[x/a"}])  # an odd stored url doesn't crash dedupe
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(), T2), (True, False))
        self.assertEqual([s["url"] for s in tip["sources"]], ["https://[x/a", GUIDE["url"]])

    def test_result_must_say_spoiler_false(self):
        """Web text is untrusted: only an explicit "spoiler": false lets anything through."""
        for flag in ({"spoiler": True}, {"spoiler": "yes"}, {"spoiler": None}, {"spoiler": 0}, {"spoiler": "maybe"}):
            tip = stored()
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(body=LONG_BODY, **flag), T2), (False, False),
                             flag)
            self.assertIsNone(tip["steps"])
            self.assertEqual(tip["body"], raw()["body"])
            self.assertFalse(tip["spoiler"])
            self.assertEqual(tip["enrich_tried"], T2)
        res = self.res(body=LONG_BODY)
        del res["spoiler"]
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, res, T2), (False, False))
        tip = stored()
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(spoiler="false"), T2), (True, False))

    def test_body_with_links_or_markdown_rejected(self):
        for bad in (LONG_BODY + " See https://ign.com/x", LONG_BODY + " See www.ign.com", "**Note:** " + LONG_BODY,
                    LONG_BODY + " see [here](x)", "# Heading " + LONG_BODY, LONG_BODY + " press `E`",
                    "__Tip__ " + LONG_BODY):
            tip = stored()
            self.assertEqual(tips_store.apply_enrichment(tip, self.res(steps=None, body=bad), T2), (False, False), bad)
            self.assertEqual(tip["body"], raw()["body"])

    def test_null_body_tip_does_not_crash(self):
        tip = stored()
        tip["body"] = None
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(body=LONG_BODY), T2), (True, True))
        self.assertEqual(tip["body"], LONG_BODY)

    def test_spoiler_tip_never_changed(self):
        tip = stored(spoiler=True, hint="a mid-game mission")
        self.assertEqual(tips_store.apply_enrichment(tip, self.res(body=LONG_BODY), T2), (False, False))
        self.assertIsNone(tip["steps"])
        self.assertEqual(tip["body"], raw()["body"])

    def test_no_result_only_marks_tried(self):
        for bad in (None, [], "x", {}, {"steps": None}):
            tip = stored()
            before = copy.deepcopy(tip)
            self.assertEqual(tips_store.apply_enrichment(tip, bad, T2), (False, False))
            self.assertEqual({**tip, "enrich_tried": None}, before)
            self.assertEqual(tip["enrich_tried"], T2)

    def test_result_still_meets_contract(self):
        tip = stored()
        tips_store.apply_enrichment(tip, self.res(body=LONG_BODY), T2)
        assert_contract(self, {"updated": T2, "tips": [tip]})


class OptionalKeysLoadTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "tips.json"
        self.old = {"id": "t-1", "title": "x", "body": "b", "category": "money", "spoiler": False, "hint": None,
                    "unverified": False, "steps": ["a b", "c d"], "sources": [{"name": "n", "url": "https://x.com"}],
                    "first_seen": T1, "last_seen": T1}

    def load(self, **extra):
        self.path.write_text(json.dumps({"updated": T1, "tips": [{**self.old, **extra}]}))
        return tips_store.load(self.path)["tips"][0]

    def test_old_file_gets_nulls_and_save_writes_keys(self):
        t = self.load()
        self.assertIsNone(t["steps_source"])
        self.assertIsNone(t["enrich_tried"])
        store = tips_store.load(self.path)
        tips_store.save(self.path, store, T2)
        saved = json.loads(self.path.read_text())["tips"][0]
        self.assertIn("steps_source", saved)
        self.assertIn("enrich_tried", saved)

    def test_values_roundtrip(self):
        t = self.load(steps_source=SRC, enrich_tried=T2)
        self.assertEqual(t["steps_source"], SRC)
        self.assertEqual(t["enrich_tried"], T2)

    def test_garbage_values_become_null(self):
        t = self.load(steps_source={"name": "x", "url": "javascript:1"}, enrich_tried=5)
        self.assertIsNone(t["steps_source"])
        self.assertIsNone(t["enrich_tried"])

    def test_steps_source_dropped_when_steps_null(self):
        t = self.load(steps=None, steps_source=SRC)
        self.assertIsNone(t["steps_source"])


class MergeTest(unittest.TestCase):
    def test_add_new_tips(self):
        store, added, updated = tips_store.merge(tips_store.empty(),
                                                 [raw(), raw("Use silencers", category="combat"),
                                                  raw(category="nope")], T1)
        self.assertEqual((added, updated), (2, 0))
        self.assertEqual(len(store["tips"]), 2)
        for t in store["tips"]:
            self.assertEqual((t["first_seen"], t["last_seen"]), (T1, T1))
        store["updated"] = T1
        assert_contract(self, store)

    def test_dedupe_via_same_as_unions_sources(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        tid = store["tips"][0]["id"]
        dup = raw("Low security stores are easiest", same_as=tid,
                  sources=[{"name": "GameSpot", "url": "https://www.gamespot.com/a"},
                           {"name": "r/GTA6", "url": "https://www.reddit.com/comments/abc"}])
        store, added, updated = tips_store.merge(store, [dup], T2)
        self.assertEqual((added, updated), (0, 1))
        self.assertEqual(len(store["tips"]), 1)
        t = store["tips"][0]
        self.assertEqual(t["title"], "Rob low-security shops first")
        self.assertEqual([s["url"] for s in t["sources"]],
                         ["https://www.gamespot.com/a", "https://www.reddit.com/comments/abc"])
        self.assertEqual((t["first_seen"], t["last_seen"]), (T1, T2))

    def test_dedupe_via_id_collision(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        dup = raw("rob low security shops first.", sources=[{"name": "IGN", "url": "https://ign.com/x"}])
        store, added, updated = tips_store.merge(store, [dup], T2)
        self.assertEqual((added, updated), (0, 1))
        self.assertEqual(len(store["tips"][0]["sources"]), 2)
        self.assertEqual(store["tips"][0]["last_seen"], T2)

    def test_same_as_unknown_id_falls_back_to_own_id(self):
        store, added, _ = tips_store.merge(tips_store.empty(), [raw(same_as="t-00000000")], T1)
        self.assertEqual(added, 1)
        self.assertEqual(store["tips"][0]["id"], "t-a4e41651")

    def test_remerge_identical_is_a_noop(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        before = copy.deepcopy(store)
        store, added, updated = tips_store.merge(store, [raw()], T1)
        self.assertEqual((added, updated), (0, 0))
        self.assertEqual(store, before)

    def test_older_timestamp_never_moves_last_seen_back(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T2)
        store, _, _ = tips_store.merge(store, [raw()], T1)
        t = store["tips"][0]
        self.assertEqual((t["first_seen"], t["last_seen"]), (T1, T2))

    def test_duplicate_flagged_spoiler_redacts_existing_tip(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(category="advice")], T1)
        tid = store["tips"][0]["id"]
        store, added, updated = tips_store.merge(
            store, [raw("Ending reveal", same_as=tid, spoiler=True, hint="how the story ends",
                        category="advice", sources=[{"name": "B", "url": "https://b.com/1"}])], T2)
        self.assertEqual((added, updated), (0, 1))
        t = store["tips"][0]
        self.assertTrue(t["spoiler"])
        self.assertEqual(t["hint"], "how the story ends")
        # A later non-spoiler duplicate never un-redacts it.
        store, _, _ = tips_store.merge(store, [raw(category="advice")], T2)
        self.assertTrue(store["tips"][0]["spoiler"])
        self.assertEqual(store["tips"][0]["hint"], "how the story ends")

    def test_non_list_sources_dropped_not_crash(self):
        for bad in (1, True, "https://x.com", {"url": "https://x.com"}):
            store, added, _ = tips_store.merge(tips_store.empty(), [raw(sources=bad), raw("Use silencers")], T1)
            self.assertEqual(added, 1, bad)
            self.assertEqual(store["tips"][0]["title"], "Use silencers")

    def test_duplicates_within_one_batch_add_once(self):
        store, added, updated = tips_store.merge(
            tips_store.empty(),
            [raw(), raw("Rob low security shops first", sources=[{"name": "B", "url": "https://b.com/1"}])], T1)
        self.assertEqual((added, updated), (1, 0))
        self.assertEqual(len(store["tips"][0]["sources"]), 2)


class LoadSaveTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "data" / "tips.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_load_missing_is_empty(self):
        self.assertEqual(tips_store.load(self.path), {"updated": None, "tips": []})

    def test_load_corrupt_raises(self):
        self.path.parent.mkdir()
        self.path.write_text("{not json")
        with self.assertRaises(ValueError):
            tips_store.load(self.path)
        self.path.write_text('{"tips": "nope"}')
        with self.assertRaises(ValueError):
            tips_store.load(self.path)
        # A tip missing contract keys (hand edit) is rejected up front, not a KeyError later.
        self.path.write_text('{"updated": null, "tips": [{"id": "t-1", "title": "x"}]}')
        with self.assertRaises(ValueError):
            tips_store.load(self.path)
        good = {"id": "t-1", "title": "x", "body": "b", "category": "money", "spoiler": False, "hint": None,
                "unverified": False, "sources": [{"name": "n", "url": "https://x.com"}],
                "first_seen": T1, "last_seen": T1}
        for bad_tips in ([dict(good, sources=[{"name": "n"}])], [good, good]):
            self.path.write_text(json.dumps({"updated": None, "tips": bad_tips}))
            with self.assertRaises(ValueError):
                tips_store.load(self.path)
        self.path.write_text(json.dumps({"updated": None, "tips": [good]}))
        self.assertEqual(len(tips_store.load(self.path)["tips"]), 1)

    def test_load_old_file_without_steps_gets_null_and_save_writes_key(self):
        self.path.parent.mkdir()
        old = {"id": "t-1", "title": "x", "body": "b", "category": "money", "spoiler": False, "hint": None,
               "unverified": False, "sources": [{"name": "n", "url": "https://x.com"}],
               "first_seen": T1, "last_seen": T1}
        self.path.write_text(json.dumps({"updated": T1, "tips": [old]}))
        store = tips_store.load(self.path)
        self.assertIsNone(store["tips"][0]["steps"])
        tips_store.save(self.path, store, T2)
        saved = json.loads(self.path.read_text())
        self.assertIn("steps", saved["tips"][0])
        self.assertIsNone(saved["tips"][0]["steps"])

    def test_save_roundtrip_sorted_newest_first(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        store, _, _ = tips_store.merge(store, [raw("Use silencers", category="combat")], T2)
        tips_store.save(self.path, store, T2)
        loaded = tips_store.load(self.path)
        self.assertEqual(loaded["updated"], T2)
        self.assertEqual([t["title"] for t in loaded["tips"]], ["Use silencers", "Rob low-security shops first"])
        assert_contract(self, loaded)

    def test_save_is_atomic(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        tips_store.save(self.path, store, T1)
        original = self.path.read_bytes()
        store, _, _ = tips_store.merge(store, [raw("Use silencers", category="combat")], T2)
        with mock.patch.object(tips_store.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                tips_store.save(self.path, store, T2)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(os.listdir(self.path.parent), ["tips.json"])  # temp file cleaned up

    def test_saved_file_is_json_with_contract_shape(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(spoiler=True, hint="a mission", category="advice")], T1)
        tips_store.save(self.path, store, T1)
        data = json.loads(self.path.read_text())
        assert_contract(self, data)



class UnverifiedClearsTest(unittest.TestCase):
    def setUp(self):
        self.store, _, _ = tips_store.merge(tips_store.empty(), [raw(unverified=True)], T1)
        self.tid = self.store["tips"][0]["id"]

    def test_confirmed_by_a_second_outlet_clears_unverified(self):
        dup = raw(same_as=self.tid, unverified=True,
                  sources=[{"name": "r/GTA6", "url": "https://www.reddit.com/comments/abc"}])
        store, added, updated = tips_store.merge(self.store, [dup], T2)
        t = store["tips"][0]
        self.assertFalse(t["unverified"])
        self.assertEqual((added, updated), (0, 1))
        store["updated"] = T2
        assert_contract(self, store)

    def test_more_links_from_the_same_outlet_do_not_confirm(self):
        dup = raw(same_as=self.tid, sources=[{"name": "gamespot", "url": "https://www.gamespot.com/b"}])
        store, _, _ = tips_store.merge(self.store, [dup], T2)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_re_seeing_the_same_link_does_not_confirm(self):
        store, _, updated = tips_store.merge(self.store, [raw(same_as=self.tid)], T2)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_a_new_tip_keeps_claudes_flag_even_with_two_outlets(self):
        # Two sites repeating a rumour in the same run is not confirmation over time.
        two = raw("Bigfoot roams the swamp", unverified=True,
                  sources=[{"name": "IGN", "url": "https://ign.com/x"},
                           {"name": "r/GTA6", "url": "https://www.reddit.com/comments/z"}])
        store, _, _ = tips_store.merge(tips_store.empty(), [two], T1)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_verified_tips_never_become_unverified(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw()], T1)
        tid = store["tips"][0]["id"]
        store, _, _ = tips_store.merge(store, [raw(same_as=tid, unverified=True,
                                                   sources=[{"name": "X", "url": "https://x.com/1"}])], T2)
        self.assertFalse(store["tips"][0]["unverified"])

    def test_same_subreddit_under_another_name_does_not_confirm(self):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(
            "Planes have working cockpits", unverified=True,
            sources=[{"name": "r/GTA6", "url": "https://www.reddit.com/r/GTA6/comments/aaa/x"}])], T1)
        tid = store["tips"][0]["id"]
        for name, url in [("Game8 via r/GTA6", "https://www.reddit.com/comments/bbb"),
                          ("Reddit", "https://old.reddit.com/r/gta6/comments/ccc/y"),
                          ("", "https://www.reddit.com/r/GTA6/comments/ddd/z")]:
            store, _, _ = tips_store.merge(store, [raw(same_as=tid, sources=[{"name": name, "url": url}])], T2)
            self.assertTrue(store["tips"][0]["unverified"], name or "(blank name)")

    def test_reddit_link_without_known_subreddit_never_confirms(self):
        # The live shape: arctic links are /comments/<id> with no subreddit in the URL.
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(
            "Planes have working cockpits", unverified=True,
            sources=[{"name": "r/GTA6", "url": "https://www.reddit.com/comments/1xzexp2"}])], T1)
        tid = store["tips"][0]["id"]
        for name in ["Reddit", "", "GTA subreddit"]:
            store, _, _ = tips_store.merge(store, [raw(same_as=tid, sources=[
                {"name": name, "url": f"https://www.reddit.com/comments/x{len(name)}"}])], T2)
            self.assertTrue(store["tips"][0]["unverified"], name or "(blank name)")
        # A real second outlet still confirms.
        store, _, _ = tips_store.merge(store, [raw(same_as=tid, sources=[
            {"name": "IGN", "url": "https://www.ign.com/z"}])], T2)
        self.assertFalse(store["tips"][0]["unverified"])

    def test_youtube_link_without_channel_never_confirms(self):
        dup = raw(same_as=self.tid, sources=[{"name": "", "url": "https://www.youtube.com/watch?v=9"}])
        store, _, _ = tips_store.merge(self.store, [dup], T2)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_same_site_under_another_name_does_not_confirm(self):
        dup = raw(same_as=self.tid, sources=[{"name": "", "url": "https://www.gamespot.com/c"}])
        store, _, _ = tips_store.merge(self.store, [dup], T2)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_already_paired_tip_needs_a_new_outlet(self):
        two = raw("Cheats exist, with conditions", unverified=True,
                  sources=[{"name": "r/GTA", "url": "https://www.reddit.com/r/GTA/comments/1"},
                           {"name": "gtacheat.codes", "url": "https://gtacheat.codes/a"}])
        store, _, _ = tips_store.merge(tips_store.empty(), [two], T1)
        tid = store["tips"][0]["id"]
        store, _, _ = tips_store.merge(store, [raw(same_as=tid, sources=[
            {"name": "r/GTA", "url": "https://www.reddit.com/r/GTA/comments/2"}])], T2)
        self.assertTrue(store["tips"][0]["unverified"])  # same outlet again
        store, _, _ = tips_store.merge(store, [raw(same_as=tid, sources=[
            {"name": "IGN", "url": "https://www.ign.com/b"}])], T2)
        self.assertFalse(store["tips"][0]["unverified"])  # a new outlet confirms

    def test_duplicates_within_one_run_do_not_confirm_each_other(self):
        a = raw("Bigfoot in the swamp", unverified=True, sources=[{"name": "IGN", "url": "https://ign.com/1"}])
        b = raw("Bigfoot in the swamp", unverified=True,
                sources=[{"name": "r/GTA6", "url": "https://www.reddit.com/r/GTA6/comments/2"}])
        store, _, _ = tips_store.merge(tips_store.empty(), [a, b], T1)
        self.assertTrue(store["tips"][0]["unverified"])

    def test_outlet_identity(self):
        o = tips_store.outlet
        self.assertEqual(o({"name": "x", "url": "https://www.reddit.com/r/GTA6/comments/1/t"}), "r/gta6")
        self.assertEqual(o({"name": "Game8 via r/GTA6", "url": "https://www.reddit.com/comments/1"}), "r/gta6")
        self.assertIsNone(o({"name": "Reddit", "url": "https://www.reddit.com/comments/1"}))
        self.assertEqual(o({"name": "GameSpot", "url": "https://www.gamespot.com/a"}), "gamespot.com")
        self.assertEqual(o({"name": "", "url": "https://m.gamespot.com/a"}), "gamespot.com")
        self.assertEqual(o({"name": "YouTube: Kafe", "url": "https://www.youtube.com/watch?v=1"}), "youtube:kafe")
        self.assertIsNone(o({"name": "YouTube", "url": "https://youtu.be/1"}))
        self.assertIsNone(o({"name": "www.youtube.com", "url": "https://www.youtube.com/watch?v=2"}))


class ChapterContractTest(unittest.TestCase):
    """Story progress: "chapter" (int 1-30 or null) and "missable" (bool, default false), optional in older files."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "tips.json"
        self.old = {"id": "t-00000001", "title": "x", "body": "b", "category": "money", "spoiler": False,
                    "hint": None, "unverified": False, "sources": [{"name": "n", "url": "https://x.com"}],
                    "first_seen": T1, "last_seen": T1}

    def load(self, **extra):
        self.path.write_text(json.dumps({"updated": T1, "tips": [{**self.old, **extra}]}))
        return tips_store.load(self.path)["tips"][0]

    def test_absent_keys_load_as_null_and_false_and_save_writes_them(self):
        t = self.load()
        self.assertIsNone(t["chapter"])
        self.assertIs(t["missable"], False)
        tips_store.save(self.path, tips_store.load(self.path), T2)
        saved = json.loads(self.path.read_text())
        self.assertEqual((saved["tips"][0]["chapter"], saved["tips"][0]["missable"]), (None, False))
        assert_contract(self, saved)

    def test_valid_values_roundtrip(self):
        for ch in (1, 7, 30):
            t = self.load(chapter=ch, missable=True)
            self.assertEqual((t["chapter"], t["missable"]), (ch, True))

    def test_bad_chapter_types_and_range_become_null(self):
        for bad in (0, 31, -1, 100, "3", "Chapter 3", 2.5, 3.0, True, False, [3], {"n": 3}):
            self.assertIsNone(self.load(chapter=bad)["chapter"], repr(bad))

    def test_non_bool_missable_becomes_false(self):
        for bad in ("true", "yes", 1, 0, None, [True], {"x": 1}):
            self.assertIs(self.load(missable=bad)["missable"], False, repr(bad))

    def test_load_and_normalize_store_agree(self):
        """site_render ships the bytes only when normalize_store(raw) == load(): the new keys keep that true."""
        raw_store = {"updated": T1, "tips": [{**self.old, "chapter": "9", "missable": 1}]}
        self.path.write_text(json.dumps(raw_store))
        self.assertEqual(tips_store.normalize_store(raw_store), tips_store.load(self.path))

    def test_clean_tip_validates_both(self):
        t = tips_store.clean_tip(raw(chapter=3, missable=True))
        self.assertEqual((t["chapter"], t["missable"]), (3, True))
        t = tips_store.clean_tip(raw())
        self.assertEqual((t["chapter"], t["missable"]), (None, False))
        for bad in (0, 31, "2", 1.5, True):
            self.assertIsNone(tips_store.clean_tip(raw(chapter=bad))["chapter"], repr(bad))
        for bad in ("true", 1, None):
            self.assertIs(tips_store.clean_tip(raw(missable=bad))["missable"], False, repr(bad))

    def test_new_tip_from_merge_keeps_its_tags(self):
        store, added, _ = tips_store.merge(tips_store.empty(), [raw(chapter=2, missable=True)], T1)
        self.assertEqual(added, 1)
        self.assertEqual((store["tips"][0]["chapter"], store["tips"][0]["missable"]), (2, True))
        store["updated"] = T1
        assert_contract(self, store)

    def merged(self, first, second):
        store, _, _ = tips_store.merge(tips_store.empty(), [raw(**first)], T1)
        tid = store["tips"][0]["id"]
        store, _, updated = tips_store.merge(store, [raw("Another wording", same_as=tid, **second)], T2)
        self.assertEqual(len(store["tips"]), 1)
        return store["tips"][0], updated

    def test_merge_keeps_an_existing_chapter(self):
        t, _ = self.merged({"chapter": 2}, {"chapter": 5})
        self.assertEqual(t["chapter"], 2)
        t, _ = self.merged({"chapter": 2}, {"chapter": None})
        self.assertEqual(t["chapter"], 2)

    def test_merge_fills_a_missing_chapter_and_counts_as_update(self):
        t, updated = self.merged({}, {"chapter": 4})
        self.assertEqual((t["chapter"], updated), (4, 1))

    def test_merge_missable_is_existing_or_new(self):
        for a, b, want in ((False, False, False), (True, False, True), (False, True, True), (True, True, True)):
            t, _ = self.merged({"missable": a}, {"missable": b})
            self.assertIs(t["missable"], want, (a, b))

    def test_enrichment_never_changes_chapter_or_missable(self):
        res = {"body": "A much longer plain body that is longer than the old one for sure.", "spoiler": False,
               "steps": ["Open the phone", "Call the mechanic"], "source_name": "IGN",
               "source_url": "https://www.ign.com/x", "chapter": 9, "missable": False}
        tip = self.load(chapter=3, missable=True)
        self.assertEqual(tips_store.apply_enrichment(tip, res, T2), (True, True))
        self.assertEqual((tip["chapter"], tip["missable"]), (3, True))
        tip = self.load()
        tips_store.apply_enrichment(tip, {**res, "chapter": 2, "missable": True}, T2)
        self.assertEqual((tip["chapter"], tip["missable"]), (None, False))


if __name__ == "__main__":
    unittest.main()
