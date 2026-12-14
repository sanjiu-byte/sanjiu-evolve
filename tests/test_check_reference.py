"""Synthetic acceptance cases for exact-reference work."""
import unittest
from scripts.check_reference import compare, load_unique


class ReferenceTest(unittest.TestCase):
    def setUp(self):
        self.rules = {
            "开关": {"source": "原文第 1 条", "expected": "关"},
            "测试": {"source": "原文第 2 条", "expected": "满分"},
        }
        self.actual = {
            "开关": {"actual": "关", "evidence": "原对象读回"},
            "测试": {"actual": "满分", "evidence": "测试报告"},
        }

    def test_direct_read_and_outcome(self):
        self.assertEqual(compare(self.rules, self.actual), [])

    def test_high_score_does_not_hide_setting_mismatch(self):
        self.actual["开关"]["actual"] = "开"
        self.assertEqual([k for k, _ in compare(self.rules, self.actual)], ["开关"])

    def test_missing_step(self):
        del self.actual["开关"]
        self.assertEqual(compare(self.rules, self.actual), [("开关", "未检查")])

    def test_observation_without_evidence(self):
        self.actual["开关"]["evidence"] = " "
        self.assertTrue(compare(self.rules, self.actual))

    def test_unresolved_or_approved_variation_is_not_exact(self):
        for flag in ["pending", "exception", "conflict"]:
            with self.subTest(flag=flag):
                observations = {**self.actual, "开关": {**self.actual["开关"], flag: "另行核实"}}
                self.assertTrue(compare(self.rules, observations))

    def test_no_empty_references_or_repeated_ids(self):
        with self.assertRaises(ValueError):
            compare({}, {})
        with self.assertRaises(ValueError):
            load_unique([("相同编号", 1), ("相同编号", 2)])

    def test_extra_check_cannot_replace_missing_original(self):
        self.actual["替代"] = self.actual.pop("开关")
        self.assertEqual(len(compare(self.rules, self.actual)), 2)
