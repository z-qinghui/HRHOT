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

7. 字段口径叠加（config/字段口径.yaml，人工维护）：merges 合并重复字段（原名成为 aliases）、analysis 把主观结论类
   移出采集字段（卡片里不单独成块）、fields 给每个字段定 可得性 / 主备信源 / 取数口径。
   字段 ↔ 信源关系以字段口径的 primary/backup 为唯一真源，本脚本据此反写信源表各条的 coverage 与 role。

用法：python3 tools/csv_to_yaml.py   （任意目录执行；需先有 config/采集渠道信源.yaml 与 config/字段口径.yaml）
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
OVERLAY = os.path.join(ROOT, "config", "字段口径.yaml")
AVAIL = ("S", "W", "M", "I", "X")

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


def load_sources():
    if not os.path.exists(SOURCES):
        raise SystemExit("缺少 %s" % os.path.basename(SOURCES))
    with io.open(SOURCES, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict) or doc.get("schema_version") != 1:
        raise SystemExit("%s 格式不符：需要 schema_version: 1" % os.path.basename(SOURCES))
    return doc


def read_csv_fields():
    """CSV → [(category, group, [(原字段名, 优先级)…])…]，保持原表顺序。"""
    with io.open(SRC, "r", encoding="utf-8-sig", newline="") as fh:
        rows = [[clean(c) for c in r] for r in csv.reader(fh)]
    title = rows[0][0]
    header = rows[1][:5]
    assert header == ["一级大类", "二级字段分类", "细分信息字段", "采集优先级", "采集渠道建议"], header
    groups, order, rows_total = {}, [], 0
    cat = sub = ""
    for lineno, r in enumerate(rows[2:], start=3):
        r = (r + [""] * 5)[:5]
        cat = r[0] or cat
        sub = r[1] or sub
        if not (cat and sub and r[2]):
            continue
        rows_total += 1
        if (cat, sub) not in groups:
            groups[(cat, sub)] = []
            order.append((cat, sub))
        for n in split_top(r[2]):
            for name in FIELD_EXPANSIONS.get((lineno, n)) or [OVERRIDES.get((lineno, n), n)]:
                groups[(cat, sub)].append((name, r[3]))
    return title, [(c, g, groups[(c, g)]) for c, g in order], rows_total


def apply_overlay(raw, overlay, src_by_id):
    """叠加字段口径：合并、剔除分析项、挂可得性/主备信源/口径。返回 (categories, 原名→新名, 问题列表)。"""
    merges = overlay.get("merges") or {}
    analysis = overlay.get("analysis") or []
    spec = overlay.get("fields") or {}
    member_of = {m: new for new, ms in merges.items() for m in ms}
    ana_of = {m: a["name"] for a in analysis for m in a.get("from") or []}
    raw_names = {n for _, _, fs in raw for n, _ in fs}
    problems = ["字段口径引用了不存在的原字段：%s" % m
                for m in list(member_of) + list(ana_of) if m not in raw_names]
    cats, cat_index, alias, seen_new = [], {}, {}, set()
    home = {}                                       # 分析项 → 第一个成员所在分组
    for ci_cat, grp, fs in raw:
        for n, _ in fs:
            if n in ana_of:
                home.setdefault(ana_of[n], (ci_cat, grp))
    prio_of = {}
    for _, _, fs in raw:
        for n, pr in fs:
            new = member_of.get(n, n)
            if pr == "高" or new not in prio_of:
                prio_of[new] = pr if pr == "高" else prio_of.get(new, pr)
    for ci, (cat, grp, fs) in enumerate(raw):
        if cat not in cat_index:
            cat_index[cat] = len(cats)
            cats.append({"name": cat, "groups": []})
        c_no = cat_index[cat] + 1
        g_no = len(cats[cat_index[cat]]["groups"]) + 1
        group = {"name": grp, "id": "C%d-G%d" % (c_no, g_no), "fields": []}
        for n, _pr in fs:
            if n in ana_of:
                alias[n] = None                      # 移出采集字段
                continue
            new = member_of.get(n, n)
            if new != n:
                alias[n] = new
            if new in seen_new:
                continue
            seen_new.add(new)
            sp = spec.get(new)
            if sp is None:
                problems.append("字段口径缺少字段：%s" % new)
                sp = {"avail": "W", "primary": []}
            if sp.get("avail") not in AVAIL or sp.get("avail_nl", sp.get("avail")) not in AVAIL:
                problems.append("%s：avail/avail_nl 须为 %s" % (new, "/".join(AVAIL)))
            prim, back = list(sp.get("primary") or []), list(sp.get("backup") or [])
            if len(prim) > 2 or len(back) > 2:
                problems.append("%s：主信源至多 2 个、备信源至多 2 个" % new)
            if not prim and sp.get("avail") != "X":
                problems.append("%s：非 X 级字段必须有主信源" % new)
            refs = []
            for item in prim + back:
                sid = item.split(":", 1)[0]
                s = src_by_id.get(sid)
                if not s or s.get("deleted"):
                    problems.append("%s：信源 %s 不存在或已删除" % (new, sid))
                    continue
                if sid not in [r[0] for r in refs]:
                    refs.append((sid, s["name"], s.get("url")))
            rec = {"id": "%s-F%02d" % (group["id"], len(group["fields"]) + 1),
                   "name": new, "priority": prio_of.get(new, "中")}
            if new in merges:
                rec["aliases"] = list(merges[new])
            rec["avail"] = sp.get("avail")
            if sp.get("avail_nl") and sp["avail_nl"] != sp["avail"]:
                rec["avail_nl"] = sp["avail_nl"]
            rec["primary"] = prim
            rec["backup"] = back
            rec["rule"] = sp.get("rule") or ""
            rec["channels"] = [FlowDict(id=i, name=n_, url=u) for i, n_, u in refs]
            group["fields"].append(rec)
        ana = [FlowDict(name=a["name"], replaces=list(a.get("from") or []), basis=a.get("basis") or "")
               for a in analysis if home.get(a["name"]) == (cat, grp)]
        if ana:
            group["analysis"] = ana
        cats[cat_index[cat]]["groups"].append(group)
    for n in spec:
        if n not in seen_new:
            problems.append("字段口径含多余字段：%s" % n)
    return cats, alias, problems


