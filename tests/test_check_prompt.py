"""在仓库根目录运行 python -B -X utf8 tests/test_check_prompt.py -v。

检查单条人物稿可用 python scripts/check_prompt.py 稿.txt --images 3 --portrait。
"""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
from pathlib import Path
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_prompt.py"
SPEC = importlib.util.spec_from_file_location("check_prompt", SCRIPT)
guard = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(guard)

ROWS = [
    "图1 合照样张｜姿势、表情、相对位置、机位",
    "图片2 左侧人物｜左侧造型",
    "@图片3 右侧人物|右侧造型",
]
TABLE = "\n".join(ROWS)
BODY = "图片2和@图片3的两人按图1的姿势、表情、相对位置和机位拍摄。"


class PromptChecks(unittest.TestCase):
    def test_mixed_formats_and_heading(self):
        for title in ("", "提示词\n", "提示词：", "提示词:\n\n"):
            with self.subTest(title=title):
                text = TABLE + "\n  \n" + title + BODY
                guard.check_prompt(text.replace("\n", "\r\n"), 3, portrait=True)

    def test_nonportrait(self):
        guard.check_prompt("图1 河岸｜环境\n图2 暮色｜色调\n\n图1的河岸采用图2色调。", 2)

    def test_order_and_range(self):
        for rows, expected in (
            (ROWS[:2], "缺少图3"),
            ([ROWS[0], ROWS[2], ROWS[1]], "应为图2"),
            ([ROWS[0], ROWS[0], ROWS[2]], "图1重复"),
            (ROWS + ["图4 灯光｜氛围"], "图4越界"),
            (["图0 庭院｜环境"] + ROWS, "图0越界"),
        ):
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, expected):
                guard.check_prompt("\n".join(rows) + "\n\n" + BODY, 3)

    def test_malformed_list(self):
        for text, expected in (
            ("", "稿件为空"),
            (TABLE + "\n" + BODY, "空行"),
            (" ".join(ROWS) + "\n\n" + BODY, "单独一行"),
            (TABLE + "\n\n" + BODY + "\n" + TABLE, "正文中还有清单行"),
            (TABLE + "\n\n提示词：", "缺少提示词正文"),
            (TABLE + "\n\n提示词", "缺少提示词正文"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(ValueError, expected):
                guard.check_prompt(text, 3)
        for row in ("图1 ｜环境", "图1 山｜  ", "图1 山", "山｜环境"):
            with self.subTest(row=row), self.assertRaisesRegex(ValueError, "素材名称"):
                guard.check_prompt(row + "\n\n正文", 1)

    def test_no_prefix_match(self):
        for bad in ("图10", "@图片4", "图片0"):
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, "正文.*越界"):
                guard.check_prompt(TABLE + "\n\n" + BODY + bad, 3, portrait=True)
        ten = "\n".join(f"图{i} 样张｜色调" for i in range(1, 11))
        guard.check_prompt(ten + "\n\n参考图10的色调。", 10)

    def test_portrait_must_use_body(self):
        for word in ("姿势", "表情", "相对位置", "机位"):
            with self.subTest(word=word), self.assertRaisesRegex(ValueError, word):
                guard.check_prompt(TABLE + "\n\n" + BODY.replace(word, ""), 3, portrait=True)
        with self.assertRaisesRegex(ValueError, "缺少图号"):
            guard.check_prompt(TABLE + "\n\n还原姿势、表情、相对位置和机位。", 3, portrait=True)

    def test_cli(self):
        for text, count, code, message in (
            (TABLE + "\n\n" + BODY, "3", 0, guard.LIMIT),
            (TABLE + "\n\n" + BODY, "0", 1, "至少 1 张"),
            (TABLE + "\n\n仅参考图1", "3", 1, "相对位置"),
            (OSError(), "3", 2, "无法读取稿件"),
            (UnicodeError(), "3", 2, "UTF-8"),
        ):
            out = io.StringIO()
            with self.subTest(code=code), mock.patch.object(Path, "read_text") as read:
                if isinstance(text, Exception):
                    read.side_effect = text
                else:
                    read.return_value = text
                with redirect_stdout(out), redirect_stderr(out):
                    result = guard.main(["稿.txt", "--images", count, "--portrait"])
                read.assert_called_once_with(encoding="utf-8-sig")
                self.assertEqual(result, code)
                self.assertIn(message, out.getvalue())


if __name__ == "__main__":
    unittest.main()
