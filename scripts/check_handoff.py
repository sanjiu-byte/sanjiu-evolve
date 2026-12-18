"""Check that a task handoff did not silently drop work or overstate evidence.

Read one local JSON value or stdin. Opaque source IDs only. Never runs or opens
evidence. A human or an authorized agent must still verify each underlying claim.
"""
import argparse
import json
import sys
from pathlib import Path

OPEN = {"待办", "进行中", "待确认", "受阻", "暂停"}
DONE = {"已交付", "已验收", "已取消", "被替代"}
STATES = OPEN | DONE


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 240 and value.strip() == value


def keyed(rows):
    if not isinstance(rows, list):
        raise ValueError("任务必须是列表")
    items = {}
    for row in rows:
        if not isinstance(row, dict) or not label(row.get("id")) or row["id"] in items:
            raise ValueError("任务编号缺失、重复或异常")
        if not label(row.get("target")) or not label(row.get("source")):
            raise ValueError("须说明本次验收对象和原始需求出处")
        items[row["id"]] = row
    return items


def check(doc):
    if not isinstance(doc, dict) or not label(doc.get("project")):
        raise ValueError("一次只检查一个明确项目")
    previous = keyed(doc.get("previous"))
    current = keyed(doc.get("current"))
    issues, pending = [], []
    if not previous and not current:
        raise ValueError("空表无法核验")
    for key, item in previous.items():
        if key not in current:
            issues.append([key, "上一轮任务漏列"])
            continue
        now = current[key]
        if (now["source"], now["target"]) != (item["source"], item["target"]):
            issues.append([key, "原需求或验收对象变化，请保留原项并另列新项"])
    for key, row in current.items():
        status = row.get("status")
        if not isinstance(status, str) or status not in STATES:
            issues.append([key, "任务状态不清"])
            continue
        if status in OPEN:
            pending.append(key)
            if not label(row.get("next")):
                issues.append([key, "缺下一步或恢复条件"])
        if status in {"已交付", "已验收"}:
            if not label(row.get("evidence")) or row.get("verified_target") != row["target"]:
                issues.append([key, "缺当前对象的交付证据，样例和其他版本不能代替"])
        if status in {"暂停", "已取消", "被替代", "已验收"}:
            if row.get("decision_by") != "user" or not label(row.get("decision")):
                issues.append([key, "须回查用户决定，不能用助手推断"])
        if status == "被替代":
            successor = row.get("by")
            if not label(successor) or successor not in current or current[successor].get("status") in (
                    "已取消", "被替代"):
                issues.append([key, "须直接指向仍有效的替代任务"])
    return {"project": doc["project"], "issues": issues, "pending": pending,
            "ready_to_close": not (issues or pending)}


# This check is advisory. No network, credentials, command execution or state writes.
TRIAL_STATES = {"未试", "局部", "受阻", "排除", "达标"}
PERSONAL_NEEDS = {"本人验证", "本人决定", "额外授权", "缺少原件"}


def before_ask(doc):
    """Separate a failed method from a requirement of the actual task."""
    if not isinstance(doc, dict) or not label(doc.get("target")):
        raise ValueError("须明确还欠哪个结果")
    checks = doc.get("checks")
    if not isinstance(checks, list):
        raise ValueError("checks 须列出做法及其依赖")
    dependencies, methods, waiting, matched = {}, set(), [], []
    blocked_evidence = set()
    for trial in checks:
        if not isinstance(trial, dict) or not all(label(trial.get(k)) for k in ("via", "needs", "state")):
            raise ValueError("做法、依赖或状态缺失")
        via, dep, state = trial["via"], trial["needs"], trial["state"]
        if via in methods or state not in TRIAL_STATES:
            raise ValueError("请合并同一做法的最新实测并核对状态")
        methods.add(via)
        if state == "未试":
            waiting.append(via)
            continue
        if not label(trial.get("evidence")):
            raise ValueError("须说明实际结果或排除依据")
        if state == "达标":
            if trial.get("verified_target") != doc["target"]:
                raise ValueError("必须核对本次目标，不能以别的对象代替")
            matched.append(via)
        elif state == "局部":
            waiting.append(via)
        elif state == "受阻":
            dependencies.setdefault(dep, []).append(via)
            blocked_evidence.add(trial["evidence"])

    shared = [dep for dep, uses in dependencies.items() if len(uses) > 1]
    need = doc.get("need")
    if matched:
        action = "继续交付"
    elif waiting:
        action = "继续实测"
    elif (isinstance(need, dict) and need.get("target") == doc["target"]
          and label(need.get("kind")) and need["kind"] in PERSONAL_NEEDS
          and all(label(need.get(k)) for k in ("why", "evidence", "minimum"))
          and need["why"] not in blocked_evidence and need["why"] != need["evidence"]):
        action = "只询问必要条件"
    else:
        action = "核查其他条件"
    return {"action": action, "shared_dependencies": shared, "to_test": waiting,
            "verified_by": matched, "ask_user": action == "只询问必要条件"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="本机 JSON 文件或 - 代表标准输入")
    parser.add_argument("--before-ask", action="store_true", help="检查把操作交给用户前是否还有可试条件")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(2_000_001) if args.file == "-" else Path(args.file).read_bytes()
        if len(raw) > 2_000_000:
            raise ValueError("请只列任务和出处，不要放入原件")
        doc = json.loads(raw.decode("utf-8-sig"))
        result = before_ask(doc) if args.before_ask else check(doc)
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(str(exc) if type(exc) is ValueError else "任务清单不可读，请核对文件和格式", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    if args.before_ask:
        return 0 if result["action"] in {"继续交付", "只询问必要条件"} else 1
    return 0 if result["ready_to_close"] else 1


if __name__ == "__main__":
    sys.exit(main())
