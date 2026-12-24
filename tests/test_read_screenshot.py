"""Offline checks for reading an image without treating it as an answer."""
import contextlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import read_screenshot as screen


class ScreenshotTest(unittest.TestCase):
    def test_one_line_and_unicode(self):
        data = '[{"x": 13, "y": 7, "text": "测试行"}]'
        self.assertEqual(screen.decode_rows(data.encode("utf-8-sig"))[0]["text"], "测试行")

    def test_empty_damaged_and_incomplete_results(self):
        for bad in (b"", b"[]", b"{}", b"[null]", b'[{"x":0,"y":1}]',
                    b'[{"x":true,"y":4,"text":"hi"}]', b'[{"x":1,"y":2,"text":" "}]'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                screen.decode_rows(bad)

    def test_input_is_not_changed(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "a b [1].PNG"
            image.write_bytes(b"fixture")
            self.assertEqual(screen.local_input(image), image.resolve())
            with self.assertRaises(ValueError):
                screen.local_input(tmp)
            with self.assertRaises(ValueError):
                screen.local_input("//invalid.example/file.png")
            self.assertEqual(image.read_bytes(), b"fixture")
            self.assertEqual(list(Path(tmp).iterdir()), [image])

    def test_empty_or_unsupported_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, value in [("blank.png", b""), ("other.txt", b"sample")]:
                p = Path(tmp) / name
                p.write_bytes(value)
                with self.assertRaises(ValueError):
                    screen.local_input(p)

    def test_no_success_with_unavailable_recognizer(self):
        stderr, stdout = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["check", "input.png"]), \
                patch.object(screen, "local_input", return_value=Path("input.png")), \
                patch.object(screen, "read_image", side_effect=subprocess.TimeoutExpired("check", 1)), \
                contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            self.assertEqual(screen.main(), 2)
        self.assertFalse(stdout.getvalue())
        self.assertIn("原图", stderr.getvalue())

    def test_platform_handling(self):
        path = Path("text & spaces ' [1].png")
        if os.name != "nt":
            with self.assertRaises(ValueError):
                screen.read_image(path)
            return
        result = subprocess.CompletedProcess([], 0, b'[{"x":1,"y":2,"text":"abc"}]')
        with patch.object(screen.subprocess, "run", return_value=result) as run:
            self.assertEqual(screen.read_image(path)[0]["text"], "abc")
        args, opts = run.call_args
        self.assertNotIn(str(path), " ".join(args[0]))
        self.assertEqual(opts["env"]["SANJIU_INPUT_IMAGE"], str(path))
        self.assertFalse(opts.get("shell", False))
        self.assertGreater(opts["timeout"], 0)
