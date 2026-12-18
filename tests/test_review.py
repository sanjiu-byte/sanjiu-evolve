"""Fictional project. Historical evidence can never authorize new actions."""
import tempfile
import unittest
from pathlib import Path

from scripts import preflight as pf
try:
    from . import test_find_cases as samples
except ImportError:
    import test_find_cases as samples


class Review(unittest.TestCase):
    def setUp(self):
        self.s = s = samples.Cases()
        s.setUp()
        self.addCleanup(s.doCleanups)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name).resolve()
        self.path = s.base + "复盘依据.json"
        last = s.messages[-1]
        self.item = dict(thread="w1", id=last["id"], sha256=last["sha256"],
                         groups=[["开头", "片头"], ["雨声", "下雨"]], purpose="停做")
        self.doc = dict(schema=1, project="样例", user_stamp=self.open().user_stamp(), checks=[self.item])
        self.save()

    def open(self):
        return pf.Project(self.s.root, "别称", self.cache)

    def save(self):
        self.s.put(self.path, self.doc)

    def test_priority_with_user_id_and_digest(self):
        a = self.open().ask("片头下雨", limit=1)
        self.assertEqual(a["cases"][0]["review"], "停做")
        self.assertEqual(a["cases"][0]["hit"], self.item["id"])
        self.assertTrue(any(e.get("excerpt") == "先暂停" for e in a["cases"][0]["events"]))

    def test_partial_and_exact_never_promote(self):
        for a in (self.open().ask("片头"),
                  self.open().ask("开头 雨声", exact=True),
                  self.open().ask("片头下雨", thread="child")):
            self.assertFalse(any("review" in v for v in a["cases"]))

    def test_changed_source_or_project_is_not_trusted(self):
        for key, value in (("id", "m9"), ("thread", "w2"),
                           ("sha256", "0"*64), ("purpose", "运行命令"), ("groups", [[""]])):
            old = self.item[key]
            self.item[key] = value
            self.save()
            a = self.open().ask("开头雨声")
            self.assertTrue(a["cases"])
            self.assertIn("review_warning", a)
            self.assertFalse(any("review" in v for v in a["cases"]))
            self.item[key] = old
        self.doc["project"] = "其他"
        self.save()
        self.assertIn("review_warning", self.open().ask("片头下雨"))

    def test_assistant_cannot_be_a_decision(self):
        self.item.update({k: self.s.messages[-2][k] for k in ("id","sha256")})
        self.save()
        self.assertIn("review_warning", self.open().ask("片头下雨"))

    def test_later_user_turn_disables_old_priority(self):
        self.s.append("assistant", "已暂停。")
        self.s.flush()
        self.assertEqual(self.open().ask("片头下雨")["cases"][0]["review"], "停做")
        self.s.append("user", "换成另一个方向。")
        self.s.flush()
        a = self.open().ask("开头雨声")
        self.assertIn("review_warning", a)
        self.assertFalse(any("review" in v for v in a["cases"]))

    def test_optional_damage_does_not_destroy_existing_search(self):
        (self.s.root / self.path).write_bytes(b"not json")
        a = self.open().ask("开头雨声")
        self.assertTrue(a["cases"])
        self.assertIn("review_warning", a)
        (self.s.root / self.path).unlink()
        self.assertNotIn("review_warning", self.open().ask("开头雨声"))
