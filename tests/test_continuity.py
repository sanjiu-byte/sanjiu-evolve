"""Fictional examples only, no personal evidence."""
from copy import deepcopy
import unittest

from scripts.continuity import assembly_status, candidates, check_wording, evaluate, pin, plan


class Continuity(unittest.TestCase):
    def setUp(self):
        self.sheet = {"slug": "demo", "revision": "rev1",
                      "sources": {"q": {"thread": "s", "id": "m", "sha256": "a"*64, "kind": "user"}},
                      "conditions": [{"id": "a", "scope": "本版", "text": "单页", "source": ["q"]},
                                     {"id": "b", "scope": "附录", "text": "有索引", "source": ["q"]}]}
        self.key = pin(self.sheet, self.sheet["conditions"][0])
        self.seen = {}
        self.history = []

    def decide(self, kind="accept"):
        n = len(self.history) + 1
        receipt = "r" + str(n)
        self.history.append(dict(seq=n, slug="demo", id="a", pin=self.key,
                                 receipt=receipt, choice=kind))
        self.seen[receipt] = dict(thread="w", id=receipt, sha256="b"*64,
                                  kind="user", choices={self.key: kind})

    def read(self, fresh=True):
        snapshot = deepcopy(self.sheet)
        output = evaluate(self.sheet, self.history, self.seen, fresh=fresh)
        self.assertEqual(snapshot, self.sheet)
        return output

    def test_original_words_against_selected_scope(self):
        self.sheet["sources"]["q"]["quote"] = "确定主文件只保留一页。"
        terms = {"a": {"ref": "q", "phrase": "只保留一页"}}
        self.assertEqual(check_wording(self.sheet, terms, "主文件改成两页。")["review"][0]["id"], "a")
        self.assertEqual(check_wording(self.sheet, terms, "主文件只保留一页。")["found"][0]["message"], "m")
        self.assertNotIn("active", check_wording(self.sheet, terms, "不能只保留一页。"))
        self.assertFalse(self.read()["active"])

    def test_reject_wrong_scope_or_rewritten_anchor(self):
        self.sheet["sources"]["q"]["quote"] = "主文件用一页。"
        for terms in ({"a": {"ref": "q", "phrase": "两页"}},
                      {"a": {"ref": "x", "phrase": "一页"}},
                      {"other": {"ref": "q", "phrase": "一页"}}, {}):
            with self.assertRaises(ValueError):
                check_wording(self.sheet, terms, "主文件用一页。")

    def test_default_is_pending(self):
        self.assertEqual(self.read()["pending"], ["a", "b"])

    def test_only_user_selected_row(self):
        self.decide()
        result = self.read()
        self.assertEqual(result["pending"], ["b"])
        self.assertEqual(result["active"], [dict(id="a", scope="本版", text="单页", receipt="r1")])

    def test_candidate_cannot_confirm_itself(self):
        self.sheet["conditions"][0]["state"] = "active"
        with self.assertRaises(ValueError):
            self.read()

    def test_repeated_assistant_advice_is_not_owner_evidence(self):
        self.sheet["sources"]["q"]["kind"] = "assistant"
        with self.assertRaises(ValueError):
            candidates(self.sheet)

    def test_reply_by_assistant_or_missing_proof_cannot_promote(self):
        self.decide()
        self.seen["r1"]["kind"] = "assistant"
        self.assertEqual(self.read()["check"], ["a"])
        self.seen.clear()
        self.assertFalse(self.read()["active"])

    def test_stale_revision_scope_or_original(self):
        self.decide()
        self.assertEqual(self.read(False)["check"], ["a"])
        original = deepcopy(self.sheet)
        for target, prop in [("row", "scope"), ("row", "text"), ("sheet", "revision"),
                             ("origin", "id"), ("origin", "thread"), ("origin", "sha256")]:
            self.sheet = deepcopy(original)
            now = {"row": self.sheet["conditions"][0], "sheet": self.sheet,
                   "origin": self.sheet["sources"]["q"]}[target]
            now[prop] += "2"
            self.assertEqual(self.read()["check"], ["a"])

    def test_mislabelled_receipt_is_not_consent(self):
        self.decide()
        self.seen["r1"]["id"] = "other"
        self.assertEqual(self.read()["check"], ["a"])

    def test_choice_must_match_checked_reply(self):
        self.decide("reject")
        self.history[0]["choice"] = "accept"
        self.assertEqual(self.read()["check"], ["a"])

    def test_no_reactivation_on_later_withdrawal_or_uncertainty(self):
        self.decide()
        for choice in ("reject", "once", "edit", "withdraw"):
            self.decide(choice)
            self.assertFalse(self.read()["active"])
            self.assertEqual(self.read()[choice], ["a"])
        self.seen.pop("r5")
        self.assertEqual(self.read()["check"], ["a"])

    def test_wrong_project_or_discontinuous_sequence(self):
        self.decide()
        self.history[0]["slug"] = "another"
        with self.assertRaises(ValueError):
            self.read()
        self.history[0].update(slug="demo", seq=2)
        with self.assertRaises(ValueError):
            self.read()

    def test_no_repeat_of_old_receipt(self):
        self.decide()
        self.decide("reject")
        self.history.append(dict(self.history[0], seq=3))
        with self.assertRaises(ValueError):
            self.read()

    def test_ambiguous_or_untraceable_candidate(self):
        row = self.sheet["conditions"][0]
        self.sheet["conditions"].append(row)
        with self.assertRaises(ValueError):
            self.read()
        self.sheet["conditions"].pop()
        row["source"] = ["missing"]
        with self.assertRaises(ValueError):
            self.read()


