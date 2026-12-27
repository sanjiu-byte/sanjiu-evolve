"""Offline continuity check. Never executes evidence or infers intent from keywords.

Pass a single JSON object on stdin. Inputs are a reviewed project sheet, a
chronological list of owner decisions and independently checked source locations.
Store records privately. This validates structure; verify what the owner meant
against the original conversation before creating a decision.
"""
import hashlib
import json
import sys


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 4096 and value.strip() == value


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf8")).hexdigest()


def pin(sheet, row):
    """Changing scope, wording, version or source invalidates approval."""
    data = {k: row[k] for k in ("id", "scope", "text")}
    data.update({k: sheet[k] for k in ("slug", "revision")})
    data["anchors"] = [
        [key, *[sheet["sources"][key][k] for k in ("thread", "id", "kind", "sha256")]]
        for key in row["source"]
    ]
    return digest(data)


def candidates(sheet):
    require(isinstance(sheet, dict) and label(sheet.get("slug"))
            and label(sheet.get("revision")), "缺项目或版本")
    require(isinstance(sheet.get("sources"), dict)
            and isinstance(sheet.get("conditions"), list), "缺原话定位或候选")
    table = {}
    for row in sheet["conditions"]:
        require(isinstance(row, dict) and all(label(row.get(k)) for k in ("id", "scope", "text"))
                and row["id"] not in table, "前提缺编号、范围、内容或编号重复")
        require(row.get("state", "pending") == "pending", "候选不可自行生效")
        refs = row.get("source")
        require(isinstance(refs, list) and refs and all(label(k) and k in sheet["sources"] for k in refs),
                "没有对应出处")
        for key in refs:
            s = sheet["sources"][key]
            require(isinstance(s, dict) and s.get("kind") in ("user", "assistant") and
                    all(label(s.get(k)) for k in ("thread", "id", "sha256")), "来源信息不完整")
        require(any(sheet["sources"][key]["kind"] == "user" for key in refs),
                "只有助手说法，不能列为用户前提")
        table[row["id"]] = row
    return table


def evaluate(sheet, records, verified, *, fresh):
    """Replay without mutating the original sheet or removing an old decision.

    verified maps an opaque receipt ID to a verified user source. Its choices
    bind the exact pin to one decision. Missing evidence never reactivates a
    previous approval. A rewrite needs a new candidate and its own receipt.
    """
    table = candidates(sheet)
    require(isinstance(records, list) and isinstance(verified, dict) and type(fresh) is bool,
            "确认历史或当前核对状态缺失")
    last = {}
    seen = set()
    for index, row in enumerate(records, 1):
        require(isinstance(row, dict) and type(row.get("seq")) is int and row["seq"] == index
                and row.get("slug") == sheet["slug"], "跨项目记录或确认次序有缺口")
        key = row.get("id")
        choice = row.get("choice")
        require(label(key) and label(row.get("receipt")) and label(row.get("pin"))
                and choice in ("accept", "once", "reject", "edit", "withdraw"), "选择须具体可追溯")
        pair = (row["receipt"], key)
        require(pair not in seen, "同一回执重复记入")
        seen.add(pair)
        last[key] = row
    result = {k: [] for k in ("active", "pending", "once", "reject", "edit", "withdraw", "check")}
    for key, item in table.items():
        row = last.get(key)
        if row is None:
            result["pending"].append(key)
            continue
        receipt = verified.get(row["receipt"])
        valid = (fresh and row["pin"] == pin(sheet, item) and isinstance(receipt, dict)
                 and receipt.get("kind") == "user" and label(receipt.get("thread"))
                 and receipt.get("id") == row["receipt"] and label(receipt.get("sha256"))
                 and isinstance(receipt.get("choices"), dict)
                 and receipt["choices"].get(row["pin"]) == row["choice"])
        state = row["choice"] if valid else "check"
        if state == "accept":
            result["active"].append({"id": key, "scope": item["scope"], "text": item["text"],
                                     "receipt": row["receipt"]})
        else:
            result[state].append(key)
    return result


