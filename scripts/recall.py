"""Read-only project trace. Only user messages are search anchors.

Preserve normal preflight ordering. Use explicit source references to verify later
changes, replies and files without borrowing context from another thread.
"""
import argparse
import json
import re
import sys
from pathlib import Path

if __package__:
    from . import preflight as pf
else:
    import preflight as pf

cases = pf.cases
require = pf.require
FINAL = ("final_answer", "export", "array")
ASSISTANT = ("assistant", "support_assistant")
# Only describe cues. These words neither authorize an action nor prove acceptance.
CUES = (
    ("停做线索", r"先停|暂停|不用做|先不做|取消|不要再|先别"),
    ("改口线索", r"改为|改成|改回|换成|不对|不是|只要|只需要|错了|少了|漏掉|而是"),
    ("追加线索", r"补充|另外|再加|再来|加一|多一|还有一|还有.{1,12}呢|也要"),
)


def cue(text):
    return [label for label, rule in CUES if re.search(rule, text)]


def permitted_form(row):
    raw = cases.body(row)
    value = pf.form_answer(raw)
    return raw if value is None else value


def point(src, pos, text_limit=115):
    obj = src.raw(pos)
    ref = src.refs[pos]
    result = {k: obj[k] for k in ("id", "kind", "time", "sha256", "phase", "turn")}
    text = permitted_form(obj)
    result.update(file=src.paths[ref[1]], line=ref[4], excerpt=text[:text_limit],
                  partial=text[:text_limit] != obj["text"])
    if obj["kind"] == "user":
        result["signals"] = cue(text)
    return result


def resolve(src, sid, mid, fingerprint=None):
    if fingerprint is not None:
        require(re.fullmatch("[a-f0-9]{64}", fingerprint), "需要完整的正文指纹")
    ids = [i for i, w in enumerate(src.windows) if w["id"] == sid]
    require(len(ids) == 1, "窗口不存在或不唯一")
    found = [i for i, ref in enumerate(src.refs)
             if ref[0] == ids[0] and ref[6] and
             (fingerprint is None or ref[5] == fingerprint) and src.raw(i)["id"] == mid]
    require(len(found) == 1 and src.raw(found[0])["kind"] == "user",
            "本人原话编号不存在、不唯一或指向其他角色")
    return found[0]


def follow(src, index, matched=(), verify=None):
    """A user can add tasks mid-turn. Keep later responses separate by source."""
    anchor = src.raw(index)
    require(anchor["kind"] == "user", "只从用户原话开始")
    wi = src.refs[index][0]
    finals, progress, other, next_user = [], None, False, None
    additions, related = [], []
    for j in range(index + 1, len(src.refs)):
        if src.refs[j][0] != wi:
            break
        row = src.raw(j)
        same = bool(anchor["turn"]) and row["turn"] == anchor["turn"]
        if row["kind"] == "user":
            if next_user is None:
                next_user = j
            if not same:
                break
            additions.append(j)
            continue
        if row["kind"] not in ASSISTANT:
            continue
        if anchor["turn"] and row["turn"] and not same:
            other = True
            continue
        if next_user is not None and not same:
            continue
        if row["phase"] in FINAL:
            finals.append(j)
        else:
            progress = j
        # A progress item may contain the actual file, even before a further task finishes.
        if same and (cases.named_outputs(row) or verify is not None and
                     (verify.links.get(row["thread"], {}).get(row["id"]) or
                      (row["id"], row["thread"], row["sha256"]) in verify.deliveries)):
            related.append(j)
    result = {"thread": anchor["thread"], "user": point(src, index, 170),
              "reply_status": "未见终答", "acceptance": "未推断",
              "through": src.windows[wi]["through"]}
    if verify is not None:
        result["input_files"], result["input_missing"] = verify.for_message(anchor)
    if finals:
        j = finals[-1]
        result["reply_status"] = "有终答" if anchor["turn"] and src.raw(j)["turn"] else "导出答复，轮次待核"
        result["reply"] = point(src, j)
        result["named_outputs"] = sorted(cases.named_outputs(src.raw(j)))[:6]
        if verify is not None:
            result["files"], result["missing"] = verify.for_message(src.raw(j))
        if len(finals) > 1:
            result["other_replies"] = [src.raw(i)["id"] for i in finals[:-1]]
    elif progress is not None:
        result["reply_status"] = "仅进度，未证实交付"
        result["progress_id"] = src.raw(progress)["id"]
    if additions:
        result["in_turn_followups"] = [src.raw(i)["id"] for i in additions]
        result["scope_note"] = "同轮另有请求。对照内容逐件确认归属，不能把最后的答复算给全部任务。"
    others = [i for i in related if not finals or i != finals[-1]]
    if others:
        result["other_outputs"] = []
        for i in others[:6]:
            item = point(src, i, 70)
            item["names"] = sorted(cases.named_outputs(src.raw(i)))[:6]
            if verify is not None:
                item["files"], item["missing"] = verify.for_message(src.raw(i))
            result["other_outputs"].append(item)
        if len(others) > 6:
            result["additional_output_ids"] = [src.raw(i)["id"] for i in others[6:]]
    if other:
        result["different_turn"] = True
    if next_user is not None:
        result["next_user"] = point(src, next_user, 86)
    later = max((i for i in matched if i > index and src.refs[i][0] == wi), default=None)
    if later is not None and later != next_user:
        result["later_same_query"] = point(src, later)
    return result


