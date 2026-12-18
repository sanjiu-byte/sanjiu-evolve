import unittest
from scripts.check_handoff import check


class Handoff(unittest.TestCase):
    def setUp(self):
        self.a = dict(id="a", source="u1", target="原稿")
        self.b = dict(id="b", source="u2", target="清单")
        self.done = dict(self.b, status="已交付", evidence="file2", verified_target="清单")
        self.canceled = dict(self.a, status="已取消", decision="u3", decision_by="user")

    def result(self, *items):
        return check(dict(project="演示", previous=[self.a], current=list(items)))

    def test_added_work_does_not_erase_previous_work(self):
        self.assertTrue(self.result(self.done)["issues"])
        self.assertTrue(self.result(self.canceled, self.done)["ready_to_close"])

    def test_pilot_is_not_live(self):
        old = dict(self.a, status="已交付", evidence="sample", verified_target="样板")
        self.assertTrue(self.result(old)["issues"])
        self.assertTrue(self.result(dict(old, target="样板"))["issues"])

    def test_pause_requires_explicit_decision_and_next_step(self):
        row = dict(self.canceled, status="暂停", next="等新稿")
        self.assertEqual(self.result(row)["pending"], ["a"])
        self.assertFalse(self.result(row)["ready_to_close"])
        self.assertTrue(self.result(dict(row, decision_by="assistant"))["issues"])

    def test_no_silent_or_circular_replacement(self):
        old = dict(self.canceled, status="被替代", by="b")
        self.assertTrue(self.result(old)["issues"])
        self.assertTrue(self.result(old, dict(old, **self.b, by="a"))["issues"])
        self.assertTrue(self.result(old, self.done)["ready_to_close"])

    def test_delivery_is_not_acceptance(self):
        self.assertTrue(self.result(self.canceled, dict(self.done, status="已验收"))["issues"])

    def test_duplicate_and_empty_inputs(self):
        with self.assertRaises(ValueError):
            self.result(self.done, self.done)
        with self.assertRaises(ValueError):
            check(dict(project="演示", previous=[], current=[]))
