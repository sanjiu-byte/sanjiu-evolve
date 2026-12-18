import json
import subprocess
import sys
import unittest
from pathlib import Path

from scripts.check_handoff import before_ask


class BeforeAsking(unittest.TestCase):
    def setUp(self):
        self.a = dict(via="内置", needs="活动窗口", state="受阻", evidence="页面未连上")
        self.b = dict(via="扩展", needs="活动窗口", state="受阻", evidence="窗口不可用")
        self.c = dict(via="独立任务", needs="源文件", state="未试")
        self.goal = "成品可用"
        self.need = dict(kind="本人验证", target=self.goal, why="该账户的每次批准均需本人验证",
                         evidence="操作方返回验证要求", minimum="本人完成验证")

    def inspect(self, *checks, **extra):
        return before_ask(dict(target=self.goal, checks=list(checks), **extra))

    def test_shared_failure_is_not_a_user_requirement(self):
        result = self.inspect(self.a, self.b)
        self.assertEqual(result["shared_dependencies"], ["活动窗口"])
        self.assertFalse(result["ask_user"])
        self.assertEqual(result["action"], "核查其他条件")

    def test_untried_path_prevents_early_request(self):
        result = self.inspect(self.a, self.b, self.c, need=self.need)
        self.assertEqual(result["action"], "继续实测")
        self.assertEqual(result["to_test"], ["独立任务"])
        self.assertFalse(result["ask_user"])

    def test_partial_is_not_complete(self):
        step = dict(self.c, state="局部", evidence="列出功能")
        self.assertEqual(self.inspect(self.a, step)["action"], "继续实测")

    def test_user_supplied_boundary_may_be_decisive(self):
        self.assertTrue(self.inspect(need=self.need)["ask_user"])
        self.assertTrue(self.inspect(dict(self.c, state="排除", evidence="用户禁止"), need=self.need)["ask_user"])

    def test_no_target_mismatch_or_relabelled_tool_failure(self):
        for bad in [dict(target="样例"), dict(why=self.a["evidence"]), dict(kind="窗口被占用"),
                    dict(why=self.need["evidence"]), dict(evidence=""), dict(minimum=None)]:
            with self.subTest(change=bad):
                self.assertFalse(self.inspect(self.a, need=dict(self.need, **bad))["ask_user"])

    def test_success_takes_priority_without_calling_it_user_acceptance(self):
        got = dict(self.b, state="达标", verified_target=self.goal, evidence="实物已读回")
        result = self.inspect(self.a, got, self.c, need=self.need)
        self.assertEqual(result["action"], "继续交付")
        self.assertEqual(result["verified_by"], [got["via"]])
        self.assertFalse(result["ask_user"])

    def test_invalid_or_unverified_records_cannot_pass(self):
        for bad in [None, {}, dict(self.b, state="排除", evidence=" "), dict(self.b, state="猜测"),
                    dict(self.b, state="达标", verified_target="样例"), self.a]:
            with self.subTest(change=bad), self.assertRaises(ValueError):
                self.inspect(self.a, bad)

    def test_docs_example_and_cli_decisions(self):
        root = Path(__file__).resolve().parents[1]
        ref = (root / "references" / "交接核对.md").read_text(encoding="utf-8")
        section = ref.split("## 请人接手前核对", 1)[1]
        example = json.loads(section.split("~~~json", 1)[1].split("~~~", 1)[0])
        for doc, code in [(example, 1), (dict(target=self.goal, checks=[], need=self.need), 0), ({}, 2)]:
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(root / "scripts/check_handoff.py"),
                                     "--before-ask", "-"], input=json.dumps(doc).encode(), capture_output=True)
            self.assertEqual(result.returncode, code, result.stderr)
            if code != 2:
                self.assertEqual(json.loads(result.stdout), before_ask(doc))
