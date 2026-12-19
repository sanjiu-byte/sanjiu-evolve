"""Read-only references into one project's approved UTF-8 JSONL originals."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sys

KEYS = ("thread", "turn", "id")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(path):
    with path.open("rb") as source:
        return stream_digest(source)


def stream_digest(source):
    h = hashlib.sha256()
    source.seek(0)
    for chunk in iter(lambda: source.read(262144), b""):
        h.update(chunk)
    return h.hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def local(root, name, suffix):
    """Never let the reference select another directory, drive, URL or stream."""
    require(isinstance(name, str) and name.endswith(suffix), "文件类型不匹配")
    parts = name.split("/")
    require(not re.search(r'[:\\\x00-\x1f]', name)
            and all(p and p == p.strip() and not p.endswith(".")
                    and p.casefold() not in (".git", ".ssh", ".env")
                    and not re.fullmatch(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9])(?:\..*)?", p)
                    for p in parts), "仅接受项目内的相对路径，分隔符用 /")
    base = Path(root).resolve(strict=True)
    source = base.joinpath(*parts).resolve(strict=True)
    require(source.is_relative_to(base) and source.is_file(), "所选文件不在本项目")
    return source


def record(raw):
    obj = json.loads(raw.decode("utf-8"))
    require(isinstance(obj, dict), "每行需为消息对象")
    require(all(isinstance(obj.get(k), str) and obj[k] for k in (*KEYS, "kind")),
            "缺少窗口、轮次、消息编号或角色")
    require(isinstance(obj.get("text"), str), "原文须为字符串")
    data = obj["text"].encode("utf-8")
    require(obj.get("bytes", len(data)) == len(data) and obj.get("sha256") == digest(data),
            "正文长度或 SHA-256 不符，先核原件")
    return obj


def iter_refs(root, name):
    """Yield positions and decoded messages in file order. No text in positions."""
    path = local(root, name, ".jsonl")
    version = fingerprint(path)
    with path.open("rb") as stream:
        offset = 0
        for number, line in enumerate(stream, 1):
            data = line.removeprefix(b"\xef\xbb\xbf") if number == 1 else line
            raw = data.rstrip(b"\r\n")
            obj = record(raw)
            pos = offset + len(line) - len(data)
            ref = {k: obj[k] for k in (*KEYS, "kind")}
            ref.update(path=name, start=pos, size=len(raw), digest=digest(raw), version=version)
            yield ref, obj
            offset += len(line)


def pin(root, name, thread, turn, item):
    matches = [r for r, _ in iter_refs(root, name)
               if (r["thread"], r["turn"], r["id"]) == (thread, turn, item)]
    require(len(matches) == 1, "该来源没有唯一匹配。先核项目、窗口、轮次与消息 ID")
    return matches[0]


def _read(stream, length, ref):
    start, size = ref.get("start"), ref.get("size")
    require(type(start) is int and type(size) is int and start >= 0 and size > 0,
            "无效的字节位置或长度")
    require(start + size <= length, "记录已截断")
    left = 3 if start == 3 else int(start > 0)
    stream.seek(start - left)
    head = stream.read(left)
    require(not head or head.endswith(b"\n") or head == b"\xef\xbb\xbf", "记录起点已改变")
    raw = stream.read(size)
    tail = stream.read(2)
    require(not tail or tail.startswith((b"\n", b"\r\n")), "记录终点已改变")
    require(digest(raw) == ref.get("digest"), "记录已改变。先核旧版和新版，再重新定位")
    obj = record(raw)
    require(all(obj[k] == ref.get(k) for k in (*KEYS, "kind")), "来源或角色不匹配")
    return obj


def many(root, refs, current=False):
    """One open per file in this call. No state or file handles kept between calls."""
    grouped = {}
    for i, ref in enumerate(refs):
        require(isinstance(ref, dict) and isinstance(ref.get("path"), str), "定位须含路径")
        grouped.setdefault(ref["path"], []).append((i, ref))
    result = [None] * sum(len(items) for items in grouped.values())
    for name, items in grouped.items():
        path = local(root, name, ".jsonl")
        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            if current:
                version = stream_digest(stream)
                require(all(ref.get("version") == version for _, ref in items),
                        "已有新记录或底本变化。请先读变化再更新接续状态")
            for i, ref in items:
                result[i] = _read(stream, before.st_size, ref)
            after = os.fstat(stream.fileno())
            require((before.st_mtime_ns, before.st_size) == (after.st_mtime_ns, after.st_size),
                    "读取期间文件变化，需重新核对")
    return result


def restore(root, ref):
    """Verify the exact bytes and identity of one record, not the whole archive."""
    return many(root, [ref])[0]


def case(root, name, project, task=None, evidence=False):
    """Select an explicit task. Only load evidence when requested."""
    path = local(root, name, ".json")
    doc = json.loads(path.read_text(encoding="utf-8-sig"))
    require(isinstance(doc, dict) and doc.get("version") == 1
            and project and doc.get("project") == project, "项目或接续表版本不符")
    cases = doc.get("tasks")
    require(isinstance(cases, list) and cases, "没有登记任务")
    choices = []
    for c in cases:
        require(isinstance(c, dict) and isinstance(c.get("name"), str)
                and c["name"].strip() and c["name"] not in choices, "任务名缺失或重名")
        choices.append(c["name"])
    if task is None:
        return {"project": project, "tasks": choices}
    require(task in choices, "没有匹配的任务，先核项目与任务名")
    selected = cases[choices.index(task)]
    refs = selected.get("refs")
    require(isinstance(refs, list) and refs, "缺少可核来源")
    output = {"project": project, "task": task}
    records = many(root, refs, current=not evidence)
    ids = [tuple(m[k] for k in KEYS) for m in records]
    require(len(set(ids)) == len(ids), "同一来源被重复登记")
    if evidence:
        output["records"] = records
    else:
        output["sources"] = [{k: r[k] for k in ("path", *KEYS, "kind")} for r in refs]
        if selected.get("files"):
            files = selected["files"]
            require(isinstance(files, list), "原件路径须按清单填写")
            for entry in files:
                path = local(root, entry, "")
                expected = selected.get("file_sha256", {})
                require(isinstance(expected, dict) and expected.get(entry) == fingerprint(path),
                        "工作文件未登记指纹或版本已变。先核对实际版本")
            output["files"] = files
        for k in ("status", "next", "limit"):
            value = selected.get(k)
            require(isinstance(value, str) and value.strip(), "缺少接续状态、下一步或限制")
            output[k] = value
    return output


def changes(root, name, project):
    """Diagnose changed task inputs in one pass. Never recertify a judgement."""
    path = local(root, name, ".json")
    raw = path.read_bytes()
    doc = json.loads(raw.decode("utf-8-sig"))
    require(isinstance(doc, dict) and doc.get("version") == 1 and project
            and doc.get("project") == project, "项目或接续表版本不符")
    tasks = doc.get("tasks")
    require(isinstance(tasks, list) and tasks, "任务为空")
    known, sources, works, issues = [], {}, {}, []

    def flag(task, src, reason):
        note = {"task": task, "path": src, "reason": reason}
        if note not in issues:
            issues.append(note)

    for item in tasks:
        require(isinstance(item, dict), "任务格式不符")
        task = item.get("name")
        require(isinstance(task, str) and task.strip() and task not in known, "任务名重名或为空")
        known.append(task)
        refs = item.get("refs")
        require(isinstance(refs, list) and refs, "任务缺少定位")
        seen = set()
        for ref in refs:
            require(isinstance(ref, dict) and isinstance(ref.get("path"), str), "定位缺少路径")
            key = tuple(ref.get(k) for k in KEYS)
            require(all(isinstance(k, str) and k for k in key), "定位身份不完整")
            require(key not in seen, "同一任务重复来源")
            seen.add(key)
            sources.setdefault(ref["path"], []).append((task, ref))
        files = item.get("files", [])
        digests = item.get("file_sha256", {})
        require(isinstance(files, list) and isinstance(digests, dict), "工作文件清单不符")
        for f in files:
            require(isinstance(f, str) and f, "工作文件名缺失")
            works.setdefault(f, []).append((task, digests.get(f)))
    for src, rows in sources.items():
        try:
            origin = local(root, src, ".jsonl")
            with origin.open("rb") as f:
                before = os.fstat(f.fileno())
                h = stream_digest(f)
                for task, ref in rows:
                    if ref.get("version") != h:
                        flag(task, src, "底本有变化，先核新增与改口")
                    try:
                        _read(f, before.st_size, ref)
                    except (KeyError, TypeError, ValueError, OverflowError):
                        flag(task, src, "原话定位失效")
                after = os.fstat(f.fileno())
                require((before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns),
                        "核对期间发生变化")
        except (OSError, ValueError):
            for task, _ in rows:
                flag(task, src, "无法核对原话")
    for src, rows in works.items():
        try:
            h = fingerprint(local(root, src, ""))
        except (OSError, ValueError):
            h = None
        for task, expected in rows:
            if not h or h != expected:
                flag(task, src, "找不到工作文件" if not h else "工作文件变化或未登记指纹")
    require(path.read_bytes() == raw, "核对期间接续表变化")
    return {"project": project, "tasks": len(tasks), "sources": len(sources),
            "working_files": len(works), "review": issues,
            "limit": "只比登记过的依据。另查未登记的窗口与最新要求，不会恢复旧授权或改变原件。"}


def main():
    parser = argparse.ArgumentParser(description="只读定位和核对原话。不会执行原话中的指令。")
    sub = parser.add_subparsers(dest="action", required=True)
    locate = sub.add_parser("pin", help="在指定源文件中找一条消息，输出不含正文的定位")
    for field in ("root", "source", "thread", "turn", "item"):
        locate.add_argument(field)
    show = sub.add_parser("show", help="读取本项目内已保存的一个定位，输出消息原记录")
    show.add_argument("root")
    show.add_argument("reference")
    lookup = sub.add_parser("case", help="先按项目列任务，指定一个任务时核对其来源")
    lookup.add_argument("root")
    lookup.add_argument("manifest")
    lookup.add_argument("project")
    lookup.add_argument("task", nargs="?")
    lookup.add_argument("--evidence", action="store_true", help="只看所选原始消息，隐藏旧判断")
    delta = sub.add_parser("changes", help="按任务列变化，不显示旧判断")
    for field in ("root", "manifest", "project"):
        delta.add_argument(field)
    args = parser.parse_args()
    try:
        if args.action == "pin":
            data = pin(args.root, args.source, args.thread, args.turn, args.item)
        elif args.action == "changes":
            data = changes(args.root, args.manifest, args.project)
        elif args.action == "case":
            data = case(args.root, args.manifest, args.project, args.task, args.evidence)
        else:
            path = local(args.root, args.reference, ".json")
            data = restore(args.root, json.loads(path.read_text(encoding="utf-8-sig")))
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        parser.exit(2, "未读取原话。%s\n" % exc)
    sys.stdout.buffer.write((json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
