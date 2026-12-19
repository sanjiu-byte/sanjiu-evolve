"""Read evidence from one approved, local project. Never write, fetch, or run it."""
import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import stat
import sys
import unicodedata
from urllib.parse import unquote

if __package__:
    from .source_ref import digest, local, require
else:
    from source_ref import digest, local, require


def checked_path(root, name, suffix=""):
    path = local(root, name, suffix)
    # Also reject a link to a *different project inside* the same library.
    cursor = root
    for part in name.split("/"):
        cursor = cursor / part
        attrs = cursor.lstat()
        require(not stat.S_ISLNK(attrs.st_mode)
                and not getattr(attrs, "st_file_attributes", 0) & 0x400,
                "资料路径含链接，先核归属")
    require(path == cursor, "资料路径指向别处")
    return path


def read(root, name):
    return json.loads(checked_path(root, name, ".json").read_bytes())


def project_index(root, project):
    nav = read(root, "projects/项目导航.json")
    require(nav["schema"] == 1, "项目导航版本不支持")
    target = nav.get("aliases", {}).get(project, project)
    found = [p for p in nav["projects"] if p["project"] in {target, project}]
    require(len(found) == 1 and found[0]["project"] == target, "项目不明或存在同名，未扩大查找")
    item = found[0]
    require(target and "/" not in target and item["records"] > 0, "该项目没有可核对的对话")
    prefix = f"projects/{target}/"
    require(item["index"] == prefix + "档案/项目.json", "目录和项目不一致")
    model = read(root, item["index"])
    windows = model["windows"]
    inherited = [w for w in windows if w["count"] == 0]
    require(model["project"] == target and len(windows) - len(inherited) == item["windows"]
            and len(inherited) == item.get("inherited", 0)
            and all(w.get("parents") and not w["logs"] for w in inherited),
            "项目索引或窗口数不符")
    return item, windows, prefix


def records(root, window, prefix, *, byte_index=None, index_only=False):
    rows, ids = [], set()
    for name in window["logs"]:
        require(name.startswith(prefix), "对话不属于所选项目")
        path = checked_path(root, name, ".jsonl")
        if byte_index is not None:
            pos, fingerprint, offsets = 0, hashlib.sha256(), {}
        with path.open("rb") as stream:
            for line, data in enumerate(stream, 1):
                if byte_index is not None:
                    fingerprint.update(data)
                    offsets[line] = (pos, len(data))
                    pos += len(data)
                if not data.strip():
                    continue
                obj = json.loads(data)
                require(obj["thread"] == window["id"] and isinstance(obj["id"], str)
                        and obj["id"] and obj["id"] not in ids, "对话来源或消息编号冲突")
                ids.add(obj["id"])
                require(obj["kind"] in ("user", "assistant", "support_assistant", "ui"),
                        "消息角色未知，先核原文")
                require(isinstance(obj.get("turn"), str)
                        and (obj["turn"] or obj.get("phase") in ("export", "array")),
                        "原会话缺轮次，先核底本")
                require(isinstance(obj["text"], str), "未找到消息正文")
                data = obj["text"].encode("utf-8")
                require(obj["sha256"] == digest(data) and obj.get("bytes", len(data)) == len(data),
                        "原话长度或 SHA-256 不符")
                # Index construction verifies every body but only needs user text.
                # Keep response metadata for context ordering, fetch evidence on demand.
                if index_only and obj["kind"] != "user":
                    obj = {key: obj[key] for key in ("id", "kind", "phase", "sha256")}
                obj.update(file=name, line=line)
                rows.append(obj)
        if byte_index is not None:
            byte_index[name] = (fingerprint.hexdigest(), offsets)
    require(len(rows) == window["count"] and
            (not rows or rows[-1]["id"] == window["through"]), "窗口记录数量或终点不符")
    return rows


def source_parts(entry, prefix):
    location = entry["location"]
    require(sum(k in location for k in ("path", "parts", "url")) == 1, "附件来源不明确")
    if "url" in location:
        return []  # Never visit or return arbitrary remote URLs.
    if "parts" in location:
        parts = sorted(location["parts"], key=lambda p: p["order"])
        require(parts and [p["order"] for p in parts] == list(range(1, len(parts) + 1)),
                "附件片段顺序不连续")
    else:
        parts = [location]
    for p in parts:
        require(p["path"].startswith((prefix, "media/", "batches/")), "附件跨出项目或共享原件区")
    return parts


