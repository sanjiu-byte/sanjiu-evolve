"""Synthetic tests. No network, real conversations or project materials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import find_cases as fc, preflight as pf
try:
    from . import test_find_cases as samples
except ImportError:
    import test_find_cases as samples


class FirstLook(unittest.TestCase):
    def setUp(self):
        self.sample = s = samples.Cases()
        s.setUp()
        self.addCleanup(s.doCleanups)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name).resolve()
        self.root = s.root

    def open(self, **kwargs):
        return pf.Project(self.root, "别称", self.cache, **kwargs)

    def test_paraphrase_prioritizes_feedback_without_discarding_duplicate_originals(self):
        s = self.sample
        s.append("user", "字幕要简短。" * 210 + "换画面时避免转场变形。")
        for _ in range(2):
            s.append("user", "转场时还是能看到变形。")
        s.append("assistant", "这一版已交。")
        s.append("user", "先不要发。")
        s.flush()
        p = self.open()
        answer = p.ask("画面切过去扭了")
        self.assertEqual([x["hit"] for x in answer["cases"]], ["m10", "m8"])
        self.assertEqual(answer["cases"][0]["events"][-1]["excerpt"], "先不要发。")
        self.assertIn("变形", next(e["excerpt"] for e in answer["cases"][1]["events"]
                                 if e["position"] == "命中"))
        self.assertEqual(p.ask("转场 变形", exact=True)["matches"], 3)
        self.assertNotIn("accepted", answer)

    def test_exact_full_context_is_identical_to_the_existing_reader(self):
        s = self.sample
        s.append("user", "No. 18。相机慢慢往前移。")
        s.append("user", "甲  ‘ＡＢＣ’  乙")
        s.flush()
        p = self.open()
        for query in ["雨声", "不要 雨声", "留", "先", "ABC", "8", "NO.", "机慢", "不相关", "片尾"]:
            old = s.lookup(query=query, role="user", full=True)
            new = p.ask(query, exact=True, full=True)
            self.assertEqual(old["hits"], new["matches"])
            self.assertEqual([i["hit"] for i in old["cases"]], [i["hit"] for i in new["cases"]])
            for a, b in zip(old["cases"], new["cases"]):
                fields = ("position", "file", "line", "kind", "phase", "text", "id", "sha256")
                self.assertEqual([[m[f] for f in fields] for m in a["events"]],
                                 [[m[f] for f in fields] for m in b["events"]])

    def test_no_spurious_hit_or_automatic_parent(self):
        p = self.open()
        for query in ["帮我做个视频生成提示词", "给我生成一条视频", "海水颜色", "……"]:
            self.assertEqual(p.ask(query)["cases"], [])
        self.assertEqual(p.ask("雨声", thread="child")["parents"], ["w1"])
        self.assertEqual(p.ask("雨声", thread="child")["cases"], [])
        with self.assertRaises(ValueError):
            p.ask("雨声", thread="unrelated")
        with self.assertRaises(ValueError):
            pf.Project(self.root, "未登记")
        with self.assertRaises(ValueError):
            pf.Project(self.root, "样例", self.root / "缓存")

    def test_only_user_text_is_an_anchor(self):
        s = self.sample
        s.append("assistant", "碎裂声来自玻璃。")
        s.append("user", "# Files mentioned by the user\n玻璃碎裂声\n## My request:\n第五秒进场")
        s.flush()
        p = self.open()
        for exact in (False, True):
            self.assertEqual(p.ask("碎裂声", exact=exact)["matches"], 0)
        self.assertEqual(p.ask("第5秒进入画面")["cases"][0]["hit"], "m9")
        self.assertEqual(p.ask("第5秒", exact=True)["matches"], 0)

    def test_quoted_question_is_not_user_feedback(self):
        s = self.sample
        payload = json.dumps([{"question": "请问渲染星空吗", "answer": "改用云海"}], ensure_ascii=False)
        text = "<send_user_message_question_reply>\n" + payload + "\n</send_user_message_question_reply>"
        s.append("user", text)
        s.flush()
        p = self.open()
        self.assertEqual(p.ask("星空")["matches"], 0)
        exact = p.ask("星空", exact=True, full=True)
        self.assertEqual(exact["cases"][0]["events"][-1]["text"], text)
        self.assertEqual(p.ask("云海")["cases"][0]["events"][-1]["form_answer"], "改用云海")
        self.assertEqual(p.ask("切到星空")["cases"], [])

    def test_prepared_lookups_read_only_selected_sources(self):
        s = self.sample
        self.open()
        with mock.patch.object(fc, "records", side_effect=AssertionError("full scan")), \
             mock.patch.object(fc, "Attachments", side_effect=AssertionError("media scan")):
            p = self.open()
            self.assertEqual(p.state, "本机索引")
            self.assertEqual(p.ask("雨声", exact=True)["matches"], 2)
            self.assertEqual(p.ask("先暂停", exact=True)["matches"], 1)
        b = next(self.cache.glob("*.idx")).read_bytes()
        self.assertNotIn("雨声".encode(), b)
        self.assertNotIn(b"\\u96e8", b)
        self.assertTrue((self.root / s.log).exists())

    def test_updated_window_and_broken_cache(self):
        s = self.sample
        self.open()
        cache = next(self.cache.glob("*.idx"))
        cache.write_bytes(b"broken")
        self.assertEqual(self.open().ask("雨声")["matches"], 2)
        s.append("user", "后来改成风铃")
        s.flush()
        self.assertEqual(self.open().ask("风铃", exact=True)["matches"], 1)
        self.assertEqual(len(list(self.cache.iterdir())), 1)
        self.assertEqual(self.open(refresh=True).state, "已刷新")

    def test_new_timestamp_or_tampering_blocks_unverified_output(self):
        s = self.sample
        self.open()
        path = self.root / s.log
        before = path.stat()
        path.write_bytes(path.read_bytes().replace("雨声".encode(), "雷声".encode()))
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        with self.assertRaises(ValueError):
            self.open().ask("雨声", exact=True)
        with self.assertRaises(ValueError):
            self.open(refresh=True)

    def test_bad_metadata_is_not_an_empty_result(self):
        s = self.sample
        self.open()
        s.win["count"] += 1
        s.put(s.entry["index"], s.model)
        with self.assertRaises(ValueError):
            self.open()
        for path in ["../x.jsonl", "outside/x.jsonl", s.p + "../x.jsonl", s.p + "a:b.jsonl"]:
            with self.assertRaises(ValueError):
                pf.snapshot(self.root, s.p, [path])

    def test_read_only_session_falls_back_to_verified_originals(self):
        with mock.patch.object(pf, "store_index", side_effect=PermissionError):
            answer = self.open().ask("雨声", exact=True)
            self.assertEqual(answer["matches"], 2)
            self.assertIn("不可写", answer["index"])
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_creation_denied_one_attempt_without_tempfile_retries(self):
        with mock.patch.object(pf.os, "open", side_effect=PermissionError) as create:
            p = self.open()
            self.assertEqual(create.call_count, 1)
            self.assertIn("不可写", p.state)
            self.assertEqual(p.ask("先暂停", exact=True)["cases"][0]["hit"], "m7")
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_denied_replace_keeps_prior_cache_and_sees_new_text(self):
        self.open()
        cache = next(self.cache.glob("*.idx"))
        prior = cache.read_bytes()
        self.sample.append("user", "木笛从远处传来")
        self.sample.flush()
        with mock.patch.object(pf.os, "replace", side_effect=PermissionError):
            p = self.open()
            self.assertIn("不可写", p.state)
            self.assertEqual(p.ask("木笛", exact=True)["matches"], 1)
        self.assertEqual(list(self.cache.iterdir()), [cache])
        self.assertEqual(prior, cache.read_bytes())
        self.assertEqual(self.open().state, "已刷新")

    def test_cli_grouped_queries_exit_and_private_output(self):
        def cmd(*args):
            return subprocess.run([sys.executable, "-B", "-S", "-X", "utf8", str(Path(pf.__file__)),
                                   str(self.root), "--project", "样例", "--cache", str(self.cache), *args],
                                  capture_output=True)
        pair = cmd("--query", "雨声", "--query", "先暂停", "--json")
        self.assertEqual(pair.returncode, 0, pair.stderr)
        self.assertEqual([r["matches"] for r in json.loads(pair.stdout)], [2, 1])
        self.assertEqual(cmd("--task", "生成视频").returncode, 1)
        self.assertEqual(cmd("--build").returncode, 0)
        self.assertEqual(cmd("--task", "雨声", "--thread", "未知").returncode, 2)
        self.assertEqual(cmd(*(["--task", "雨声"] * 9)).returncode, 2)


if __name__ == "__main__":
    unittest.main()
