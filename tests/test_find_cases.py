"""Fictional cases only. Run with unittest discovery from the package root."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts import find_cases as fc


def fingerprint(data):
    return sha256(data).hexdigest()


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p = "projects/样例/"
        self.base = self.p + "档案/"
        self.log = self.p + "原话/一.jsonl"
        self.nav = "projects/项目导航.json"
        self.win = dict(id="w1", count=0, title="讨论", logs=[self.log])
        self.child = dict(id="child", count=0, parents=["w1"], logs=[], title="继承")
        self.model = dict(project="样例", windows=[self.win, self.child])
        self.entry = dict(project="样例", index=self.base + "项目.json", windows=1, inherited=1)
        self.index = dict(schema=1, aliases={"别称": "样例"}, projects=[self.entry])
        self.messages = []
        for role, text in [("user", "先试着加雨声"), ("assistant", "雨声从开头响到结尾。"),
                           ("user", "开头 不要雨声！\n先留白。  "), ("assistant", "先留白，再加雨声。"),
                           ("user", "还有片尾呢"), ("assistant", "收到"), ("user", "先暂停")]:
            self.append(role, text)
        self.messages[-2]["phase"] = "commentary"
        self.flush()
        self.asset = self.p + "原图/样本.bin"
        self.blob = b"ab"
        self.key = fingerprint(self.blob)
        self.put(self.asset, self.blob)
        self.put(self.base + "消息关联.json", {"w1": {"m3": [
            dict(name="样本", role="输入", sha256=self.key)]}})
        self.put(self.base + "待核引用.json", [
            dict(thread="w1", id="m3", name="另一份", result="未找到")])
        self.locate({"path": self.asset})

    def put(self, name, value):
        p = self.root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(value if isinstance(value, bytes) else json.dumps(value).encode())

    def locate(self, location):
        self.put(self.base + "原件清单.json",
                 {self.key: dict(sha256=self.key, bytes=len(self.blob), location=location)})

    def append(self, kind, text):
        k = len(self.messages) + 1
        self.messages.append(dict(thread=self.win["id"], turn="t" + str(k), id="m" + str(k),
                                  kind=kind, text=text, sha256=fingerprint(text.encode()),
                                  bytes=len(text.encode()), time=f"2020-01-{k:02d}T00:00:00Z",
                                  phase="request" if kind == "user" else "final_answer"))

    def flush(self):
        self.win.update(count=len(self.messages), through=self.messages[-1]["id"])
        self.entry.update(records=self.win["count"])
        self.put(self.log, b"\xef\xbb\xbf" + b"".join(
            (json.dumps(m, ensure_ascii=False) + "\r\n").encode() for m in self.messages))
        self.put(self.entry["index"], self.model)
        self.put(self.nav, self.index)

    def lookup(self, **kwargs):
        return fc.search(self.root, "别称", **kwargs)

    def test_recall_evidence_verbatim(self):
        data = self.lookup(query="雨声 不要", full=True, verify=True, next_users=2)
        self.assertEqual((data["hits"], data["project"]), (1, "样例"))
        case = data["cases"][0]
        self.assertEqual(case["hit"], "m3")
        self.assertEqual([e["text"] for e in case["events"]], [m["text"] for m in self.messages])
        e = case["events"][2]
        self.assertEqual(e["assets"][0]["status"], "字节校验通过")
        self.assertEqual(e["gaps"][0]["status"], "未找到")
        self.assertIn("仅有进度", case["events"][5]["position"])
        self.assertEqual(case["remaining"], 0)

    def test_user_first_newest_and_no_invention(self):
        self.append("assistant", "不要雨声")
        self.flush()
        self.assertEqual(self.lookup(query="雨声", limit=1)["cases"][0]["hit"], "m3")
        self.assertEqual(self.lookup(query="不相干")["cases"], [])
        self.assertEqual(self.lookup(query="先暂停", thread="child")["parents"], ["w1"])
        self.assertEqual(self.lookup(message_id="m7")["cases"][0]["events"][-1]["id"], "m8")
        self.assertNotIn("accepted", self.lookup(message_id="m7")["cases"][0])

    def test_read_again_after_append_without_cache(self):
        self.assertEqual(self.lookup(query="鸟鸣")["hits"], 0)
        self.append("user", "改成鸟鸣吧")
        self.flush()
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        self.assertEqual(self.lookup(query="鸟鸣")["cases"][0]["hit"], "m8")
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")})

    def test_missing_turn_only_for_old_exports(self):
        self.messages[2].update(turn="", time="时间未载", phase="export")
        self.flush()
        row = self.lookup(message_id="m3")["cases"][0]["events"][2]
        self.assertEqual((row["turn"], row["time"]), ("", "时间未载"))
        self.messages[2]["phase"] = "request"
        self.flush()
        with self.assertRaises(ValueError):
            self.lookup(query="雨声")

    def test_duplicate_and_corrupt_message_and_incomplete_tail(self):
        for key, value in (("sha256", "0" * 64), ("id", "m1"), ("thread", "other"), ("bytes", 1)):
            with self.subTest(key=key):
                old = self.messages[-1][key]
                self.messages[-1][key] = value
                self.flush()
                with self.assertRaises(ValueError):
                    self.lookup(query="雨声")
                self.messages[-1][key] = old
        self.flush()
        self.win["through"] = "missing"
        self.put(self.entry["index"], self.model)
        with self.assertRaises(ValueError):
            self.lookup(query="雨声")

    def test_do_not_fallback_or_merge_projects(self):
        with self.assertRaises(ValueError):
            fc.search(self.root, "未指定", query="雨声")
        with self.assertRaises(ValueError):
            self.lookup(query="雨声", thread="陌生")
        self.index["projects"].append({"project": "别称"})
        self.flush()
        with self.assertRaises(ValueError):
            self.lookup(query="雨声")

    def test_cross_scope_paths(self):
        for rel in ("projects/其他/原话.jsonl", self.p + "../其他/原话.jsonl"):
            self.win["logs"] = [rel]
            self.flush()
            with self.assertRaises(ValueError):
                self.lookup(query="雨声")
        self.win["logs"] = [self.log]
        self.flush()
        self.locate({"path": "projects/其他/同名"})
        with self.assertRaises(ValueError):
            self.lookup(query="不要", verify=True)

    def test_link_to_another_project_even_inside_library(self):
        with mock.patch.object(fc, "local", return_value=self.root / "projects/其他/原话.jsonl"):
            with self.assertRaises(ValueError):
                fc.checked_path(self.root, self.log, ".jsonl")

    def test_altered_asset(self):
        self.put(self.asset, b"cd")
        with self.assertRaises(ValueError):
            self.lookup(message_id="m3", verify=True)

    def test_piece_order_and_data(self):
        parts = []
        for k, b in enumerate((b"a", b"b"), 1):
            name = "media/" + str(k)
            self.put(name, b)
            parts.append(dict(path=name, order=k, size_bytes=1, sha256=fingerprint(b)))
        self.locate({"parts": parts[::-1]})
        self.lookup(message_id="m3", verify=True)
        parts[-1]["order"] = 1
        self.locate({"parts": parts})
        with self.assertRaises(ValueError):
            self.lookup(message_id="m3", verify=True)

    def test_remote_is_reference_only(self):
        self.locate({"url": "https://invalid.example/never-visit"})
        data = self.lookup(message_id="m3", verify=True)
        self.assertNotIn("never-visit", json.dumps(data))
        self.assertIn("未下载", data["cases"][0]["events"][2]["assets"][0]["status"])

    def test_named_file_is_only_a_lead(self):
        self.append("assistant", ':codex-file-citation{path="/old/example.bin" purpose="output"}')
        self.flush()
        item = dict(sha256=self.key, bytes=2, location={"path": self.asset},
                    names=["archive/example.bin"])
        self.put(self.base + "原件清单.json", {self.key: item})
        data = self.lookup(message_id="m8", verify=True)
        ref = data["cases"][0]["events"][-1]["assets"][0]
        self.assertEqual((ref["basis"], ref["paths"]), ("name_only", [self.asset]))
        self.put(self.base + "原件清单.json", {self.key: item, "1" * 64: dict(item, sha256="1" * 64)})
        data = self.lookup(message_id="m8", verify=True)
        row = data["cases"][0]["events"][-1]
        self.assertEqual(row["assets"], [])
        self.assertIn("多版", row["gaps"][0]["status"])

    def test_no_dereference_or_existing_gap_override(self):
        self.append("assistant", "[看图](/old/another%20file.png) [外部](https://invalid.example/a.png)")
        self.flush()
        self.put(self.base + "待核引用.json",
                 [dict(thread="w1", id="m8", name="another file.png", result="未授权关联")])
        self.put(self.base + "原件清单.json", {self.key: dict(
            names=["another file.png"], sha256=self.key, bytes=2, location={"path": "projects/其他/拒绝"})})
        row = self.lookup(message_id="m8", verify=True)["cases"][0]["events"][-1]
        self.assertEqual(row["assets"], [])
        self.assertEqual(row["gaps"], [{"name": "another file.png", "status": "未授权关联"}])

    def test_old_delivery_index_needs_both_record_and_asset_identity(self):
        self.append("assistant", ':codex-file-citation{path="/old/example.bin"}')
        self.flush()
        self.put(self.base + "原件清单.json", {self.key: dict(sha256=self.key, bytes=2,
                 location={"path": self.asset}, names=["archive/example.bin"])})
        link = dict(role="交付文件", name="example.bin", status="原答指名的交付版本，未推定采用",
                    path="原图/样本.bin", sha256=self.key)
        self.put(self.p + "索引/附件对应.json", {"m8": [link]})
        def check_basis(expected):
            row = self.lookup(message_id="m8", verify=True)["cases"][0]["events"][-1]
            self.assertEqual(len(row["assets"]), 1)
            self.assertEqual(row["assets"][0]["basis"], expected)
        for key in ("sha256", "thread", None):
            old = dict(self.messages[-1])
            if key:
                old[key] = "other"
            self.put(self.p + "索引/原话时间顺序.jsonl", json.dumps(old).encode())
            check_basis("name_only" if key else "delivery_index")
        self.put(self.p + "索引/附件对应.json", {"m8": [dict(link, path="别处/样本.bin")]})
        check_basis("name_only")
        self.put(self.p + "索引/附件对应.json", {"m8": [link]})
        self.put(self.p + "索引/原话时间顺序.jsonl", (json.dumps(old)+"\n"+json.dumps(old)).encode())
        check_basis("name_only")

    def test_command_exit_codes_and_exact_json(self):
        path = Path(fc.__file__).resolve()
        for key, val, status in [("--id", "m3", 0), ("--query", "声音缺失", 1), ("--query", " ", 2)]:
            result = subprocess.run([sys.executable, "-B", "-X", "utf8", str(path), str(self.root),
                                     "--project", "样例", key, val, "--full", "--json"],
                                    capture_output=True, timeout=20)
            self.assertEqual(result.returncode, status, result.stderr)
            if status == 0:
                text = json.loads(result.stdout)["cases"][0]["events"][2]["text"]
                self.assertEqual(text, self.messages[2]["text"])