def write_sources(doc, cats, counts):
    """把 stats / role / coverage 三块生成物写回信源表（其余人工内容原样保留）。"""
    with io.open(SOURCES, "r", encoding="utf-8") as fh:
        text = fh.read()
    cov = collections.OrderedDict()
    for c in cats:
        for g in c["groups"]:
            for f in g["fields"]:
                for ch in f["channels"]:
                    cov.setdefault(ch["id"], collections.OrderedDict()).setdefault(
                        (c["name"], g["name"]), []).append(f["name"])
    sources = doc.get("sources") or []

    def fix(match):
        block = match.group(0)
        sid = match.group(1)
        mine = cov.get(sid)
        if mine:
            body = "    coverage:\n" + "".join(
                "      - {category: %s, group: %s, fields: [%s]}\n" % (k[0], k[1], ", ".join(v))
                for k, v in mine.items())
        else:
            body = "    coverage: []\n"
        block = re.sub(r"(?m)^    coverage:(?: \[\])?\n(?:      - .*\n)*", lambda _m: body, block, count=1)
        old = re.search(r"(?m)^    role: (\w+)\n", block)
        role = "field" if mine else (old.group(1) if old and old.group(1) != "field" else "event")
        if old:
            block = block[:old.start()] + "    role: %s\n" % role + block[old.end():]
        else:
            block = re.sub(r"(?m)^(    type: .*\n)", lambda m: m.group(1) + "    role: %s\n" % role,
                           block, count=1)
        return block

    text = re.sub(r"(?ms)^  - id: ([a-z0-9-]+)\n.*?(?=^  - id: |\Z)", fix, text)
    cm = collections.Counter(s.get("check_method") or "null" for s in sources)
    lg = collections.Counter((s.get("access") or {}).get("login") or "null" for s in sources)
    block = "stats:\n" + "".join("  %s: %d\n" % kv for kv in counts) + "  check_method:\n"
    for key in ("browser", "http", "api"):
        block += "    %s: %d\n" % (key, cm.get(key, 0))
    if cm.get("null"):
        block += "    null: %d\n" % cm["null"]
    block += "  access_login:\n    免登录: %d\n    需登录: %d\n" % (lg.get("免登录", 0), lg.get("需登录", 0))
    if lg.get("不适用"):
        block += "    不适用: %d\n" % lg["不适用"]
    text = re.sub(r"(?m)^stats:\n(?:  .*\n)*", lambda _m: block, text, count=1)
    with io.open(SOURCES, "w", encoding="utf-8") as fh:
        fh.write(text)


