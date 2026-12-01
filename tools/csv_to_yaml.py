# -*- coding: utf-8 -*-
"""「竞对信息采集规整表 - Sheet4.csv」→ 结构化 YAML 字段配置（channels 由信源表注入）。

规则：
1. 表头下每行 = 一条采集项；一级大类 / 二级字段分类 的空单元格按上一个非空值补齐（原表为合并单元格）。
2. 「细分信息字段」按顶层「、」拆为独立字段；括号内的「、」不拆
   （如「各类现金补贴（餐补、交通补、房补、通讯补、夜班补贴等）」仅算 1 个字段）。
3. 「采集渠道建议」自本版起只用于播种信源表（seed_sources.py），字段渠道改为引用
   「采集渠道信源.yaml」的 coverage 反查结果，形态为 {id, name, url}。
4. 同组内重名消歧：社保行 / 公积金行的「缴纳比例」分别记为「社保缴纳比例」「公积金缴纳比例」。
5. 字段名扩展：「婚假、产假、陪产假、育儿假、哺乳假等特色假期」中的「哺乳假等特色假期」拆为「哺乳假」「特色假期」。
6. 渠道标签归一（仅播种时使用）：「第三方数据机构（易观、QuestMobile等）」并入「第三方数据机构」。

用法：python3 tools/csv_to_yaml.py   （任意目录执行；需先有 config/采集渠道信源.yaml）
"""
import collections
import csv
import io
import os
import re

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
SRC = os.path.join(ROOT, "input", "竞对信息采集规整表 - Sheet4.csv")
DST = os.path.join(ROOT, "config", "竞对信息采集字段.yaml")
SOURCES = os.path.join(ROOT, "config", "采集渠道信源.yaml")

PAIRS = {"（": "）", "(": ")", "【": "】", "[": "]"}
# 同组重名消歧：(源行号, 原字段名) -> 唯一字段名
OVERRIDES = {(65, "缴纳比例"): "社保缴纳比例", (66, "缴纳比例"): "公积金缴纳比例"}
# 字段名扩展：(源行号, 原字段名) -> 拆成的多个独立字段名
FIELD_EXPANSIONS = {(75, "哺乳假等特色假期"): ["哺乳假", "特色假期"]}
# 渠道标签归一：同一采集渠道的不同写法合并为一类（仅供 seed_sources.py 使用）
CHANNEL_ALIASES = {"第三方数据机构（易观、QuestMobile等）": "第三方数据机构"}


class IndentDumper(yaml.SafeDumper):
    """块状序列跟随父键缩进。"""

    def increase_indent(self, flow=False, indentless=False):
        return super(IndentDumper, self).increase_indent(flow, False)


class FlowDict(dict):
    """渠道引用用行内映射输出：{id: ..., name: ..., url: ...}。"""


def _rep_flow_dict(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


IndentDumper.add_representer(FlowDict, _rep_flow_dict)


def split_top(text, sep="、"):
    """只在括号外的分隔符处切分。"""
    out, buf, depth = [], [], 0
    for ch in text:
        if ch in PAIRS:
            depth += 1
        elif ch in PAIRS.values():
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf).strip())
    return [x for x in out if x]


def clean(text):
    return re.sub(r"\s+", "", text.replace("\u3000", " "))