def trace(src, question="", *, thread=None, message=None, limit=2, verify=False,
          continuation=None, exact=False, files=False, fingerprint=None):
    """A bounded evidence path. No recency fill for a miss or automatic merge."""
    require(1 <= limit <= 5, "一次核对一至五条")
    anchor = None
    require(not fingerprint or message or continuation, "正文指纹只用于核对指定消息")
    if message or continuation:
        require(thread and bool(continuation) != bool(message), "指定原话需给准确窗口及唯一编号")
        anchor = resolve(src, thread, message or continuation, fingerprint)
    if message:
        require(not question, "按编号和按问题分别查")
        picked, matched, note = [anchor], [], None
    else:
        require(isinstance(question, str) and 0 < len(question.strip()) <= 500, "请输入明确的短问题")
        phrase = cases.normalize(question)
        ranked = src.rank(phrase, exact, thread)
        pins, note = [], None
        if not exact:
            try:
                pins, note = src.reviewed(phrase, thread)
            except (ValueError, KeyError, OSError, TypeError, AttributeError, RuntimeError, IndexError):
                note = "复盘定位需要复核，只用原话检索"
        matched = list(dict.fromkeys([i for i, _ in pins] + ranked))
        picked, seen = [], set()
        for i in matched:
            body = cases.normalize(permitted_form(src.raw(i)))
            if not exact and (not body or body in seen):
                continue
            picked.append(i)
            seen.add(body)
            if len(picked) >= limit:
                break
        # A verified reference supplied by the caller can fill a spare slot only.
        # Keep it separate from search hits. Never take a recent unrelated message.
    att = cases.Attachments(src.root, src.prefix, verify) if verify or files else None
    traces = [follow(src, i, matched, att) for i in picked]
    out = dict(project=src.project, matches=len(matched) if not message else 1,
               traces=traces, boundary="只限本项目。相邻和后文可换题，终答与文件不证明用户认可。")
    if continuation is not None and len(picked) < limit and anchor not in picked:
        out["explicit_reference"] = follow(src, anchor, matched, att)
    if note:
        out["review_warning"] = note
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("library", type=Path)
    ap.add_argument("--project", required=True)
    ap.add_argument("--cache", type=Path)
    ap.add_argument("--thread")
    ap.add_argument("--sha256", help="核对原话，避免打开无关底本")
    ap.add_argument("--continuation", help="明确同一任务时补查用户给定的原话编号")
    ap.add_argument("--verify-assets", action="store_true")
    ap.add_argument("--files", action="store_true", help="列已登记实物位置，未读正文")
    ap.add_argument("--limit", type=int, default=2)
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument("--id")
    how.add_argument("--task", action="append")
    how.add_argument("--query", action="append")
    args = ap.parse_args(argv)
    try:
        queries = args.task or args.query or [""]
        require(len(queries) <= 8, "同一项目一次最多八问")
        src = pf.Project(args.library, args.project, args.cache)
        data = [trace(src, q, thread=args.thread, message=args.id, limit=args.limit,
                      verify=args.verify_assets, continuation=args.continuation,
                      exact=bool(args.query), files=args.files, fingerprint=args.sha256) for q in queries]
        print(json.dumps(data[0] if len(data) == 1 else data, ensure_ascii=False))
        return 0 if any(d["traces"] or d.get("explicit_reference") for d in data) else 1
    except (ValueError, KeyError, OSError, AttributeError, TypeError, IndexError, RuntimeError) as e:
        print("未通过原文核对。", str(e) if type(e) is ValueError else "核对来源、窗口和权限。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
