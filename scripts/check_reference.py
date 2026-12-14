"""Compare an independently prepared reference list to observed evidence. No network."""
import json
import sys
from pathlib import Path


def load_unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"重复编号或字段 {key}")
        obj[key] = value
    return obj


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=load_unique)


def filled(value):
    return isinstance(value, str) and bool(value.strip())


def compare(requirements, observations):
    """Report omissions separately even when all measured outcomes passed."""
    if not isinstance(requirements, dict) or not requirements or not isinstance(observations, dict):
        raise ValueError("原要求须为非空对象，实测须为对象")
    issues = []
    for key, rule in requirements.items():
        if (not filled(key) or not isinstance(rule, dict) or not filled(rule.get("source"))
                or not filled(rule.get("expected"))):
            raise ValueError(f"请核对 {key} 的原文位置和应有值，均须为非空文本")
        row = observations.get(key)
        if not isinstance(row, dict):
            issues.append((key, "未检查"))
            continue
        for field, label in (("pending", "暂缓"), ("exception", "例外"), ("conflict", "冲突")):
            if field in row:
                issues.append((key, label + " " + str(row[field])))
        if not filled(row.get("evidence")) or not filled(row.get("actual")):
            issues.append((key, "缺少实际值或直接证据"))
        elif row["actual"] != rule["expected"]:
            issues.append((key, f"与原要求不同，查 {rule['source']}"))
    for key in observations.keys() - requirements.keys():
        issues.append((key, "原要求中没有该编号，核对范围"))
    return issues


def main(argv):
    if len(argv) != 2:
        print("用法 python scripts/check_reference.py 原要求.json 实测.json")
        return 2
    try:
        issues = compare(read(argv[0]), read(argv[1]))
    except (OSError, ValueError) as error:
        print(error)
        return 2
    for key, reason in issues:
        print(key, reason)
    if not issues:
        print("已登记项目逐项相符。还需对照原文检查覆盖范围及证据。")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
