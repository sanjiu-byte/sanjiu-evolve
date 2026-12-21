#!/usr/bin/env python3
"""检查一条有逐图清单的完整提示词。用法见 python scripts/check_prompt.py --help。"""

import argparse
from pathlib import Path
import re
import sys


IMAGE = re.compile(r"@?图片?[ \t\u3000]*(\d+)")
PORTRAIT = ("姿势", "表情", "相对位置", "机位")
LIMIT = "格式与编号已核。外观提醒只供复查，实际图片、用途和对应关系仍需看图确认。"

# Hints for the person comparing the prompt with the source image. Names in
# the upload list are not part of the prompt. A requested change may be exact.
REFERENCE_APPEARANCE = re.compile(
    r"(?:与|和|跟|照|按|依照)?(?:原图|参考图|图[片]?[ \t　]*\d+)"
    r"[^。！？\n]{0,24}?(?:相同|一样|一致|还原|不变|为准|照搬)"
    r"|(?:还原|保留|复刻|沿用|照搬|复现)[^。！？\n]{0,16}?(?:原图|参考图|图片?\s*\d+)"
)
APPEARANCE_HINTS = (
    ("色名或色值", re.compile(
        r"#[A-Fa-f0-9]{3}(?:[A-Fa-f0-9]{3})?\b|(?:rgb|hsl)a?\s*\("
        r"|(?:深|浅|暗|淡|亮|纯|鲜|乳|米|墨|粉|酒|天|湖|海|宝|藏|雾|银|冷|暖|鹅|朱|玫|靛|钴)"
        r"[红橙黄绿青蓝紫黑白灰棕褐粉金银]"
        r"|[红橙黄绿青蓝紫黑白灰棕褐粉金银铜靛赭绯]色"
        r"|[红橙黄绿青蓝紫黑白灰棕褐粉]色?(?:发丝|发饰|外衣|外套|衣裙|衬衫|长裙|短裙|帽子|头发|长发|短发|披风|斗篷|上衣|鞋子|皮包)"
        r"|(?:蓝黑|红黑|黑金|银黑|蓝紫|蓝灰|紫白|黑白|金红|红白)(?:相间|配色|色调|渐变|色|的|纹|边|外|上|长|衬|服|衣|装|裙|帽|甲|风)", re.I)),
    ("具体外形", re.compile(
        r"(?:高束|高扎|低束|低扎|半挽|披肩|齐腰|及腰|齐肩|及肩|顺直|蓬松|卷曲|垂直)(?:的)?(?:长|短|双|单|侧)?(?:发|马尾|辫|缨)"
        r"|(?:高|低|双)马尾|(?:杏仁|丹凤|桃花|杏)眼|(?:鹅蛋|瓜子|心形|方形|圆润)脸"
        r"|(?:荷叶|锯齿|波浪|花瓣|螺旋)(?:状|形|式)(?:的)?(?:边缘|轮廓|外壳|外框|袖口|衣领)"
        r"|(?:改成|换成|采用|保留|还原|搭配|带有|绣有|镶有)[^，。！？、\n]{0,9}(?:条纹|花纹|刺绣|花边|印花|丝绸|天鹅绒|绒面|蕾丝|格纹)")),
)


def reference_notes(text, force=False):
    """Return bounded review locations. Never rewrite or reject a prompt here."""
    lines = text.strip().splitlines()
    split = next((i for i, line in enumerate(lines) if not line.strip()), -1)
    body = lines[split+1:]
    if not force and not REFERENCE_APPEARANCE.search("\n".join(body)):
        return []
    notes = []
    for n, line in enumerate(body, split+2):
        for kind, pattern in APPEARANCE_HINTS:
            found = pattern.search(line)
            if found:
                notes.append((n, kind, found.group()))
    return notes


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
    parser.add_argument("--match-reference", action="store_true",
                        help="即使正文没有常见的照图用语，也提示可能重复指定的色名和外形。只提示，不自动改稿。")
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
    hints = reference_notes(text, args.match_reference)
    if hints:
        print("另请逐句看图核对。保留项只指向原图和部位，明确的新要求、图外信息和必要定位可保留。", file=sys.stderr)
        for line, kind, word in hints[:12]:
            print(f"第{line}行可能重复指定{kind}「{word}」。", file=sys.stderr)
        if len(hints) > 12:
            print(f"另有{len(hints)-12}处待人工核对。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