class Work(unittest.TestCase):
    def task(self, key, state="open", **other):
        return dict(id=key, owner="editor", target=key, source="q", state=state,
                    next="查正文", **other)

    def test_independent_work_continues_during_a_question(self):
        decision = self.task("a", "choose", question="同意移到附录吗？", assessment="正文需留结论")
        now = [decision, self.task("b", needs=["a"]), self.task("c"), self.task("d", "verify")]
        self.assertEqual(plan(now), dict(ready=["c"], choose=["a"], blocked=["b"],
                                         verify=["d"], pause=[], closed=[]))

    def test_pending_needs_a_real_question_field(self):
        with self.assertRaises(ValueError):
            plan([self.task("a", "choose", assessment="等对方确认")])

    def test_old_work_not_erased_by_later_messages(self):
        rows = [self.task("b", priority=2), self.task("a", priority=1)]
        self.assertEqual(plan(rows)["ready"], ["b", "a"])
        self.assertEqual(plan(rows[::-1]), plan(rows))

    def test_no_silent_cancellation_or_progress_as_delivery(self):
        for state in ("pause", "cancel", "done"):
            with self.assertRaises(ValueError):
                plan([self.task("a", state)])
        with self.assertRaises(ValueError):
            plan([self.task("a", "done", verified_target="b", evidence="out")])

    def test_pause_does_not_release_dependent_task(self):
        paused = self.task("a", "pause", decision_by="user", decision="m2")
        b = self.task("b", needs=["a"])
        self.assertEqual(plan([paused, b])["blocked"], ["b"])
        finished = self.task("a", "done", evidence="out", verified_target="a")
        self.assertEqual(plan([finished, b])["ready"], ["b"])

    def test_duplicate_owner_cycle_and_missing_task(self):
        a = self.task("a", needs=["b"])
        for entries in ([a], [a, a], [a, self.task("b", needs=["a"])]):
            with self.assertRaises(ValueError):
                plan(entries)


class SameDelivery(unittest.TestCase):
    def setUp(self):
        self.sheet = {
            "id": "brochure", "owner": "editor", "source": "request",
            "target": "brochure.pdf", "state": "done",
            "verified_target": "brochure.pdf", "evidence": "proof-6",
            "assembly": {"target": "brochure.pdf", "sha256": "a"*64,
                         "expected": [{"id": "title", "source": "m1", "revision": "r2"},
                                      {"id": "note", "source": "m4", "revision": "r1"}],
                         "checks": []}}
        a = self.sheet["assembly"]
        for item in a["expected"]:
            a["checks"].append(dict(item, sha256=a["sha256"], target=a["target"],
                                    evidence="checked-" + item["id"]))

    def test_complete_check_does_not_modify_history(self):
        before = deepcopy(self.sheet)
        self.assertEqual(plan([self.sheet])["closed"], ["brochure"])
        self.assertEqual(assembly_status(self.sheet)["matched"], ["title", "note"])
        self.assertEqual(before, self.sheet)

    def test_missing_check_keeps_dependent_open(self):
        self.sheet["assembly"]["checks"].pop()
        with self.assertRaises(ValueError):
            plan([self.sheet])
        self.sheet.update(state="verify", next="inspect page 2")
        child = dict(id="publish", source="s", owner="a", target="b",
                     state="open", needs=["brochure"], next="check link")
        independent = dict(child, id="index", needs=[])
        groups = plan([self.sheet, child, independent])
        self.assertEqual(groups["blocked"], ["publish"])
        self.assertEqual(groups["ready"], ["index"])
        self.assertEqual(groups["verify"], ["brochure"])
        self.assertEqual(assembly_status(self.sheet)["missing"], ["note"])

    def test_wrong_object_revision_reference_or_digest(self):
        for key, value in (("target", "preview"), ("revision", "old"),
                           ("source", "old-approval"), ("sha256", "b"*64)):
            with self.subTest(key=key):
                obj = deepcopy(self.sheet)
                obj["assembly"]["checks"][0][key] = value
                self.assertEqual(assembly_status(obj)["recheck"], ["title"])
                with self.assertRaises(ValueError):
                    plan([obj])

    def test_defective_inventory_fails_closed(self):
        for corrupt in ("empty", "duplicate", "unknown", "wrong", "bad_sha", "no_evidence"):
            with self.subTest(corrupt=corrupt):
                row = deepcopy(self.sheet)
                a = row["assembly"]
                if corrupt == "empty":
                    a["expected"].clear()
                if corrupt == "duplicate":
                    a["checks"].append(a["checks"][0])
                if corrupt == "unknown":
                    a["checks"][0]["id"] = "third"
                if corrupt == "wrong":
                    a["target"] = "other"
                if corrupt == "bad_sha":
                    a["sha256"] = "abc"
                if corrupt == "no_evidence":
                    a["checks"][0].pop("evidence")
                with self.assertRaises(ValueError):
                    plan([row])

    def test_long_chain_duplicate_edges_and_cycle(self):
        rows = [dict(id=str(n), owner="writer", source="s", target="x",
                     state="open", needs=[str(n-1)]*2 if n else [], next="read")
                for n in range(3000)]
        self.assertEqual(plan(rows)["ready"], ["0"])
        rows[0]["needs"] = ["2999"]
        with self.assertRaises(ValueError):
            plan(rows)
        rows[0]["needs"] = ["unknown"]
        with self.assertRaises(ValueError):
            plan(rows)


if __name__ == "__main__":
    unittest.main()