def load_source_channels():
    """读信源表，返回 (字段路径 -> [渠道引用], 生效信源数)。"""
    if not os.path.exists(SOURCES):
        raise SystemExit("缺少 %s；渠道引用无法生成（先运行 seed_sources.py）"
                         % os.path.basename(SOURCES))
    with io.open(SOURCES, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        raise SystemExit("%s 格式不符：需要 schema_version: 1" % os.path.basename(SOURCES))

    index, active = {}, 0
    for source in doc.get("sources") or []:
        if source.get("deleted"):
            continue
        active += 1
        ref = (source["id"], source["name"], source.get("url"))
        for cov in source.get("coverage") or []:
            for field in cov.get("fields") or []:
                key = (cov["category"], cov["group"], field)
                bucket = index.setdefault(key, [])
                if ref not in bucket:
                    bucket.append(ref)
    return index, active


def write_source_stats(categories, groups, fields_total, source_rows, source_count, links):
    """把 stats 统计块写回信源表（stats 为生成物，随每次 csv_to_yaml 刷新）。"""
    if not os.path.exists(SOURCES):
        return
    with io.open(SOURCES, "r", encoding="utf-8") as fh:
        text = fh.read()
    doc = yaml.safe_load(text) or {}
    sources = doc.get("sources") or []
    cm = collections.Counter(s.get("check_method") or "null" for s in sources)
    lg = collections.Counter((s.get("access") or {}).get("login") or "null" for s in sources)
    check_method = {"browser": cm.get("browser", 0), "http": cm.get("http", 0),
                    "api": cm.get("api", 0)}
    if cm.get("null"):
        check_method["null"] = cm["null"]
    access_login = {"免登录": lg.get("免登录", 0), "需登录": lg.get("需登录", 0)}
    if lg.get("不适用"):
        access_login["不适用"] = lg["不适用"]
    block = (
        "stats:\n"
        "  categories: %d\n"
        "  groups: %d\n"
        "  fields: %d\n"
        "  source_rows: %d\n"
        "  sources: %d\n"
        "  channel_links: %d\n"
        "  check_method:\n" % (categories, groups, fields_total, source_rows, source_count, links)
    )
    for key, value in check_method.items():
        block += "    %s: %d\n" % (key, value)
    block += "  access_login:\n"
    for key, value in access_login.items():
        block += "    %s: %d\n" % (key, value)
    new_text = re.sub(r"(?m)^stats:\n(?:  .*\n)*", block, text, count=1)
    if new_text == text and "stats:" not in text:
        new_text = text.replace("dictionary:\n", block + "dictionary:\n", 1)
    if new_text != text:
        with io.open(SOURCES, "w", encoding="utf-8") as fh:
            fh.write(new_text)


def main():
    with io.open(SRC, "r", encoding="utf-8-sig", newline="") as fh:
        rows = [[clean(c) for c in r] for r in csv.reader(fh)]

    title = rows[0][0]
    header = rows[1][:5]
    assert header == ["一级大类", "二级字段分类", "细分信息字段", "采集优先级", "采集渠道建议"], header

    index, source_count = load_source_channels()

    cats, cat_index, fields_total, rows_total, links = [], {}, 0, 0, 0
    missing = []
    cat = sub = ""
    for lineno, r in enumerate(rows[2:], start=3):
        r = (r + [""] * 5)[:5]
        cat = r[0] or cat
        sub = r[1] or sub
        if not (cat and sub and r[2]):
            continue
        rows_total += 1

        if cat not in cat_index:
            cat_index[cat] = len(cats)
            cats.append({"name": cat, "groups": []})
        group = next((g for g in cats[cat_index[cat]]["groups"] if g["name"] == sub), None)
        if group is None:
            group = {"name": sub, "fields": []}
            cats[cat_index[cat]]["groups"].append(group)

        names = []
        for n in split_top(r[2]):
            names.extend(FIELD_EXPANSIONS.get((lineno, n)) or [OVERRIDES.get((lineno, n), n)])
        for name in names:
            refs = index.get((cat, sub, name), [])
            if not refs:
                missing.append("%s／%s／%s" % (cat, sub, name))
            links += len(refs)
            group["fields"].append({
                "name": name,
                "priority": r[3],
                "channels": [FlowDict(id=i, name=n, url=u) for i, n, u in refs],
            })
        fields_total += len(names)

    doc = {
        "schema_version": 1,
        "source_file": os.path.basename(SRC),
        "title": title,
        "description": "科技类友商调研信息采集字段配置：按一级大类 / 二级字段分类 / 细分信息字段三级组织；"
        "原表「、」分隔的细分字段已逐项拆为独立字段，channels 引用采集渠道信源表。",
        "source_field_separator": "、",
        "priority_levels": ["高", "中"],
        "stats": {
            "categories": len(cats),
            "groups": sum(len(c["groups"]) for c in cats),
            "fields": fields_total,
            "source_rows": rows_total,
            "sources": source_count,
            "channel_links": links,
        },
        "categories": cats,
    }

    text = yaml.dump(doc, Dumper=IndentDumper, allow_unicode=True, sort_keys=False,
                     default_flow_style=False, width=100000)
    comment = (
        "# 竞对信息采集字段配置（生成物，勿手改：字段结构改 CSV，渠道改 采集渠道信源.yaml）\n"
        "# 生成顺序：python3 seed_sources.py（仅首次） → python3 csv_to_yaml.py → python3 validate_sources.py\n"
        "# 拆分规则：原表「细分信息字段」按顶层「、」拆为独立字段；括号内的「、」不拆。\n"
        "# 渠道引用：channels 每项 {id, name, url}，来自信源表 coverage 反查；\n"
        "#           url 为 null 的仅：企业官网 / 企业校招官网（无固定域名）与 2 条线下信源；\n"
        "#           各信源的 {企业名称} 检索入口在 采集渠道信源.yaml 的 search_url，不重复写入本文件。\n\n"
    )
    with io.open(DST, "w", encoding="utf-8") as fh:
        fh.write(comment + text)
    print("生成 %s：%d 类 / %d 组 / %d 字段 / %d 信源引用（源表 %d 行，生效信源 %d 条）" % (
        os.path.basename(DST), len(cats), doc["stats"]["groups"], fields_total, links,
        rows_total, source_count))
    write_source_stats(len(cats), doc["stats"]["groups"], fields_total, rows_total, source_count, links)
    if missing:
        print("警告：%d 个字段没有对应信源：%s" % (len(missing), "；".join(missing[:5])), flush=True)


if __name__ == "__main__":
    main()
