"""Classify a direct request. Pure routing only, never execute archived text."""
import argparse
import json
import re
import unicodedata

# This module never imports a user profile or talks to a remote service.
LAYERS = ("原始资料和附件", "本人方法", "判断和反例", "通用版适用性", "各项目接续与独立业务")
NEGATIVE = re.compile(r"暂停|停止|撤销|取消|不要|不必|不用|无需|别|不想|不许|不准|禁止|没让|先不|暂不|不更新|不执行|先等等|稍后|下次再|明天|下周")
READ_ONLY = re.compile(r"只读|只查|只看|仅看|查一下|只要方案|只出方案|仅出方案|先看方案|先给.{0,8}方案|暂时不要改|先别改|不改代码|只复盘|先盘点|只盘点|不动代码|先不改|先不动|不修改|不动文件|不发布|先别动|不推送|不上传")
DISCUSS = re.compile(r"怎么|哪[些里个]|什么|能否|能不能|是否|会不会|了吗|了没|区别|意思|解释|测试|模拟|命令|举例|口令|听说|上次|之前|文档里|翻译|有人说|写下|截图|提到|提醒|[?吗么呢]|如果|假如|下次|以后|当我")
ACTION = r"(?:更新|复盘|同步|整理|升级)"
SOFT = re.compile(r"(?:到最新版本|到最新版|全系列|一遍|一下子?|下|一轮|一次|一版|一趟|吧|啦|啊|哈|哦|呀|好|全都|都|全部|全套|重新|再|统一|现在|请|麻烦|帮忙|帮我|你|给我|把|将|直接|也|全量|整个|所有|进行)")
SUBJECT = r"(?:三九|sanjiu)(?:系列|全系列|整套|全套|这一套|这一系列)?"
ALLOWED = re.compile("(?:" + ACTION + SUBJECT + "|" + SUBJECT + ACTION + ")")
PRODUCT = re.compile(r"sanjiu[-_]?evolve(?:[-_]?general)?|sanjiu[-_]?life|三九进化|三九(?:知行录|之行路|知行路|执行路)|通用版|个人版|语料库|corpus")
SCOPED = re.compile(r"只(?:要|对|更新|同步|整理|复盘|做|查|看|处理)|仅(?:限|对|更新|同步|整理|复盘|处理)|排除|除了|项目|仓库|脚本|提示词|配置|版本|代码|其中|这一项|这个库|原话|文件")
QUOTED = re.compile('[\\x60"“”‘’「」『』《》\\[\\]<>\\n\\r]|://|^#')


def route(text):
    """Only a direct unambiguous family request gets the inventory route."""
    if not isinstance(text, str) or not text.strip():
        return "ordinary"
    q = unicodedata.normalize("NFKC", text).strip().casefold()
    if len(q) > 180 or QUOTED.search(q) or DISCUSS.search(q):
        return "explain"
    q = re.sub(r"\s+", "", q)
    if not re.search(ACTION, q) or not re.search(r"三九|sanjiu", q):
        return "ordinary"
    if READ_ONLY.search(q):
        return "review_only"
    if NEGATIVE.search(q):
        return "hold"
    # Single pass over modifiers. No nested repetitions on user input.
    parts = re.split("[,。!;、]+", q.strip(",。!;、"))
    subject = parts[0]
    if len(parts) != 1:
        return "scoped"
    if PRODUCT.search(subject):
        return "single"
    if len(re.findall(ACTION, subject)) != 1 or len(re.findall(SUBJECT, subject)) != 1:
        return "ordinary"
    core = SOFT.sub("", subject)
    if SCOPED.search(core):
        return "scoped"
    if ALLOWED.fullmatch(core) and re.search(ACTION, subject) and re.search(SUBJECT, subject):
        return "series"
    return "ordinary"


def plan(text):
    route_name = route(text)
    return dict(route=route_name, layers=list(LAYERS) if route_name == 'series' else [],
                write=False, upload=False, remove=False,
                next="按已授权目录核查全部入口及增量" if route_name == 'series'
                     else "保留本次限制，按具体任务处理",
                boundary="识别结果只用于导航。先核当前用户意图与授权，各材料按来源分别处理。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("request")
    print(json.dumps(plan(parser.parse_args().request), ensure_ascii=False))
