# -*- coding: utf-8 -*-
"""仅按同一来源下的稳定 ID 比较两份侧栏快照，仅输出到终端。"""
import argparse
import collections
import json
from pathlib import Path
import re
import sys
import unicodedata
sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parent
BUILTIN = {"pinned", "chats", "projects", "threads", "agents"}


def reject_duplicate_keys(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("JSON 里出现重复字段，请先核原件")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=reject_duplicate_keys)


def id_list(value, field):
    if not isinstance(value, list) or not all(
            isinstance(x, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", x) for x in value):
        raise ValueError(field + " 必须是同一来源的纯 ID 数组，不能放标题、链接或复合键")
    return value


def normalized_name(name):
    return unicodedata.normalize("NFKC", name).strip().casefold()


def snapshot(data):
    if not isinstance(data, dict) or not isinstance(data.get("sections"), list):
        raise ValueError("快照需要 sections 数组")
    if "sourceId" in data:
        source = data["sourceId"]
        if not isinstance(source, str) or not source.strip():
            raise ValueError("来源代称必须是非空字符串")
    complete = data.get("sectionsComplete", False)
    if not isinstance(complete, bool):
        raise ValueError("sectionsComplete 只接受 JSON 布尔值")
    rows, owners, by_name = {}, collections.defaultdict(list), collections.defaultdict(list)
    for row in data["sections"]:
        if not isinstance(row, dict):
            raise ValueError("分区条目必须是对象")
        sid, name = row.get("sectionId"), row.get("name")
        id_list([sid], "sectionId")
        if sid in rows:
            raise ValueError("分区 ID 重复，停止推断 " + sid)
        if not isinstance(name, str) or not name.strip():
            raise ValueError("分区名缺失")
        members = id_list(row.get("ids"), "ids")
        rows[sid] = {"sectionId": sid, "name": name, "ids": members}
        if sid not in BUILTIN:
            by_name[normalized_name(name)].append(sid)
        for pos, tid in enumerate(members, 1):
            owners[tid].append((sid, pos))
    marked = set(id_list(data.get("unassignedIds", []), "unassignedIds"))
    seen = set(id_list(data.get("visibleIds", []), "visibleIds"))
    if marked & owners.keys():
        raise ValueError("同一 ID 既被列入分区又标为未归类，请重新核快照")
    # 当前列表可能只含部分分区。除非核齐且单列置顶，不能把可见推断为未归类。
    ready = marked.copy() if "pinned" in rows else set()
    if complete and "pinned" in rows:
        ready.update(seen - owners.keys())
    return {"rows": rows, "owners": owners, "by_name": by_name,
            "complete": complete, "seen": seen | marked | owners.keys(), "ready": ready,
            "custom": [sid for sid in rows if sid not in BUILTIN],
            "pins": set(rows.get("pinned", {}).get("ids", [])),
            "sorting": data.get("sorting"), "at": data.get("at")}


def overview(s):
    return {"快照时间": s["at"], "自定义区数": len(s["custom"]),
            "唯一聊天数": len(s["owners"]), "置顶数": len(s["pins"]),
            "置顶已列": "pinned" in s["rows"], "完整性声明": s["complete"],
            "已核未归类数": len(s["ready"]), "排序偏好": s["sorting"],
            "空分区": [k for k in s["custom"] if not s["rows"][k]["ids"]],
            "同名多区": [v for v in s["by_name"].values() if len(v) > 1],
            "重复归属": {k:v for k,v in s["owners"].items() if len(v)>1},
            "顺序": list(s["rows"])}


def plan(reference, current=None, names=None):
    s = snapshot(reference)
    names = {} if names is None else names
    if not isinstance(names, dict) or any(not isinstance(x, str) for x in names.values()):
        raise ValueError("键名应为聊天 ID 到标题的 JSON 对象")
    result = {"模式": "只读盘点" if current is None else "只读比对", "基准": overview(s),
              "已附标题数": len(names.keys() & s["owners"].keys()), "分区": [],
              "可补": [], "不可判": [], "保护": [], "区内顺序建议": [],
              "区序建议": [], "独立分区": [], "置顶对照": {}}
    if current is None:
        result["分区"] = list(s["rows"].values())
        return result
    t = snapshot(current)
    if reference.get("sourceId") != current.get("sourceId"):
        raise ValueError("快照来源不同或仅一端声明来源，请先核对窗口身份")
    result["现状"] = overview(t)
    before, now = s["rows"], t["rows"]
    result["置顶对照"] = {
        "基准": before.get("pinned", {}).get("ids"),
        "现状": now.get("pinned", {}).get("ids"),
        "处理": "只核差异，绝不操作置顶"}
    result["独立分区"] = [now[k] for k in t["custom"] if k not in before]
    protected = s["pins"] | t["pins"]
    # 置顶不发起任何操作。原来置顶的聊天在现状里缺席也不是待补项。
    for tid in sorted(protected):
        result["保护"].append({"id": tid, "原因": "任一快照置顶",
                              "基准位置": s["owners"].get(tid, []),
                              "现状位置": t["owners"].get(tid, [])})
    for sid in s["custom"]:
        old, new = before[sid], now.get(sid)
        key = normalized_name(old["name"])
        same = t["by_name"].get(key, [])
        targets = old["ids"]
        actual = new["ids"] if new else []
        actual_set, target_set = set(actual), set(targets)
        common = [x for x in targets if x in actual_set]
        actual_common = [x for x in actual if x in target_set]
        extra = [x for x in actual if x not in target_set]
        reason = None
        if not new:
            if same or len(s["by_name"][key]) > 1:
                reason = "同名仍需核区 ID，禁止按名字合并或重复建区"
            elif not t["complete"] or "pinned" not in now:
                reason = "区 ID 缺席，尚未核齐现状和置顶"
            elif not targets:
                reason = "基准为空区，仅保留建区意图，需人工确认"
            elif not any(x in t["ready"] and x not in protected and
                         len(s["owners"][x]) == 1 for x in targets):
                reason = "区 ID 缺席，没有可证明未归类的可补成员"
            else:
                reason = "缺区候选，需授权建区并核实返回的新 ID 后重比"
            result["不可判"].append({"sectionId":sid, "原因":reason, "同名区ID":same})
        row = {"sectionId":sid, "name":old["name"], "现名":new["name"] if new else None,
               "同名区ID":same, "状态":reason or ("同 ID 改名，保留现名" if old["name"]!=new["name"] else "同 ID"),
               "基准位":s["custom"].index(sid)+1,
               "现位":t["custom"].index(sid)+1 if new else None,
               "基准顺序":targets, "现状顺序":actual, "多出保留":extra,
               "相对排位不同":common!=actual_common, "同区数":len(common)}
        result["分区"].append(row)
        ambiguous = {x for x in actual_set | target_set if len(s["owners"].get(x, []))>1
                     or len(t["owners"].get(x, []))>1}
        for rank, tid in enumerate(targets, 1):
            if tid in protected:
                continue
            entry = {"sectionId":sid, "目标位":rank, "id":tid,
                     "现状位置":t["owners"].get(tid, [])}
            if tid in names:
                entry["标题仅展示"] = names[tid]
            if tid in ambiguous:
                why = "重复归属或重复 ID"
            elif tid in actual_set:
                continue
            elif tid in t["owners"]:
                entry["原因"] = "当前在别区，不抢占"
                result["保护"].append(entry)
                continue
            elif tid not in t["seen"]:
                why = "当前可见范围未证实同 ID，标题不能替代"
            elif tid not in t["ready"]:
                why = "仅证实可见，归属不明"
            elif "pinned" not in before:
                why = "基准置顶未核齐"
            elif reason:
                why = reason
            elif ambiguous or protected.intersection(actual_set):
                why = "目标区涉及重复 ID 或置顶，暂停排位"
            else:
                # 按基准从前到后处理。连续缺失可共用下一位已存在的锚点。
                entry["beforeThreadId"] = next((x for x in targets[rank:] if x in actual_set), None)
                entry["说明"] = "只补归属，现有成员相对顺序仍有差异" if common!=actual_common else "不移动现有成员"
                result["可补"].append(entry)
                continue
            entry["原因"] = why
            result["不可判"].append(entry)
        if ("pinned" in before and "pinned" in now and new and common != actual_common and actual_set == target_set and not ambiguous
                and not protected.intersection(target_set)):
            result["区内顺序建议"].append({"sectionId":sid, "threadIds":targets})
    # 全部分区 ID 一致才有可能安全重排。保留内置区现有槽位，不折叠外部区。
    if (t["custom"] != s["custom"] and set(t["custom"]) == set(s["custom"])
            and t["complete"] and "pinned" in now and "pinned" in before):
        desired = iter(s["custom"])
        result["区序建议"] = [k if k in BUILTIN else next(desired) for k in now]
    result["核对项"] = {"自定义区序差异": s["custom"] != t["custom"],
                       "排序偏好差异":s["sorting"]!=t["sorting"],
                       "置顶差异":result["置顶对照"]["基准"]!=result["置顶对照"]["现状"],
                       "重名不作匹配":True}
    return result


def selftest():
    def layout(*args, **extra):
        return {"sections":[{"sectionId":sid,"name":name,"ids":ids}
                            for sid,name,ids in args], **extra}
    count = 0
    def check(ok, msg):
        nonlocal count
        if not ok:
            raise ValueError("自测失败 " + msg)
        count += 1
    pin=("pinned","置顶",["p"])
    a=("s","工作",["x","y","z"])
    b=("t","设计",["k"])
    base=layout(pin,a,b)
    check(plan(base)["基准"]["唯一聊天数"]==5, "盘点")
    check(not plan(base,base)["可补"] and not plan(base,base)["不可判"],"幂等")
    empty=layout(pin,("s","工作",[]),sectionsComplete=True)
    check(not plan(base,empty)["可补"],"换号无可见线程")
    same_title=layout(pin,("s","工作",["other"]),visibleIds=["other"],sectionsComplete=True)
    check(not plan(base,same_title,{"x":"负责人","other":"负责人"})["可补"],"同名聊天")
    same=layout(pin,("u","工作",[]),("v"," 工作 ",[]),unassignedIds=["x"])
    check(not plan(base,same)["可补"] and plan(base,same)["现状"]["同名多区"]==[["u","v"]],"同名多区")
    check(not plan(layout(pin,("s","空",[])),layout(pin,sectionsComplete=True))["可补"],"空区")
    check(not plan(base,layout(pin,("s","工作",[]),visibleIds=["y"]))["可补"],"不完整现状")
    check(not plan(base,layout(("s","工作",[]),visibleIds=["y"],sectionsComplete=True))["可补"],"未核置顶")
    add=plan(base,layout(pin,("s","改名",["z"]),visibleIds=["x","y"],sectionsComplete=True))
    check([(q["id"],q["beforeThreadId"]) for q in add["可补"]]==[("x","z"),("y","z")],"顺序锚点")
    check(plan(base,layout(pin,("s","工作",["x","y"]),unassignedIds=["z"]))["可补"][0]["beforeThreadId"] is None,"末尾")
    ext=plan(base,layout(pin,("s","工作",["z","y"]),("q","独立",["x"]),b,sectionsComplete=True))
    check(not ext["可补"] and not ext["区序建议"] and len(ext["独立分区"])==1,"不动独立区")
    changed=plan(base,layout(("pinned","置顶",["x"]),("s","工作",["p","y","z"]),b))
    check(not changed["可补"] and {i["id"] for i in changed["保护"]}=={"p","x"},"双向保护置顶")
    sorted_plan=plan(base,layout(pin,b,("s","工作",["y","z","x"]),sectionsComplete=True))
    check(sorted_plan["区内顺序建议"][0]["threadIds"]==["x","y","z"] and
          sorted_plan["区序建议"]==["pinned","s","t"],"完整排位")
    extra=plan(base,layout(pin,("s","工作",["y","z","x","other"]),b))
    check(not extra["区内顺序建议"] and extra["分区"][0]["多出保留"]==["other"],"多出保留")
    check(not plan(base,layout(pin,("s","工作",["x","x"]),unassignedIds=["z"]))["可补"],"重复 ID")
    q=plan(base,layout(pin,unassignedIds=["x"],sectionsComplete=True))
    check(not q["可补"] and "缺区候选" in q["不可判"][0]["原因"],"缺区候选")
    check(not plan(base,layout(("s","工作",[]),unassignedIds=["x"]))["可补"],"未声明置顶仍须保护")
    check(not plan(base,layout(pin,a,("t","设计",[]),visibleIds=["k"],sectionsComplete=False))["可补"],"局部可见")
    check(not plan(base,layout(pin,b,a))["区序建议"],"未核齐不重排")
    for obj in (layout(pin,a,a),layout(pin,a,unassignedIds=["x"]),layout(("s","工作",["某某标题"]))):
        try:
            plan(base,obj)
        except ValueError:
            check(True,"非法输入")
        else:
            check(False,"未拒绝歧义输入")
    print(f"自测通过 {count} 项。仅内存样例，未连接侧栏。")


def main():
    parser=argparse.ArgumentParser(description="用稳定 ID 只读核对分区，默认读取脚本旁的布局.json。")
    parser.add_argument("path",nargs="?",type=Path,help="基准布局文件")
    parser.add_argument("--布局","--基准",type=Path,help="指定基准布局文件")
    parser.add_argument("--现状",type=Path,help="另存的当前布局，不会访问真实侧栏")
    parser.add_argument("--键名",type=Path,help="仅作显示的聊天标题表")
    parser.add_argument("--自测",action="store_true",help="仅在内存中运行安全测试")
    parser.add_argument("--json","--详细",action="store_true",help="向终端输出完整 JSON 比对计划")
    args=parser.parse_args()
    if args.自测:
        selftest()
        return
    if args.path and args.布局:
        parser.error("基准文件只能指定一次")
    base=args.布局 or args.path or ROOT/"布局.json"
    keys=args.键名 or base.with_name("键名.json")
    names=read_json(keys) if args.键名 or keys.is_file() else {}
    current=read_json(args.现状) if args.现状 else None
    if args.现状 and not isinstance(current,dict):
        raise ValueError("现状文件需要布局对象")
    if not isinstance(names,dict):
        raise ValueError("键名文件需要 JSON 对象")
    r=plan(read_json(base),current,names)
    if args.json:
        print(json.dumps(r,ensure_ascii=False,indent=2))
        return
    for tag in ("基准","现状"):
        if tag in r:
            info=r[tag]
            print(f"{tag} 自定义区 {info['自定义区数']}，聊天 {info['唯一聊天数']}，"
                  f"置顶 {info['置顶数'] if info['置顶已列'] else '未列'}，空区 {len(info['空分区'])}，"
                  f"重名组 {len(info['同名多区'])}，重复 ID {len(info['重复归属'])}。")
    if args.现状:
        print(f"可补 {len(r['可补'])}，不可判 {len(r['不可判'])} 项，保护 {len(r['保护'])} 项，"
              f"外部或未匹配区 {len(r['独立分区'])}，区内排位差异 {sum(row['相对排位不同'] for row in r['分区'])} 区。")
        print("区序、排序偏好、置顶有差异的项目为 " +
              ("、".join(k for k,v in r["核对项"].items() if k.endswith("差异") and v) or "无") + "。")
    else:
        print(f"已附聊天标题 {r['已附标题数']}。加 --现状 路径 可比对另一份布局。")
    print("只读，未修改侧栏。加 --json 查看逐区计划。")


if __name__=="__main__":
    try:
        main()
    except (OSError, ValueError) as e:
        print("未产生计划。"+str(e),file=sys.stderr)
        raise SystemExit(2)
