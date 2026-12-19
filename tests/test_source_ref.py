import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts import source_ref as ref


class SourceRefTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.name = "档案/一轮.jsonl"
        self.file = self.root / self.name
        self.file.parent.mkdir()
        self.first = self.msg("a", "user", "  只列备选。\n不发布！\t ")
        self.second = self.msg("b", "assistant", "一　二")
        self.third = self.msg("c", "user", "")
        self.lines = [json.dumps(o, ensure_ascii=False).encode("utf8")
                      for o in [self.first, self.second, self.third]]
        self.file.write_bytes(b"\xef\xbb\xbf" + b"\r\n".join(self.lines))
        self.refs = [x for x, _ in ref.iter_refs(self.root, self.name)]
        self.task = {"name": "选句", "status": "待选", "next": "对读",
                     "limit": "不发布", "refs": self.refs[:2]}
        self.table = {"version": 1, "project": "甲", "tasks": [self.task]}
        self.save()

    @staticmethod
    def msg(i, role, text):
        b = text.encode()
        return dict(id=i, kind=role, turn="t", thread="w", text=text,
                    sha256=ref.digest(b), bytes=len(b))

    def save(self):
        (self.root / "入口.json").write_text(json.dumps(self.table), encoding="utf8")

    def test_roundtrip(self):
        for obj in [self.first, self.second, self.third]:
            r = ref.pin(self.root, self.name, "w", "t", obj["id"])
            self.assertNotIn("text", r)
            self.assertEqual(obj, ref.restore(self.root, r))

    def test_duplicate_missing(self):
        self.file.write_bytes(self.file.read_bytes() + b"\n" + self.lines[0])
        for item in ["a", "missing"]:
            with self.assertRaises(ValueError):
                ref.pin(self.root, self.name, "w", "t", item)

    def test_interleaved_batch(self):
        second = self.file.parent / "第二份.jsonl"
        second.write_bytes(self.lines[1])
        other = ref.pin(self.root, "档案/第二份.jsonl", "w", "t", "b")
        refs = [self.refs[-1], other, self.refs[0], self.refs[1]]
        self.assertEqual(ref.many(self.root, refs, current=True),
                         [self.third, self.second, self.first, self.second])
        second.write_bytes(self.lines[0])
        with self.assertRaises(ValueError):
            ref.many(self.root, refs, current=True)
        self.assertEqual(ref.restore(self.root, refs[-1]), self.second)

    def test_append(self):
        self.file.write_bytes(self.file.read_bytes() + b"\n" + self.lines[0])
        self.assertEqual(ref.restore(self.root, self.refs[2]), self.third)
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲", "选句")
        self.assertEqual(ref.case(self.root, "入口.json", "甲", "选句", True)["records"][0], self.first)

    def test_changed_document(self):
        draft = self.root / "工作稿.txt"
        draft.write_bytes(b"v1")
        self.task.update(files=[draft.name], file_sha256={draft.name: ref.digest(b"v1")})
        self.save()
        self.assertEqual(ref.case(self.root, "入口.json", "甲", "选句")["files"], [draft.name])
        draft.write_bytes(b"v2")
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲", "选句")
        draft.unlink()
        with self.assertRaises(FileNotFoundError):
            ref.case(self.root, "入口.json", "甲", "选句")

    def test_newer_record_changed_same_size(self):
        self.file.write_bytes(self.file.read_bytes().replace(b'"c"', b'"d"'))
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲", "选句")

    def test_changed_or_cut(self):
        b = self.file.read_bytes()
        for change in (b[:-6], b" " + b, b.replace(b'"c"', b'"x"'), b + b"no newline"):
            self.file.write_bytes(change)
            with self.assertRaises(ValueError):
                ref.restore(self.root, self.refs[-1])

    def test_conflicting_reference(self):
        for k, value in {"size": -1, "start": True, "kind": "user", "thread": "x",
                         "turn": "x", "id": "c", "digest": "0" * 64}.items():
            with self.assertRaises(ValueError):
                ref.restore(self.root, dict(self.refs[1], **{k: value}))

    def test_incorrect_body(self):
        self.file.write_bytes(json.dumps(dict(self.first, text="其他内容")).encode())
        with self.assertRaises(ValueError):
            list(ref.iter_refs(self.root, self.name))

    def test_outside(self):
        for path in ["../x.jsonl", "/x.jsonl", "C:/file.jsonl", "p:stream.jsonl",
                     "a\\b.jsonl", "a/.git/x.jsonl", "CON.jsonl", "a.txt"]:
            with self.assertRaises(ValueError):
                ref.local(self.root, path, ".jsonl")

    def test_external_link(self):
        with tempfile.TemporaryDirectory() as other:
            x = Path(other) / "x.jsonl"
            x.write_bytes(self.lines[0])
            try:
                (self.root / "link.jsonl").symlink_to(x)
            except (OSError, NotImplementedError):
                # Exercise the resolved-path check even on Windows without symlink permission.
                with mock.patch.object(Path, "resolve", side_effect=[self.root, x]):
                    with self.assertRaises(ValueError):
                        ref.local(self.root, "link.jsonl", ".jsonl")
                return
            with self.assertRaises(ValueError):
                ref.local(self.root, "link.jsonl", ".jsonl")

    def test_case_limits(self):
        self.assertEqual(ref.case(self.root, "入口.json", "甲")["tasks"], ["选句"])
        for p, task in (("乙", "选句"), ("甲", "选")):
            with self.assertRaises(ValueError):
                ref.case(self.root, "入口.json", p, task)
        brief = ref.case(self.root, "入口.json", "甲", "选句")
        self.assertEqual(brief["limit"], "不发布")
        self.assertNotIn("text", json.dumps(brief))
        evidence = ref.case(self.root, "入口.json", "甲", "选句", True)
        self.assertEqual(evidence["records"], [self.first, self.second])
        self.assertNotIn("status", evidence)
        self.assertNotIn("next", evidence)

    def test_conflicts(self):
        self.task["refs"].append(self.refs[0])
        self.save()
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲", "选句")
        self.table["tasks"].append(copy.deepcopy(self.task))
        self.save()
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲")


    def test_diagnose_shared_files_once(self):
        self.table["tasks"].append(dict(self.task, name="另一项"))
        self.save()
        with mock.patch.object(ref, "stream_digest", wraps=ref.stream_digest) as calls:
            report = ref.changes(self.root, "入口.json", "甲")
        self.assertEqual(calls.call_count, 1)
        self.assertEqual(report["review"], [])
        self.assertNotIn(self.first["text"], json.dumps(report, ensure_ascii=False))

    def test_changes_do_not_refresh_stale_task(self):
        self.task.update(files=["样张.txt"], file_sha256={"样张.txt": ref.digest(b"one")})
        (self.root / "样张.txt").write_bytes(b"two")
        self.save()
        self.file.write_bytes(self.file.read_bytes() + b"\n")
        before = self.file.read_bytes()
        report = ref.changes(self.root, "入口.json", "甲")
        self.assertEqual({r["path"] for r in report["review"]}, {self.name, "样张.txt"})
        self.assertEqual(self.file.read_bytes(), before)
        with self.assertRaises(ValueError):
            ref.case(self.root, "入口.json", "甲", "选句")
        self.assertEqual(len(ref.case(self.root, "入口.json", "甲", "选句", True)["records"]), 2)

    def test_no_other_project_or_unverified_links(self):
        with self.assertRaises(ValueError):
            ref.changes(self.root, "入口.json", "乙")
        self.task["refs"][0]["path"] = "../other.jsonl"
        self.save()
        self.assertEqual(ref.changes(self.root, "入口.json", "甲")["review"][0]["path"], "../other.jsonl")

    def test_diagnose_bad_offset(self):
        self.task["refs"][0]["offset"] = -1
        self.task["refs"][0]["id"] = "wrong"
        self.save()
        self.assertTrue(ref.changes(self.root, "入口.json", "甲")["review"])


if __name__ == "__main__":
    unittest.main()
