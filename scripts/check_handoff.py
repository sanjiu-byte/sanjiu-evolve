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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="本机 JSON 文件或 - 代表标准输入")
    args = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(2_000_001) if args.file == "-" else Path(args.file).read_bytes()
        if len(raw) > 2_000_000:
            raise ValueError("请只列任务和出处，不要放入原件")
        result = check(json.loads(raw.decode("utf-8-sig")))
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        print(str(exc) if type(exc) is ValueError else "任务清单不可读，请核对文件和格式", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ready_to_close"] else 1


if __name__ == "__main__":
    sys.exit(main())
