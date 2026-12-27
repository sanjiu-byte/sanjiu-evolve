"""Offline, fictional layouts only."""
from contextlib import redirect_stdout
import io
import json
import tempfile
from pathlib import Path
import unittest

from scripts import check_layout as api


class Layout(unittest.TestCase):
    def test_regression(self):
        with redirect_stdout(io.StringIO()):
            api.selftest()

    def test_wrong_space(self):
        a = {"sourceId": "spaceA", "sections": []}
        for token in [None, "", "spaceB", 5, " "]:
            with self.subTest(token=token), self.assertRaises(ValueError):
                api.plan(a, {"sections": [], "sourceId": token})
        with self.assertRaises(ValueError):
            api.plan(a, {"sections": []})
        self.assertEqual(api.plan(a, a)["可补"], [])

    def test_duplicate_fields(self):
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "test.json"
            file.write_text('{"sections": [], "sections": []}', encoding="utf8")
            with self.assertRaises(ValueError):
                api.read_json(file)

    def test_documented_sample(self):
        manual = (Path(__file__).resolve().parents[1] / "references" / "换机与分区.md").read_text(encoding="utf-8")
        docs = [json.loads(i.split("~~~")[0]) for i in manual.split("~~~json")[1:]]
        self.assertEqual(len(docs), 2)
        result = api.plan(*docs)
        self.assertEqual([(x["id"], x["beforeThreadId"]) for x in result["可补"]], [("a", "b")])
        self.assertEqual(result["不可判"], [])

    def test_preserve_automatic_groups(self):
        auto = {"sectionId": "threads", "name": "All", "ids": ["x"]}
        data = {"sections": [auto]}
        self.assertEqual(api.plan(data)["基准"]["自定义区数"], 0)
        self.assertEqual(api.plan(data, {"sections": []})["区序建议"], [])

    def test_keep_user_order_and_hidden_ids(self):
        pin = {"sectionId": "pinned", "name": "Pins", "ids": []}
        a = {"sectionId": "A", "name": "One", "ids": ["a", "b"]}
        b = {"sectionId": "B", "name": "Two", "ids": ["c"]}
        baseline = {"sections": [pin, a, b]}
        now = {"sections": [pin, b, dict(a, ids=["b", "a", "new"])]}
        self.assertFalse(api.plan(baseline, now)["区内顺序建议"])
        self.assertFalse(api.plan(baseline, now)["区序建议"])
        self.assertFalse(api.plan(baseline, {"sections":[pin, dict(a, ids=[])]})["可补"])
        now["sectionsComplete"] = True
        self.assertEqual(api.plan(baseline, now)["区序建议"], ["pinned", "A", "B"])

    def test_missing_original_pins(self):
        a = {"sectionId": "q", "name":"One", "ids":["a"]}
        pin = {"sectionId":"pinned", "name":"Pinned", "ids":[]}
        now = {"sections":[pin, dict(a, ids=[])], "unassignedIds":["a"]}
        self.assertFalse(api.plan({"sections":[a]}, now)["可补"])