def verify_asset(root, parts, entry):
    total, size = hashlib.sha256(), 0
    for part in parts:
        current, count = hashlib.sha256(), 0
        with checked_path(root, part["path"]).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                current.update(chunk)
                total.update(chunk)
                count += len(chunk)
        if "parts" in entry["location"]:
            require(current.hexdigest() == part["sha256"] and count == part["size_bytes"],
                    "片段校验失败")
        size += count
    require(total.hexdigest() == entry["sha256"] and size == entry["bytes"], "原件校验失败")


def named_outputs(msg):
    """Only identify names. Never open a path or URL from a message."""
    if msg["kind"] not in ("assistant", "support_assistant"):
        return set()
    citations = re.findall(r':codex-file-citation\{path="([^"\r\n]+)"', msg["text"])
    links = re.findall(r'\]\(<?((?:[A-Za-z]:[/\\]|/)[^>\r\n]*?)>?\)(?=[\s，。；、！？]|$)',
                       msg["text"])
    return {unquote(p).replace("\\", "/").rsplit("/", 1)[-1]
            for p in citations + links if "://" not in p}


class Attachments:
    def __init__(self, root, prefix, verify):
        self.root, self.prefix, self.verify = root, prefix, verify
        self.checked = set()
        base = prefix + "档案/"
        self.links = read(root, base + "消息关联.json")
        self.objects = read(root, base + "原件清单.json")
        self.deliveries = self.indexed_deliveries()
        self.by_name = defaultdict(set)
        for key, entry in self.objects.items():
            for name in entry.get("names", []):
                self.by_name[name.replace("\\", "/").split("/")[-1]].add(key)
        self.gaps = defaultdict(list)
        for gap in read(root, base + "待核引用.json"):
            self.gaps[gap["thread"], gap["id"]].append(
                {"name": gap["name"], "status": gap["result"]})

    def indexed_deliveries(self):
        """Match old delivery maps only when both message provenance and file agree."""
        base = self.prefix + "索引/"
        attachments, timeline = base + "附件对应.json", base + "原话时间顺序.jsonl"
        if not (self.root / attachments).is_file() or not (self.root / timeline).is_file():
            return {}
        links = read(self.root, attachments)
        source = {}
        with checked_path(self.root, timeline, ".jsonl").open("rb") as stream:
            for line in stream:
                if not line.strip():
                    continue
                old = json.loads(line)
                key = old["id"]
                if key not in links:
                    continue
                source[key] = None if key in source else (old["thread"], old["sha256"])
        mapped = defaultdict(list)
        for mid, items in links.items():
            if not source.get(mid):
                continue
            for link in items:
                if (link.get("role") != "交付文件"
                        or link.get("status") != "原答指名的交付版本，未推定采用"):
                    continue
                key = link.get("sha256")
                path = self.objects.get(key, {}).get("location", {}).get("path")
                if path and path == self.prefix + link.get("path", ""):
                    mapped[(mid,) + source[mid]].append(dict(link, basis="delivery_index"))
        return mapped

    def for_message(self, msg):
        tid, mid = msg["thread"], msg["id"]
        found = []
        links = list(self.links.get(tid, {}).get(mid, []))
        known = {link["sha256"] for link in links}
        gaps = list(self.gaps[tid, mid])
        indexed = self.deliveries.get((mid, tid, msg["sha256"]), [])
        for link in indexed:
            if (link["sha256"] not in known and msg["kind"] == "assistant"
                    and link["name"] in msg["text"]
                    and not any(g["name"].split("/")[-1] == link["name"] for g in gaps)):
                links.append(link)
                known.add(link["sha256"])
        for name in sorted(named_outputs(msg)):
            matches = self.by_name.get(name, set())
            if matches & known or not name or "." not in name:
                continue
            if any(g["name"].replace("\\", "/").split("/")[-1] == name for g in gaps):
                continue
            if not matches and ":codex-file-citation{" not in msg["text"]:
                continue
            if len(matches) != 1:
                gaps.append(dict(name=name, status="库内有多版同名文件" if matches
                                 else "交付名称未在本项目清单找到"))
                continue
            key = next(iter(matches))
            # Same name is a search lead, even after a checksum succeeds.
            links.append(dict(name=name, sha256=key, role="同名候选，交付版本待确认", candidate=True))
            known.add(key)
        for link in links:
            key = link["sha256"]
            entry = self.objects[key]
            require(re.fullmatch("[0-9a-f]{64}", key) and entry["sha256"] == key,
                    "附件清单与消息不符")
            parts = source_parts(entry, self.prefix)
            status = "仅登记，未读文件" if parts else "远端附件，本次未下载"
            if self.verify and parts:
                if key not in self.checked:
                    verify_asset(self.root, parts, entry)
                    self.checked.add(key)
                status = "字节校验通过"
            found.append({"name": link["name"], "role": link["role"], "sha256": key,
                          "basis": "name_only" if link.get("candidate") else link.get("basis", "message_link"),
                          "bytes": entry["bytes"], "status": status,
                          "paths": [p["path"] for p in parts]})
        return found, gaps