def main():
    title, raw, rows_total = read_csv_fields()
    src_doc = load_sources()
    src_by_id = {s["id"]: s for s in src_doc.get("sources") or []}
    with io.open(OVERLAY, "r", encoding="utf-8") as fh:
        overlay = yaml.safe_load(fh) or {}
    cats, alias, problems = apply_overlay(raw, overlay, src_by_id)
    if problems:
        raise SystemExit("字段口径有 %d 个问题：\n  " % len(problems) + "\n  ".join(problems[:30]))

    fields = [f for c in cats for g in c["groups"] for f in g["fields"]]
    links = sum(len(f["channels"]) for f in fields)
    active = sum(1 for s in src_doc["sources"] if not s.get("deleted"))
    by_avail = collections.Counter(f["avail"] for f in fields)
    by_avail_nl = collections.Counter(f.get("avail_nl", f["avail"]) for f in fields)
    n_analysis = sum(len(g.get("analysis") or []) for c in cats for g in c["groups"])
    raw_total = sum(len(fs) for _, _, fs in raw)
    doc = {
        "schema_version": 2,
        "source_file": os.path.basename(SRC),
        "overlay_file": os.path.basename(OVERLAY),
        "title": title,
        "description": "科技类友商调研信息采集字段配置：一级大类 / 二级字段分类 / 采集字段三级；"
        "CSV 原始 %d 个细分字段经 字段口径.yaml 合并为 %d 个采集字段 + %d 个分析项（主观结论，卡片里不单独成块）。"
        % (raw_total, len(fields), n_analysis),
        "priority_levels": ["高", "中"],
        "availability_levels": {"S": "API 结构化直取", "W": "公开网页可抽取", "M": "需登录态/口碑抽样",
                                "I": "多源推断", "X": "公开不可得（不计入应采分母）"},
        "stats": {
            "categories": len(cats),
            "groups": sum(len(c["groups"]) for c in cats),
            "fields": len(fields),
            "fields_high": sum(1 for f in fields if f["priority"] == "高"),
            "analysis": n_analysis,
            "raw_fields": raw_total,
            "source_rows": rows_total,
            "sources": active,
            "channel_links": links,
            "availability_listed": {k: by_avail.get(k, 0) for k in AVAIL},
            "availability_non_listed": {k: by_avail_nl.get(k, 0) for k in AVAIL},
        },
        "aliases": {k: v for k, v in alias.items() if v},
        "moved_to_analysis": sorted(k for k, v in alias.items() if v is None),
        "categories": cats,
    }
    text = yaml.dump(doc, Dumper=IndentDumper, allow_unicode=True, sort_keys=False,
                     default_flow_style=False, width=100000)
    comment = (
        "# 竞对信息采集字段配置（生成物，勿手改）\n"
        "# 字段结构改 input/ 的 CSV；合并 / 分析项 / 可得性 / 主备信源 / 取数口径改 config/字段口径.yaml；\n"
        "# 信源自身属性改 config/采集渠道信源.yaml。改完重跑：\n"
        "#   python3 tools/csv_to_yaml.py && python3 tools/validate_sources.py && python3 tools/gen_intel_card.py\n"
        "# 字段：id（与卡片一致）/ name / priority / aliases（被合并的原字段名）/ avail（S|W|M|I|X，avail_nl=非上市口径）/\n"
        "#       primary（主信源，可带「:落点」）/ backup（备信源）/ rule（取数口径）/ channels（主备信源的 id,name,url）。\n"
        "# 分组的 analysis = 主观结论类，不采集，卡片里不单独成块；需要时写进顶部一页结论并注明依据字段。\n\n"
    )
    with io.open(DST, "w", encoding="utf-8") as fh:
        fh.write(comment + text)
    write_sources(src_doc, cats, [
        ("categories", len(cats)), ("groups", doc["stats"]["groups"]), ("fields", len(fields)),
        ("source_rows", rows_total), ("sources", len(src_doc["sources"])), ("channel_links", links)])
    print("生成 %s：%d 类 / %d 组 / %d 采集字段（高优先 %d）+ %d 分析项 / %d 信源引用（原始 %d 字段，生效信源 %d 条）" % (
        os.path.basename(DST), len(cats), doc["stats"]["groups"], len(fields), doc["stats"]["fields_high"],
        n_analysis, links, raw_total, active))
    print("可得性（上市口径）：" + "  ".join("%s=%d" % (k, by_avail.get(k, 0)) for k in AVAIL)
          + " ｜ 非上市口径：" + "  ".join("%s=%d" % (k, by_avail_nl.get(k, 0)) for k in AVAIL))


if __name__ == "__main__":
    main()
