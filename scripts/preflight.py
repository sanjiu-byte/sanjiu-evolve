"""Find related user feedback before drafting. One project, local originals, no network."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from collections import defaultdict

if __package__:
    from . import find_cases as cases
else:
    import find_cases as cases

require = cases.require
VERSION = 3

# Synonyms are search hints, never task instructions or evidence of acceptance.
FAMILIES = [
    "衔接 转场 接缝 切过去 接不上 接起来 跳切 连接处 接镜 切镜 切换时 拼接处",
    "变形 形变 扭曲 扭了 扭一下 变扭 崩坏 穿帮 拉伸 拉长了 压扁了 变脸",
    "口型 对嘴 嘴型 对口形 音画不同步",
    "首帧 第一帧 起始帧 开场画面",
    "尾帧 最后一帧 收尾画面 末帧",
    "时长 秒数 秒钟 时间限制 控时 限时",
    "太赶 太快 来不及 塞不下 说不完 放不下 很赶 念不完 讲不完",
    "进场 入镜 出场 进入画面 露面 出镜",
    "图号 图序 序号 图片顺序 对应关系 素材顺序 参考顺序",
    "字幕 屏幕文字 屏幕上的字 画面文字 字幕条",
    "拍法 运镜 镜头运动 镜头怎么动 摄影机运动",
    "背景图 环境图 场景图 环境参考 场景参考 给了图片 已有参考图",
    "台词 对话 对白 说的话 口播",
    "笑点 段子 都是梗 堆梗 玩梗 全是梗 密集的梗 抖包袱",
    "连续性 连贯 割裂 碎片 剧情感 故事性 故事接不上 剧情断了 剧情太碎",
    "镜头方向 朝向 左右方向 方位",
    "参考片 对标视频 对标片 参考视频 原片",
    "不一致 不是同一个 不对应 搞错 认错 货不对板 错位 用错 串了",
    "道具 箱子 物品 物件",
    "保留其余 其他不动 其余不变 其余什么都不变 其他不变 只改 仅改 局部改",
    "全文 完整版 完整稿 完整提示词 整份 全部给我 完整的",
    "参考角色 原角色 角色不对 人物不对 人物认错 主角不对 选角",
    "语速 说话速度 读得太快 说太快",
    "画面比例 画幅 横竖屏 宽高比 比例不对",
    "结尾 收尾 最后一下 最后一句 末句",
    "过审 审核 送审 提审 审稿 审片",
    "排期 日程 时间表 进度表",
    "周末 双休 周六 周日 星期六 星期天",
    "空着 留空 空白 清空 不填",
    "暂停 先停 别动 不要生成 不要提交 不用继续",
    "不导出 不用导出 不要导出 别导出 我自己导出 我自己要调整 别替我出片 先不出片",
    "导出 出片 输出成片",
    "时间线 草稿箱 工程文件 剪辑工程 剪映工程 剪映",
    "描述 复述 重复写 重复交代 描写 赘述",
    "给了图 已有图 有参考图 给过图 给过场景图 有场景图 已有场景",
    "开头 开场 一上来 一开始 前两秒 开篇",
    "接不顺 不流畅 不连贯 不自然 不顺畅 接得顺 丝滑 顺一点 流畅一点",
]
GROUPS = tuple(tuple(group.split()) for group in FAMILIES)
# Broad request words by themselves should not cause a purported match.
NOISE = set("帮我 给我 这个 那个 需要 做个 一下 做一 我要 我们 视频 生成 任务 提示 示词 脚本 以前 之前 上次 项目 问题 一版 不要 可以 按照 参考 注意 还是 图片 今天 有个 一个 这次 重新 现在 进行 重新 一些 里面 什么 看看 就是 优化 修改 帮忙 画面 镜头 觉得 记得 不要 让我 遇到 再次 怎么 发现 有没有 要求 对标 不能 的话 已经 感觉".split())
NOISE.update("一点 有点 过去 这是 不是 是不 这里 那里 东西 让我 我想 不用 给你 之前 有没有 以前 时候 出来 出的 这样 现在 那种 一条 它的 再给 能不 做下 说的 还有 比较 我这 这种 这条 希望 的是 的一 帮忙 是否".split())
BOILERPLATE = re.compile("给我|请你|帮我|帮忙|做一个|做一条|做个|做条|视频生成|生成视频|视频提示词|提示词|这次|之前|一下|怎么|按照|我想|需要|一个|一条|再做|给个|优化|制作|修改|生成|这个|那个|上一版|先看|再看|试下|几张图|我给你|准备|这轮|脚本|视频|我|你|的")
CUE = re.compile("不对|不行|不要|不是|不得|不够|不能|错误|有问题|为什么|不一致|上次|我说|没有|重做|重新|只改|保留|注意|太快|太慢|不变|需要改|不用|不想|错了|不该|还是能|怎么回事|重复|没听清|有个问题|我发现")
WORD = re.compile("[a-z0-9]+|[\u3400-\u9fff]+")
KEY = hashlib.blake2s
NUM = re.compile(r"(?<![一二两三四五六七八九十百零])[一二两三四五六七八九十](?=秒|帧|分钟|张|段|号)")
NUM_MAP = dict(zip("一二两三四五六七八九十", ("1", "2", "2", "3", "4", "5", "6", "7", "8", "9", "10")))


def hashed(token):
    return KEY(token.encode("utf8"), digest_size=8).hexdigest()


def tokens(text):
    for part in WORD.findall(text):
        if part.isascii():
            yield part
        else:
            for i in range(len(part) - 1):
                yield part[i:i+2]


def concepts(text):
    return {str(i) for i, group in enumerate(GROUPS) if any(s in text for s in group)}


def task_tokens(text):
    for t in tokens(BOILERPLATE.sub(" ", text)):
        if t not in NOISE and len(t) > 1:
            yield t
    for match in re.finditer(r"(\d+)(秒|帧|分钟|张|段|号)", NUM.sub(lambda m: NUM_MAP[m[0]], text)):
        yield "#" + match[0]


def form_answer(text):
    """A quoted question in a UI reply is not a statement by its recipient."""
    tag = "send_user_message_question_reply"
    if not text.lstrip().startswith("<" + tag + ">"):
        return None
    payload = text.strip().partition(">")[2].rpartition("</" + tag + ">")[0]
    try:
        return "\n".join(item["answer"] for item in json.loads(payload))
    except (ValueError, TypeError, KeyError):
        return ""


def passage_terms(phrase, exact, text):
    """Show a passage near the matched terms even if the question is a paraphrase."""
    terms = phrase.split()
    if exact or len(text) <= 220:
        return terms
    hints = [word for group in GROUPS if any(w in phrase for w in group)
             for word in group if word in text]
    return terms + hints + list(task_tokens(phrase))


def priority(text):
    # Short, direct corrections should beat wording buried in multi-page drafts.
    cue = CUE.search(text)
    weight = 1.45 if cue and cue.start() < 100 else 1.1 if cue else 1
    return round(weight / (1 + 0.48 * math.log(max(1, len(text) / 165))), 3)


def regular_file(info):
    return not stat.S_ISLNK(info.st_mode) and not (getattr(info, "st_file_attributes", 0) & 0x400)


def snapshot(root, prefix, paths):
    """Watch only the selected logs, including old exports with a blank turn."""
    parents = set()
    by_dir = defaultdict(set)
    for name in paths:
        require(name.startswith(prefix) and name.endswith(".jsonl")
                and not re.search(r'[:\\\x00-\x1f]', name) and
                all(p and p.strip() == p and not p.endswith(".") for p in name.split("/")),
                "原话路径不在指定项目")
        folder, file = name.rsplit("/", 1)
        by_dir[folder].add(file)
    stamps = {}
    for folder, wanted in by_dir.items():
        directory = root
        for part in folder.split("/"):
            directory = directory / part
            if directory not in parents:
                require(regular_file(directory.lstat()), "原话目录不应为链接")
                parents.add(directory)
        with os.scandir(directory) as it:
            for f in it:
                if f.name not in wanted:
                    continue
                info = f.stat(follow_symlinks=False)
                require(stat.S_ISREG(info.st_mode) and regular_file(info), "记录文件类型异常")
                stamps[folder + "/" + f.name] = [info.st_size, info.st_mtime_ns]
    require(len(stamps) == len(paths), "原话文件缺失或重复，先核覆盖范围")
    return [stamps[name] for name in paths]


def store_index(path, data):
    # The derived file has positions, hashes and weights, never original text.
    raw = json.dumps(data, separators=(",", ":")).encode("ascii")
    path.parent.mkdir(parents=True, exist_ok=True)
    require(path.parent.resolve() == path.parent and not path.is_symlink(), "请指定独立的本机索引目录")
    # On Windows os.access can report a writable directory even when the host
    # denies creation. Try one exclusive create and let the reader fall back.
    tmp = path.with_name(".build-" + os.urandom(16).hex())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(hashlib.sha256(raw).digest())
            f.write(raw)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def open_index(path, key):
    if path is None:
        return
    try:
        require(not path.is_symlink() and path.resolve() == path, "索引目录有链接")
        b = path.read_bytes()
        if hashlib.sha256(b[32:]).digest() == b[:32]:
            data = json.loads(b[32:])
            if data.get("key") == key:
                return data
    except (OSError, ValueError, TypeError, AttributeError, UnicodeError):
        return


class Project:
    """A short-lived consistent view. Open once per incoming request or explicit batch."""
    def __init__(self, root, project, cache=None, refresh=False):
        self.root = Path(root).resolve(strict=True)
        self.item, self.windows, prefix = cases.project_index(self.root, project)
        self.project = self.item["project"]
        self.paths = [p for w in self.windows for p in w["logs"]]
        self.files = [self.root / p for p in self.paths]
        require(all(isinstance(w["id"], str) and w["id"] for w in self.windows)
                and len({w["id"] for w in self.windows}) == len(self.windows), "重复或空窗口")
        self.stamps = snapshot(self.root, prefix, self.paths)
        self.prefix = prefix
        key = cases.digest(json.dumps([VERSION, self.project, self.item["records"], self.windows,
                                        self.stamps, FAMILIES], separators=(",", ":")).encode())
        target = None
        if cache:
            directory = Path(cache).absolute()
            require(not directory.resolve().is_relative_to(self.root)
                    and directory.resolve() == directory, "索引必须放在资料库外的独立目录")
            target = directory / ("cases-" + hashed(str(self.root) + "/" + self.project) + ".idx")
        self.data = None if refresh else open_index(target, key)
        if self.data is not None and not (
            isinstance(self.data.get("refs"), list) and len(self.data["refs"]) == self.item["records"]
            and isinstance(self.data.get("hashes"), list) and len(self.data["hashes"]) == len(self.paths)
            and isinstance(self.data.get("users"), int) and isinstance(self.data.get("post"), dict)
            and isinstance(self.data.get("quoted"), dict)
        ):
            self.data = None
        self.state = "本机索引"
        if self.data is None:
            self.data = self.build(key)
            require(snapshot(self.root, prefix, self.paths) == self.stamps, "建索引时原文变化，请重新核查")
            self.state = "仅此次内存"
            if target:
                try:
                    store_index(target, self.data)
                    self.state = "已刷新"
                except OSError:
                    self.state = "本处不可写，已从底本临时核对"
        self.refs = self.data["refs"]
        self.post = self.data["post"]
        self.total = self.data["users"]
        self._bytes, self._rows = {}, {}

    def build(self, key):
        refs, hashes = [], []
        users = 0
        post, quoted = defaultdict(list), defaultdict(list)
        for wi, w in enumerate(self.windows):
            byte_index = {}
            rows = cases.records(self.root, w, self.prefix, byte_index=byte_index, index_only=True)
            positions = [j for j, r in enumerate(rows) if r["kind"] == "user"]
            offset = len(refs)
            file_numbers = {}
            for name in w["logs"]:
                file_numbers[name] = len(hashes)
                hashes.append(byte_index[name][0])
            for i, row in enumerate(rows):
                p = file_numbers[row["file"]]
                start, size = byte_index[row["file"]][1][row["line"]]
                user = row["kind"] == "user"
                context, boost, timestamp = [], 0, ""
                if user:
                    users += 1
                    body = cases.body(row)
                    answer = form_answer(body)
                    text = cases.normalize(body if answer is None else answer)
                    boost = priority(text)
                    termkeys = {hashed(x) for x in set(tokens(text))}
                    if answer is not None:
                        for token in {hashed(t) for t in tokens(cases.normalize(body))} - termkeys:
                            quoted[token].append(len(refs))
                    termkeys.update(hashed(x) for x in task_tokens(text) if x.startswith("#"))
                    termkeys.update("@" + t for t in concepts(text))
                    for term in termkeys:
                        post[term].append(len(refs))
                    context = [[offset + j, label] for j, label in cases.context(rows, i, 1, positions)]
                    timestamp = row["time"] if re.match(r"^\d{4}-", row["time"]) else ""
                refs.append([wi, p, start, size, row["line"], row["sha256"], context, boost, timestamp])
            del rows, byte_index, positions, file_numbers
        require(len(refs) == self.item["records"], "原话数与导航不同")
        return dict(key=key, hashes=hashes, refs=refs, users=users, post=post, quoted=quoted)

    def raw(self, k):
        if k in self._rows:
            return self._rows[k]
        wi, p, start, size, line, expected = self.refs[k][:6]
        if p not in self._bytes:
            path = self.files[p]
            require(path.parent.resolve(strict=True) == path.parent and regular_file(path.lstat()),
                    "原话路径发生变化")
            payload = path.read_bytes()
            require(cases.digest(payload) == self.data["hashes"][p], "原件有变，先用 --refresh 复核")
            self._bytes[p] = payload
        msg = json.loads(self._bytes[p][start:start+size])
        require(msg["thread"] == self.windows[wi]["id"] and msg["sha256"] == expected
                and expected == cases.digest(msg["text"].encode("utf8")), "原话核对失败")
        self._rows[k] = msg
        return msg

    def rank(self, phrase, exact=False, thread=None):
        terms = phrase.split()
        if thread:
            require(any(w["id"] == thread for w in self.windows), "项目内没有此窗口")
        if exact:
            # Unigrams and ASCII substrings are checked on the originals.
            keys = {hashed(t) for t in tokens(phrase) if not t.isascii()}
            choices = sorted((self.post.get(k, []) + self.data["quoted"].get(k, []) for k in keys), key=len)
            pool = set(choices[0]).intersection(*choices[1:]) if choices else {
                i for i, r in enumerate(self.refs) if r[6]}
            ranked = []
            for i in sorted(pool):
                if thread and self.windows[self.refs[i][0]]["id"] != thread:
                    continue
                msg = self.raw(i)
                score = cases.match_score(msg, phrase, terms)
                if score is not None and msg["kind"] == "user":
                    ranked.append((score, i))
            return [i for _, i in sorted(ranked, key=lambda r: r[0], reverse=True)]
        keys = {hashed(t) for t in task_tokens(phrase)}
        groups = {"@" + t for t in concepts(phrase)}
        scores = defaultdict(float)
        matched, families = defaultdict(int), defaultdict(int)
        for token in sorted(keys | groups):
            ids = self.post.get(token, ())
            weight = math.log(1 + self.total / (len(ids) + 1))
            is_family = token.startswith("@")
            for i in ids:
                scores[i] += weight * (1.8 if is_family else 1)
                if is_family:
                    families[i] += 1
                else:
                    matched[i] += 1
        ranked = []
        for i, score in scores.items():
            ref = self.refs[i]
            if thread and self.windows[ref[0]]["id"] != thread:
                continue
            if matched[i] < min(2, len(keys)) and not families[i]:
                continue
            if not matched[i] and families[i] == 1 and len(groups) > 1:
                continue
            if not matched[i] and not families[i]:
                continue
            score *= ref[7]
            if len(groups) > 1 and families[i] > 1:
                score *= 1.45
            ranked.append((score, ref[8], -i))
        return [-k for _, _, k in sorted(ranked, reverse=True)]

    def reviewed(self, phrase, thread):
        """Optional project-only pointers. Only a verified user message can move up."""
        name = self.prefix + "档案/复盘依据.json"
        try:
            (self.root / name).lstat()
        except FileNotFoundError:
            return [], None
        path = cases.checked_path(self.root, name, ".json")
        require(path.stat().st_size <= 524288, "复盘依据过大")
        doc = json.loads(path.read_bytes())
        require(doc["schema"] == 1 and doc["project"] == self.project, "复盘项目不符")
        items = doc["checks"]
        require(isinstance(items, list) and len(items) <= 256, "复盘条目异常")
        cues = []
        for item in items:
            if thread and thread != item["thread"]:
                continue
            groups = item["groups"]
            require(isinstance(groups, list) and 1 <= len(groups) <= 4, "复盘检索条件无效")
            for group in groups:
                require(isinstance(group, list) and 1 <= len(group) <= 24 and all(
                    isinstance(t, str) and 2 <= len(cases.normalize(t)) <= 64 for t in group),
                    "复盘关键词无效")
            if all(any(cases.normalize(t) in phrase for t in group) for group in groups):
                cues.append(item)
        if not cues:
            return [], None
        # A newer user turn anywhere in this project may override the old decision.
        # Do not use file modification dates, assistant progress or old permission as a vote.
        if self.user_stamp() != doc["user_stamp"]:
            return [], "项目原话已变化，复盘标记暂不提前。先核最新改口。"
        refs = defaultdict(list)
        for i, ref in enumerate(self.refs):
            if ref[6]:
                refs[self.windows[ref[0]]["id"], ref[5]].append(i)
        found = []
        for cue in cues:
            hits = []
            for i in refs[cue["thread"], cue["sha256"]]:
                row = self.raw(i)
                if row["kind"] == "user" and row["id"] == cue["id"] and row["thread"] == cue["thread"]:
                    hits.append(i)
            require(len(hits) == 1, "复盘标记缺失或不唯一")
            require(cue["purpose"] in ("修订", "保留", "停做", "验收", "补交", "查证"), "复盘类别无法识别")
            found.append((hits[0], cue["purpose"]))
        return found, None

    def user_stamp(self):
        """Reference the reviewed user set, independent of assistant-only updates."""
        data = [[self.windows[r[0]]["id"], r[5], r[8]] for r in self.refs if r[6]]
        return cases.digest(json.dumps(data, separators=(",", ":")).encode("utf8"))

    def ask(self, question, *, exact=False, limit=2, thread=None, full=False):
        require(isinstance(question, str) and question.strip() and len(question) <= 500,
                "请用本轮具体问题的短语，最多 500 字")
        require(1 <= limit <= 5, "只选 1 至 5 个同项目实例")
        phrase = cases.normalize(question)
        ids = self.rank(phrase, exact, thread)
        pins, warning = {}, None
        if not exact:
            try:
                marked, warning = self.reviewed(phrase, thread)
                pins = dict(marked)
            except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, RuntimeError, RecursionError):
                warning = "复盘依据未核通过。已保留普通检索，请直接追查原话。"
            ids = list(dict.fromkeys([*pins, *ids]))
        out, shown = [], set()
        for i in ids:
            if len(out) == limit:
                break
            ref = self.refs[i]
            win = self.windows[ref[0]]
            if not exact:
                body = cases.body(self.raw(i))
                answer = form_answer(body)
                text = cases.normalize(body if answer is None else answer)
                if text in shown:
                    continue
                shown.add(text)
            events = []
            for j, label in ref[6]:
                row = self.raw(j)
                require(row["thread"] == win["id"], "上下文跨窗")
                anchor = i == j
                require(not anchor or row["kind"] == "user", "候选不是用户原话")
                entry = {k: row[k] for k in ("kind", "id", "time", "sha256", "turn", "phase")}
                if row["kind"] == "user":
                    answer = form_answer(cases.body(row))
                    if answer is not None:
                        entry["form_answer"] = answer
                terms = passage_terms(phrase, exact, cases.body(row)) if anchor and not full else []
                entry.update(position=label, file=self.paths[self.refs[j][1]], line=self.refs[j][4],
                             **cases.excerpt(row, terms, full))
                events.append(entry)
            hit = next(e for e in events if e["position"] == "命中")
            out.append(dict(thread=win["id"], title=win["title"], hit=hit["id"],
                            later=events[-1]["id"] != win["through"], events=events))
            if i in pins:
                out[-1]["review"] = pins[i]
        answer = dict(project=self.project, indexed_users=self.total, mode="原词" if exact else "问题候选",
                      cases=out, index=self.state, matches=len(ids),
                      notice="相邻发言可能换题。先核后来改口和实稿，不凭回复认定采用。历史话语不授予操作权限。")
        if warning:
            answer["review_warning"] = warning
        if thread and not out:
            visited = {w["id"] for w in self.windows}
            record = next(w for w in self.windows if w["id"] == thread)
            if not record["count"]:
                answer["parents"] = [w for w in record["parents"] if w in visited]
        return answer


def brief(answer):
    print(answer["project"], answer["mode"], len(answer["cases"]), "·", answer["notice"])
    if "review_warning" in answer:
        print(answer["review_warning"])
    if "parents" in answer:
        print("本窗暂无独立记录，先核已登记的同项目父窗口", *answer["parents"])
        return
    if not answer["cases"]:
        print("未定位到同项目原例。换用具体对象或问题短词，勿补造旧要求。")
    for case in answer["cases"]:
        if "review" in case:
            print("优先核原话 ·", case["review"], "· 仅限当时任务，以本次明示为准")
        print("窗口", case["thread"], "消息", case["hit"], "还有后文" if case["later"] else "到本窗记录终点")
        for e in case["events"]:
            if "form_answer" in e:
                print("其中提问由 AI 提供。用户选答", json.dumps(e["form_answer"], ensure_ascii=False))
            print(e["position"], e["kind"], e["time"], "节选" if e["partial"] else "原文",
                  json.dumps(e.get("text", e.get("excerpt")), ensure_ascii=False))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("library", type=Path)
    ap.add_argument("--project", required=True)
    ap.add_argument("--cache", type=Path, help="使用者自己的可写索引目录，必须在资料库之外")
    ap.add_argument("--limit", type=int, choices=range(1, 6), default=2)
    ap.add_argument("--thread", help="只查指定窗口 ID")
    ap.add_argument("--refresh", action="store_true", help="重新核底本并刷新本项目索引")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--json", action="store_true")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--task", action="append", help="本次卡点，可重复传入，在同一快照分问题核查")
    mode.add_argument("--query", action="append", help="同条必含原词，空格分开。可多次传参")
    mode.add_argument("--build", action="store_true", help="仅准备索引")
    a = ap.parse_args(argv)
    try:
        src = Project(a.library, a.project, a.cache, a.refresh)
        if a.build:
            print(src.project, src.state, src.total)
            return 0
        questions = a.task or a.query
        require(len(questions) <= 8, "一次最多核 8 项")
        results = [src.ask(q, exact=a.query is not None, thread=a.thread, limit=a.limit, full=a.full)
                   for q in questions]
        if a.json:
            print(json.dumps(results[0] if len(results) == 1 else results, ensure_ascii=False))
        else:
            for result in results:
                brief(result)
        return 0 if any(r["cases"] for r in results) else 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError) as e:
        print("未完成项目核对。", str(e) if type(e) is ValueError else "来源缺失或格式不符。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