def literal_sources(sheet, anchors):
    """Resolve only original user language for the selected task inputs."""
    table = candidates(sheet)
    require(isinstance(anchors, dict) and anchors, "需选出适用原词")
    result = []
    for key, term in anchors.items():
        require(key in table and isinstance(term, dict), "项目或条目不符")
        ref, phrase = term.get("ref"), term.get("phrase")
        require(label(ref) and ref in table[key]["source"] and label(phrase),
                "原词不对应当前条目")
        src = sheet["sources"][ref]
        require(src["kind"] == "user" and isinstance(src.get("quote"), str)
                and phrase in src["quote"], "原词须逐字来自指定的本人原话")
        result.append({
            "id": key, "scope": table[key]["scope"], "phrase": phrase,
            "ref": ref, "message": src["id"]})
    return result


def check_wording(sheet, anchors, draft):
    """An exact match cannot verify negation, authority or the meaning of a phrase."""
    require(isinstance(draft, str) and draft.strip(), "缺本次待核内容")
    result = {"found": [], "review": []}
    for item in literal_sources(sheet, anchors):
        result["found" if item["phrase"] in draft else "review"].append(item)
    return result


def plan(rows):
    """Return runnable work; do not block everything on an undecided branch.

    Dependency IDs must exist, be acyclic and be marked done before use. Priority
    and deadline are supplied by the operator from evidence, never arrival time.
    """
    require(isinstance(rows, list), "工作表应是列表")
    tasks = {}
    for r in rows:
        require(isinstance(r, dict) and label(r.get("id")) and r["id"] not in tasks
                and label(r.get("owner")) and label(r.get("source")) and label(r.get("target")),
                "任务需唯一编号、主责、出处和对象")
        require(r.get("state") in ("open", "choose", "pause", "done", "cancel", "verify")
                and type(r.get("priority", 0)) is int, "状态或优先级无效")
        require(isinstance(r.get("needs", []), list)
                and all(label(s) for s in r.get("needs", [])), "依赖须有编号")
        if r["state"] in ("pause", "cancel"):
            require(r.get("decision_by") == "user" and label(r.get("decision")), "停办须有本人依据")
        if r["state"] == "done":
            require(label(r.get("evidence")) and r["target"] == r.get("verified_target"),
                    "未核交付对象")
        elif r["state"] != "cancel":
            require(label(r.get("next")), "未交项须写下一步或恢复条件")
        if r["state"] == "choose":
            require(label(r.get("assessment")) and label(r.get("question")), "辅助意见需要判断和反问")
        tasks[r["id"]] = r
    waiting = set(tasks)
    while waiting:
        roots = {k for k in waiting if all(s in tasks and s not in waiting
                                           for s in tasks[k].get("needs", []))}
        require(roots, "缺少前置任务或依赖循环")
        waiting -= roots
    groups = {k: [] for k in ("ready", "choose", "pause", "blocked", "verify", "closed")}
    for key, r in sorted(tasks.items(), key=lambda e: (-e[1].get("priority", 0), e[0])):
        state = r["state"]
        if state in ("cancel", "done"):
            bucket = "closed"
        elif state in ("pause", "choose"):
            bucket = state
        elif any(tasks[s]["state"] != "done" for s in r.get("needs", [])):
            bucket = "blocked"
        else:
            bucket = "ready" if state == "open" else "verify"
        groups[bucket].append(key)
    return groups


def main():
    try:
        data = json.load(sys.stdin.buffer)
        result = evaluate(data["sheet"], data["records"], data["verified"], fresh=data["fresh"])
        if "anchors" in data or "draft" in data:
            result["wording"] = check_wording(data["sheet"], data["anchors"], data["draft"])
        if "work" in data:
            result["work"] = plan(data["work"])
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False) + "\n").encode("utf8"))
    except (KeyError, TypeError, ValueError, AttributeError, RecursionError) as exc:
        print("Cannot verify continuity:", str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
