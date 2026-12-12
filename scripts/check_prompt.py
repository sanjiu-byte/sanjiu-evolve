#!/usr/bin/env python3
"""检查一条有逐图清单的完整提示词。用法见 python scripts/check_prompt.py --help。"""

import argparse
from pathlib import Path
import re
import sys


IMAGE = re.compile(r"@?图片?[ \t\u3000]*(\d+)")
PORTRAIT = ("姿势", "表情", "相对位置", "机位")
LIMIT = "仅检查文本格式和编号，不能判断实际上传内容、素材用途或人物对应是否正确。"


def number(match):
    try:
        return int(match.group(1))
    except ValueError:
        raise ValueError("图号过长，请按实际上传顺序填写数字。") from None


def check_prompt(text, images, portrait=False):
    """发现首个可修正的问题时抛出 ValueError。"""
    if images < 1:
        raise ValueError("请用 --images 指定本次实际上传的图片张数，至少 1 张。")
    lines = text.strip().splitlines()
    if not lines:
        raise ValueError("稿件为空，请补上逐图清单和提示词正文。")
    split = next((i for i, line in enumerate(lines) if not line.strip()), None)
    if split is None:
        raise ValueError("每张图单独一行，清单后留一个空行，再写完整提示词正文。")

    seen = set()
    for index, line in enumerate(lines[:split], 1):
        line = line.strip()
        ref = IMAGE.match(line)
        if not ref:
            raise ValueError(f"清单第 {index} 行请按“图{index} 素材名称｜用途”填写。")
        n = number(ref)
        if n in seen:
            raise ValueError(f"清单图{n}重复，请核对实际素材顺序并重新编号。")
        if not 1 <= n <= images:
            raise ValueError(f"清单图{n}越界，本次只有 {images} 张图。")
        if n != index:
            raise ValueError(f"清单第 {index} 行应为图{index}，请检查漏行或顺序。")
        fields = re.split(r"[|｜]", line[ref.end():].lstrip(" \t　:："))
        if len(fields) > 2:
            raise ValueError(f"图{n}一行有多个分隔符，请按每张图单独一行列出素材和用途。")
        if len(fields) != 2 or not all(field.strip() for field in fields):
            raise ValueError(f"图{n}缺少素材名称、用途或分隔符，请写成“图{n} 素材名称｜用途”。")
        seen.add(n)
    if len(seen) < images:
        raise ValueError(f"清单缺少图{len(seen) + 1}，请连续列齐本次 {images} 张图。")

    body = "\n".join(lines[split + 1:]).strip()
    body = re.sub(r"^提示词[ \t　]*(?:[:：]|\n|$)", "", body, count=1).strip()
    if not body:
        raise ValueError("清单后缺少提示词正文，请补上可独立使用的完整提示词。")
    if any(IMAGE.match(line.strip()) and re.search(r"[|｜]", line) for line in body.splitlines()):
        raise ValueError("正文中还有清单行，请将每条提示词和对应的清单分开检查。")
    refs = {number(match) for match in IMAGE.finditer(body)}
    invalid = sorted(refs - seen)
    if invalid:
        bad = "、".join(f"图{n}" for n in invalid)
        raise ValueError(f"正文中的{bad}越界，请按本次清单核对引用，范围为图1到图{images}。")
    if portrait:
        if not refs:
            raise ValueError("人物复刻正文缺少图号，请明确以清单中的哪张图为准。")
        missing = [word for word in PORTRAIT if word not in body]
        if missing:
            raise ValueError("人物复刻正文缺少“" + "、".join(missing) + "”，请补明对应依据。")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="逐行写“图N 素材名称｜用途”，空行后写正文，可加“提示词”标题。",
        epilog=LIMIT,
    )
    parser.add_argument("file", type=Path, help="单条 UTF-8 文本稿")
    parser.add_argument("--images", required=True, type=int, help="本次实际上传的图片张数")
    parser.add_argument("--portrait", action="store_true", help="检查人物复刻正文的图号和四个必写词")
    args = parser.parse_args(argv)
    try:
        text = args.file.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        print("无法读取稿件，请检查文件路径、读取权限以及是否为 UTF-8 文本。", file=sys.stderr)
        return 2
    try:
        check_prompt(text, args.images, args.portrait)
    except ValueError as exc:
        print(f"未通过。{exc}", file=sys.stderr)
        return 1
    print(f"检查通过，共 {args.images} 张图。{LIMIT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