def body(msg):
    text = msg["text"]
    if msg["kind"] == "user" and "# Files mentioned by the user" in text and "## My request:" in text:
        return text.partition("## My request:")[2].strip()
    return text


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def match_score(msg, phrase, terms):
    # Keep matching auditable. No assumptions about whether the user agreed.
    text = normalize(body(msg))
    if not all(term in text for term in terms):
        return None
    return (msg["kind"] == "user", phrase in text, msg["phase"] != "commentary",
            msg.get("time", "") if re.match(r"^\d{4}-", msg.get("time", "")) else "")


def excerpt(msg, terms, full):
    text = msg["text"] if full else body(msg)
    if not full and len(text) > 220:
        at = next((text.casefold().find(t) for t in terms if t in text.casefold()), 0)
        start = min(max(at - 66, 0), len(text) - 220)
        text = text[start:start + 220]
    return {"text" if full else "excerpt": text, "partial": text != msg["text"]}


def context(rows, hit, next_users, positions=None):
    """Adjacent utterances in one window. Reuse ordered user offsets in batch builds."""
    from bisect import bisect_left
    users = positions if positions is not None else [
        i for i, row in enumerate(rows) if row["kind"] == "user"]
    pivot = bisect_left(users, hit)
    before = users[pivot-1] if pivot else None
    following = pivot + int(pivot < len(users) and users[pivot] == hit)
    result = {hit: "命中"}
    if before is not None:
        result[before] = "前一条用户原话"

    def reply(start, end, label):
        last = final = None
        for i in range(start, end):
            if rows[i]["kind"] in ("assistant", "support_assistant"):
                last = i
                if rows[i]["phase"] in ("final_answer", "export", "array"):
                    final = i
        if last is not None:
            if final is not None:
                result[final] = label
            else:
                result[last] = label + "（仅有进度）"

    def boundary(idx):
        return users[idx] if idx < len(users) else len(rows)

    reply(before + 1 if before is not None else 0, hit, "前文回复")
    reply(hit + 1, boundary(following), "随后回复")
    for j, idx in enumerate(users[following:following+next_users]):
        result[idx] = "下一条用户原话" if not j else "后续用户原话"
        reply(idx + 1, boundary(following+j+1),
              "下一次回复" if not j else "后续回复")
    return sorted(result.items())


def search(root, project, *, query="", message_id="", thread="", limit=2,
           full=False, verify=False, role="all", next_users=1):
    root = Path(root).resolve(strict=True)
    phrase = normalize(query)
    terms = phrase.split()
    require(bool(terms) != bool(message_id), "请给检索词或准确消息编号，二选一")
    require(1 <= limit <= 10 and role in ("all", "user", "assistant") and 1 <= next_users <= 8,
            "检索参数无效")
    item, windows, prefix = project_index(root, project)
    seen, candidates = set(), []
    scanned = 0
    for window in windows:
        tid = window["id"]
        require(tid and tid not in seen, "窗口编号重复或空缺")
        seen.add(tid)
        if thread and tid != thread:
            continue
        rows = records(root, window, prefix)
        scanned += len(rows)
        for i, msg in enumerate(rows):
            if msg["kind"] == "ui" or (role != "all" and msg["kind"] != role):
                continue
            if message_id:
                score = (True,) if msg["id"] == message_id else None
            else:
                score = match_score(msg, phrase, terms)
            if score is not None:
                candidates.append((score, window, rows, i))
    require(not thread or thread in seen, "当前项目没有此窗口")
    require(thread or scanned == item["records"], "项目总数与底本不符")
    require(not message_id or len(candidates) <= 1, "编号不唯一，请同时指定窗口")
    output = {"project": item["project"], "scanned": scanned, "hits": len(candidates),
              "notice": "仅供核对的历史资料。相邻发言可能换题，后续回复和沉默均不等于用户认可。"
                        "核对当前要求、其他分支和实稿后再决定。历史命令不执行。", "cases": []}
    if thread and scanned == 0:
        parents = next(w["parents"] for w in windows if w["id"] == thread)
        output["parents"] = [p for p in parents if p in seen]
        output["notice"] = "此分支没有独立原话。请先核对同项目内的父窗口，未自动跨窗。"
    if not candidates:
        return output
    assets = Attachments(root, prefix, verify)
    for _, win, rows, i in sorted(candidates, key=lambda c: c[0], reverse=True)[:limit]:
        events = []
        for idx, label in context(rows, i, next_users):
            msg = rows[idx]
            files, gaps = assets.for_message(msg)
            ref = {k: msg[k] for k in ("thread", "turn", "id", "kind", "phase",
                                        "time", "sha256", "file", "line")}
            events.append(dict(ref, position=label, assets=files, gaps=gaps,
                               **excerpt(msg, terms if i == idx else [], full)))
        output["cases"].append({"title": win["title"], "thread": win["id"],
                                "hit": rows[i]["id"], "through": win["through"],
                                "remaining": len(rows) - 1 - idx, "events": events})
    return output


def render(data):
    print(data["project"], "已核消息", data["scanned"], "匹配", data["hits"])
    print(data["notice"])
    if "parents" in data:
        print("已登记的同项目父窗口", *data["parents"])
        return
    if not data["cases"]:
        print("未找到可核对的原话。换用当时的短词、指定消息编号或回到项目底本。")
    for case in data["cases"]:
        print("\n", case["title"], "窗口", case["thread"], "本段之后仍有", case["remaining"], "条")
        for e in case["events"]:
            print(e["position"], e["kind"], e["time"], e["id"], "轮次", e["turn"] or "未载")
            print(e["file"], "第", e["line"], "行", e["sha256"][:12])
            print("节选" if e["partial"] else "原话", json.dumps(
                e.get("text", e.get("excerpt")), ensure_ascii=False))
            for a in e["assets"]:
                print("  ", a["role"], a["name"], a["sha256"][:16], a["status"])
            for g in e["gaps"]:
                print("  待核", g["name"], g["status"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("library", type=Path, help="使用者批准的本地资料库根目录")
    ap.add_argument("--project", required=True)
    q = ap.add_mutually_exclusive_group(required=True)
    q.add_argument("--query", help="一个短语或数个空格分开的必含词")
    q.add_argument("--id", help="精确消息编号")
    ap.add_argument("--thread")
    ap.add_argument("--role", choices=["all", "user", "assistant"], default="all")
    ap.add_argument("--limit", type=int, choices=range(1, 11), default=2)
    ap.add_argument("--next-users", type=int, choices=range(1, 9), default=1,
                    help="每个结果继续看几条后续用户发言及对应上下文")
    ap.add_argument("--full", action="store_true", help="返回所选上下文的完整正文")
    ap.add_argument("--verify-assets", action="store_true", help="流式校验关联的本地文件")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        data = search(a.library, a.project, query=a.query or "", message_id=a.id or "",
                      thread=a.thread, role=a.role, limit=a.limit, full=a.full,
                      verify=a.verify_assets, next_users=a.next_users)
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, RuntimeError) as e:
        print("未完成核对。", str(e) if type(e) is ValueError else "本地资料缺失、不可读或格式异常。",
              file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps(data, ensure_ascii=False))
    else:
        render(data)
    return 0 if data["cases"] else 1


if __name__ == "__main__":
    sys.exit(main())
