# -*- coding: utf-8 -*-
"""校验「采集渠道信源.yaml」与「竞对信息采集字段.yaml」的一致性。

检查项：
 1. schema_version / dictionary 存在且枚举自洽
 2. id 唯一且格式合法；name 唯一
 3. url（首页）与 search_url（检索入口）至少一个（线下与人工除外）；url 全局唯一、格式合法；
    search_url 必须含 {企业名称} 占位符；无 search_url 时必须有 search_note
 4. credibility 为 0-5 整数；access.* 在字典内
 5. applicability.* 在字典内；non_listed_flag=true 时 non_listed 不能是「不适用」
 6. legacy_labels 非空且全部来自 CSV 的渠道标签；全表并集 + excluded_legacy_labels 覆盖全部标签
 7. coverage 的 (category, group, field) 在字段文件存在、组内不重复
 8. created_at / updated_at 格式与先后；deleted 与 deleted_at 一致
 9. 生效信源 coverage 非空（warning）；每个字段至少 1 个生效信源（warning）
10. --check：按信源表重算字段 channels，与字段文件逐条比对
11. --csv：coverage 与 CSV 标签推导结果比对（warning，允许人工收窄）

用法：
    python3 tools/validate_sources.py            # 结构 + 双向一致性
    python3 tools/validate_sources.py --check    # 额外比对字段文件是否已同步
    python3 tools/validate_sources.py --csv      # 额外比对 CSV 标签推导（仅提示）
"""
import argparse
import collections
import csv
import datetime
import io
import os
import re
import sys

import yaml

from csv_to_yaml import CHANNEL_ALIASES, FIELD_EXPANSIONS, OVERRIDES, clean, split_top

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
SOURCE_FILE = os.path.join(ROOT, "config", "采集渠道信源.yaml")
FIELD_FILE = os.path.join(ROOT, "config", "竞对信息采集字段.yaml")
CSV_FILE = os.path.join(ROOT, "input", "竞对信息采集规整表 - Sheet4.csv")

ID_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
URL_RE = re.compile(r"^https?://[^\s]+$")
PLACEHOLDER_RE = re.compile(r"\{[^{}]+\}")

ENUM_LOGIN = {"免登录", "需登录", "不适用"}
ENUM_COST = {"免费", "部分收费", "收费", "不适用"}
ENUM_OPENNESS = {"公开", "半公开", "非公开"}
ENUM_APPLICABILITY = {"适用", "部分适用", "不适用"}
ENUM_CHECK = {"可用", "需登录", "反爬", "需JS渲染", "可达未确认", "不可用", "无检索入口"}
ENUM_METHOD = {"http", "browser", "api"}
ENUM_ROLE = {"field", "event", "verify", "manual"}


class Report(object):
    def __init__(self):
        self.errors = []
        self.warnings = []

    def error(self, msg):
        self.errors.append(msg)

    def warn(self, msg):
        self.warnings.append(msg)


class UniqueKeyLoader(yaml.SafeLoader):
    """重复键直接报错：手工维护的 YAML 里写重了一个键，不能被静默覆盖。"""


def _construct_unique_mapping(loader, node, deep=False):
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise yaml.constructor.ConstructorError(
                None, None, "重复键 %r（%s）" % (key, key_node.start_mark),
                key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def as_date(value):
    """兼容 YAML 自动解析出的 date 对象与字符串。"""
    if isinstance(value, datetime.datetime):
        return value.date().isoformat()
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, str) and DATE_RE.match(value):
        return value
    return None


def load_yaml(path, report, label):
    if not os.path.exists(path):
        report.error("缺少文件：%s" % os.path.basename(path))
        return None
    with io.open(path, "r", encoding="utf-8") as fh:
        try:
            return yaml.load(fh, Loader=UniqueKeyLoader)
        except yaml.YAMLError as exc:
            report.error("%s 解析失败：%s" % (label, exc))
            return None


def load_field_index(field_doc, report):
    """(category, group, field) -> 字段记录；同时返回字段文件里的 channels。"""
    index, channels = {}, {}
    for cat in (field_doc or {}).get("categories") or []:
        for grp in cat.get("groups") or []:
            for field in grp.get("fields") or []:
                key = (cat["name"], grp["name"], field["name"])
                index[key] = field
                channels[key] = field.get("channels") or []
    return index, channels


def load_csv_labels(report):
    """字段路径 -> 原表渠道标签集合（与生成脚本同口径）。"""
    if not os.path.exists(CSV_FILE):
        report.warn("缺少 CSV，跳过 --csv 比对")
        return None
    with io.open(CSV_FILE, "r", encoding="utf-8-sig", newline="") as fh:
        rows = [[clean(c) for c in r] for r in csv.reader(fh)]
    labels, cat, sub = {}, "", ""
    for lineno, r in enumerate(rows[2:], start=3):
        r = (r + [""] * 5)[:5]
        cat = r[0] or cat
        sub = r[1] or sub
        if not (cat and sub and r[2]):
            continue
        names = []
        for n in split_top(r[2]):
            names.extend(FIELD_EXPANSIONS.get((lineno, n)) or [OVERRIDES.get((lineno, n), n)])
        row_labels = []
        for ch in split_top(r[4]):
            ch = CHANNEL_ALIASES.get(ch, ch)
            if ch not in row_labels:
                row_labels.append(ch)
        for name in names:
            labels[(cat, sub, name)] = set(row_labels)
    return labels


def check_sources(doc, fields_index, report):
    dict_ = doc.get("dictionary") or {}
    if doc.get("schema_version") != 1:
        report.error("schema_version 必须为 1")
    for key in ("type", "credibility_scale", "access_login", "access_cost",
                "access_openness", "applicability", "check_method"):
        if key not in dict_:
            report.error("dictionary 缺少 %s" % key)
    type_enum = set(dict_.get("type") or [])
    cred_scale = set(dict_.get("credibility_scale") or {})
    for key, enums in (("access_login", ENUM_LOGIN), ("access_cost", ENUM_COST),
                       ("access_openness", ENUM_OPENNESS), ("applicability", ENUM_APPLICABILITY),
                       ("check_method", ENUM_METHOD)):
        declared = set(dict_.get(key) or [])
        if declared != enums:
            report.error("dictionary.%s 与脚本枚举不一致：%s" % (key, sorted(declared ^ enums)))

    sources = doc.get("sources") or []
    if not sources:
        report.error("sources 为空")
        return [], {}

    ids = collections.Counter()
    names = collections.Counter()
    urls = collections.Counter()
    active_keys = {}
    for s in sources:
        sid = s.get("id")
        if not isinstance(sid, str) or not ID_RE.match(sid):
            report.error("id 非法：%r" % (sid,))
            continue
        ids[sid] += 1
        names[s.get("name")] += 1

        if s.get("type") not in type_enum:
            report.error("%s：type=%r 不在字典内" % (sid, s.get("type")))
        cred = s.get("credibility")
        if not isinstance(cred, int) or isinstance(cred, bool) or cred not in cred_scale:
            report.error("%s：credibility=%r 应为 0-5 整数" % (sid, cred))

        access = s.get("access") or {}
        if access.get("login") not in ENUM_LOGIN:
            report.error("%s：access.login=%r 非法" % (sid, access.get("login")))
        if access.get("cost") not in ENUM_COST:
            report.error("%s：access.cost=%r 非法" % (sid, access.get("cost")))
        if access.get("openness") not in ENUM_OPENNESS:
            report.error("%s：access.openness=%r 非法" % (sid, access.get("openness")))

        app = s.get("applicability") or {}
        if app.get("listed") not in ENUM_APPLICABILITY:
            report.error("%s：applicability.listed=%r 非法" % (sid, app.get("listed")))
        if app.get("non_listed") not in ENUM_APPLICABILITY:
            report.error("%s：applicability.non_listed=%r 非法" % (sid, app.get("non_listed")))
        flag = app.get("non_listed_flag")
        if not isinstance(flag, bool):
            report.error("%s：non_listed_flag 必须为布尔值" % sid)
        elif flag and app.get("non_listed") == "不适用":
            report.error("%s：non_listed_flag=true 但 non_listed=不适用" % sid)
        if not str(app.get("non_listed_note") or "").strip():
            report.error("%s：缺少 non_listed_note" % sid)

        url, search_url = s.get("url"), s.get("search_url")
        note = s.get("search_note")
        if not (url or search_url) and s.get("type") != "线下与人工":
            report.error("%s：url 与 search_url 至少填一个" % sid)
        if url:
            if not URL_RE.match(url):
                report.error("%s：url 格式非法 %r" % (sid, url))
            urls[url] += 1
        if search_url:
            if not URL_RE.match(search_url):
                report.error("%s：search_url 格式非法 %r" % (sid, search_url))
            if "{企业名称}" not in search_url:
                report.error("%s：search_url 必须用 {企业名称} 占位" % sid)
        elif not str(note or "").strip():
            report.error("%s：没有 search_url 时必须写 search_note" % sid)
        if note is not None and not isinstance(note, str):
            report.error("%s：search_note 需为字符串或 null" % sid)

        created, updated = as_date(s.get("created_at")), as_date(s.get("updated_at"))
        if not created:
            report.error("%s：created_at 需为 YYYY-MM-DD" % sid)
        if not updated:
            report.error("%s：updated_at 需为 YYYY-MM-DD" % sid)
        if created and updated and created > updated:
            report.error("%s：created_at 晚于 updated_at" % sid)

        check_result = s.get("check_result")
        if check_result is not None and check_result not in ENUM_CHECK:
            report.error("%s：check_result=%r 不在枚举内" % (sid, check_result))
        check_method = s.get("check_method")
        if check_method is not None and check_method not in ENUM_METHOD:
            report.error("%s：check_method=%r 应为 http / browser / api / null" % (sid, check_method))
        last_checked = s.get("last_checked")
        if last_checked not in (None, "") and not as_date(last_checked):
            report.error("%s：last_checked 需为 YYYY-MM-DD 或 null" % sid)

        deleted = s.get("deleted")
        deleted_at = s.get("deleted_at")
        if not isinstance(deleted, bool):
            report.error("%s：deleted 必须为布尔值" % sid)
        elif deleted and not as_date(deleted_at):
            report.error("%s：deleted=true 需填 deleted_at" % sid)
        elif not deleted and deleted_at not in (None, ""):
            report.error("%s：deleted=false 时 deleted_at 应为 null" % sid)

        labels = s.get("legacy_labels") or []
        if not labels and str(s.get("created_at") or "") < "2026-12-02":
            report.error("%s：legacy_labels 为空（仅 2026-12-02 起新增的信源允许为空）" % sid)
        role = s.get("role")
        if role not in ENUM_ROLE:
            report.error("%s：role=%r 应为 %s" % (sid, role, "/".join(sorted(ENUM_ROLE))))
        for label in labels:
            if label not in ALL_CSV_LABELS:
                report.error("%s：legacy_labels 含未知标签 %r" % (sid, label))

        coverage = s.get("coverage") or []
        if not deleted and not coverage and role == "field":
            report.error("%s：role=field 但没有任何字段把它列为主/备信源（重跑 csv_to_yaml.py）" % sid)
        if not deleted and coverage and role != "field":
            report.error("%s：有 coverage 但 role=%s（重跑 csv_to_yaml.py）" % (sid, role))
        seen = set()
        for cov in coverage:
            cat, grp = cov.get("category"), cov.get("group")
            for field in cov.get("fields") or []:
                key = (cat, grp, field)
                if key not in fields_index:
                    report.error("%s：coverage 指向不存在的字段 %s／%s／%s" % ((sid,) + key))
                if key in seen:
                    report.error("%s：coverage 重复字段 %s／%s／%s" % ((sid,) + key))
                seen.add(key)
                if not deleted:
                    active_keys.setdefault(key, []).append(sid)

    for sid, count in ids.items():
        if count > 1:
            report.error("id 重复：%s（%d 次）" % (sid, count))
    for name, count in names.items():
        if count > 1:
            report.error("name 重复：%s（%d 次）" % (name, count))
    for url, count in urls.items():
        if count > 1:
            report.error("url 重复：%s（%d 条记录）" % (url, count))

    # 已明确排除的原渠道标签（Agent 无法执行的线下/人工类），带原因
    excluded = set()
    for item in doc.get("excluded_legacy_labels") or []:
        if not isinstance(item, dict) or not item.get("label"):
            report.error("excluded_legacy_labels 每项需含 label")
            continue
        if not str(item.get("reason") or "").strip():
            report.error("excluded_legacy_labels 的 %s 缺少 reason" % item["label"])
        if item["label"] not in ALL_CSV_LABELS:
            report.error("excluded_legacy_labels 含未知标签：%s" % item["label"])
        excluded.add(item["label"])

    mapped = {label for s in sources for label in (s.get("legacy_labels") or [])}
    both = mapped & excluded
    if both:
        report.error("标签同时出现在信源与排除清单：%s" % "、".join(sorted(both)))
    missing_labels = ALL_CSV_LABELS - mapped - excluded
    extra_labels = mapped - ALL_CSV_LABELS
    if missing_labels:
        report.error("legacy_labels 未覆盖渠道标签，缺少：%s" % "、".join(sorted(missing_labels)))
    if extra_labels:
        report.error("legacy_labels 含字典外标签：%s" % "、".join(sorted(extra_labels)))

    for key, rec in fields_index.items():
        if key not in active_keys and rec.get("avail") != "X":
            report.error("非 X 级字段无生效信源：%s／%s／%s" % key)
        if len(rec.get("primary") or []) > 2 or len(rec.get("backup") or []) > 2:
            report.error("主信源至多 2 个、备信源至多 2 个：%s／%s／%s" % key)
    return sources, active_keys


def check_field_channels(channels, sources, report):
    alive = {s["id"]: s for s in sources if not s.get("deleted")}
    for key, refs in channels.items():
        if not isinstance(refs, list):
            report.error("%s／%s／%s：channels 不是列表" % key)
            continue
        seen = set()
        for ref in refs:
            if not isinstance(ref, dict):
                report.error("%s／%s／%s：channels 仍含非对象项 %r" % (key + (ref,)))
                continue
            sid, name, url = ref.get("id"), ref.get("name"), ref.get("url")
            if sid in seen:
                report.error("%s／%s／%s：信源 %s 重复" % (key + (sid,)))
            seen.add(sid)
            source = alive.get(sid)
            if not source:
                report.error("%s／%s／%s：引用不存在或已删除的信源 %r" % (key + (sid,)))
                continue
            if name != source["name"]:
                report.error("字段引用名称与信源表不一致：%r != %r" % (name, source["name"]))
            if url != source.get("url"):
                report.error("字段引用 URL 与信源表不一致：%r != %r" % (url, source.get("url")))


def check_sync(channels, active_keys, report):
    expected = {}
    for key, sids in active_keys.items():
        expected[key] = None
    diff = 0
    for key, sids in active_keys.items():
        refs = channels.get(key) or []
        got = {r.get("id") for r in refs if isinstance(r, dict)}
        want = set(sids)
        if got != want:
            diff += 1
            if diff <= 8:
                report.error("字段文件未同步：%s／%s／%s（缺 %s，多 %s）"
                             % (key + (sorted(want - got), sorted(got - want))))
    if diff > 8:
        report.error("……另有 %d 个字段未同步，请重跑 python3 csv_to_yaml.py" % (diff - 8))
    elif diff:
        report.error("共 %d 个字段未同步，请重跑 python3 csv_to_yaml.py" % diff)


def check_csv(sources, fields_index, csv_labels, report):
    """coverage 与 CSV 标签推导的差异（仅提示，允许人工收窄 coverage）。"""
    if csv_labels is None:
        return
    label2ids = collections.defaultdict(list)
    for s in sources:
        for label in s.get("legacy_labels") or []:
            label2ids[label].append(s["id"])
    for key, labels in csv_labels.items():
        expect = {sid for label in labels for sid in label2ids.get(label, [])}
        source_cov = {s["id"] for s in sources
                      if any(k == key for cov in (s.get("coverage") or [])
                             for k in [(cov.get("category"), cov.get("group"), f) for f in cov.get("fields") or []])}
        if expect != source_cov:
            report.warn("%s／%s／%s：CSV 推导 %d 个信源，coverage 实际 %d 个"
                        % (key + (len(expect), len(source_cov))))


def summarize(sources, active_keys, fields_count, channels, report):
    by_type = collections.Counter(s.get("type") for s in sources)
    by_cred = collections.Counter(s.get("credibility") for s in sources)
    flagged = [s["id"] for s in sources if (s.get("applicability") or {}).get("non_listed_flag")]
    per_field = [len(v) for v in active_keys.values()]
    print("\n=== 汇总 ===")
    print("信源：%d 条（生效 %d，已删除 %d）"
          % (len(sources), sum(1 for s in sources if not s.get("deleted")),
             sum(1 for s in sources if s.get("deleted"))))
    print("按类型：" + "；".join("%s %d" % (k, v) for k, v in by_type.most_common()))
    print("可信度：" + "；".join("%s星 %d" % (k, by_cred[k]) for k in sorted(by_cred, reverse=True)))
    print("非上市适用标记：%d 条（%s）" % (len(flagged), "、".join(flagged)))
    print("字段：%d 个；有信源的字段 %d 个；字段-信源关系 %d 条；每字段信源数 min/avg/max = %d/%.1f/%d"
          % (fields_count, len(per_field), sum(per_field),
             min(per_field), sum(per_field) / float(len(per_field)), max(per_field)))
    print("字段文件 channel 条目：%d" % sum(len(v) for v in channels.values()))


def check_stats(source_doc, field_doc, sources, channels, fields_index, report):
    """stats 块需与实际数据一致（由 csv_to_yaml.py 生成）。"""
    stats = source_doc.get("stats")
    if not isinstance(stats, dict):
        report.error("缺少 stats 块（统计由 csv_to_yaml.py 生成）")
        return
    cats = field_doc.get("categories") or []
    expect = {
        "categories": len(cats),
        "groups": sum(len(c.get("groups") or []) for c in cats),
        "fields": len(fields_index),
        "sources": len(sources),
        "channel_links": sum(len(v) for v in channels.values()),
    }
    for key, value in expect.items():
        if stats.get(key) != value:
            report.error("stats.%s：%r，实际 %r" % (key, stats.get(key), value))
    cm = collections.Counter((s.get("check_method") or "null") for s in sources)
    expect_cm = {"browser": cm.get("browser", 0), "http": cm.get("http", 0),
                 "api": cm.get("api", 0)}
    if cm.get("null"):
        expect_cm["null"] = cm["null"]
    if stats.get("check_method") != expect_cm:
        report.error("stats.check_method：%r，实际 %r" % (stats.get("check_method"), expect_cm))
    lg = collections.Counter(((s.get("access") or {}).get("login") or "null") for s in sources)
    expect_lg = {"免登录": lg.get("免登录", 0), "需登录": lg.get("需登录", 0)}
    if lg.get("不适用"):
        expect_lg["不适用"] = lg["不适用"]
    if stats.get("access_login") != expect_lg:
        report.error("stats.access_login：%r，实际 %r" % (stats.get("access_login"), expect_lg))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="比对字段文件是否与信源表同步")
    parser.add_argument("--csv", action="store_true", help="比对 CSV 标签推导（仅提示）")
    args = parser.parse_args()

    report = Report()
    source_doc = load_yaml(SOURCE_FILE, report, "信源表")
    field_doc = load_yaml(FIELD_FILE, report, "字段文件")
    if source_doc is None or field_doc is None:
        print_report(report)
        return 1

    fields_index, channels = load_field_index(field_doc, report)
    sources, active_keys = check_sources(source_doc, fields_index, report)
    check_field_channels(channels, sources, report)
    check_stats(source_doc, field_doc, sources, channels, fields_index, report)
    if args.check:
        check_sync(channels, active_keys, report)
    if args.csv:
        check_csv(sources, fields_index, load_csv_labels(report), report)

    summarize(sources, active_keys, len(fields_index), channels, report)
    print_report(report)
    return 1 if report.errors else 0


def print_report(report):
    print("\n=== 校验结果 ===")
    for msg in report.warnings:
        print("[warning] %s" % msg)
    for msg in report.errors:
        print("[error]   %s" % msg)
    if not report.errors and not report.warnings:
        print("通过：0 error / 0 warning")
    else:
        print("error %d / warning %d" % (len(report.errors), len(report.warnings)))


# 全量渠道标签（CSV 口径），供 legacy_labels 校验使用；在 main 前由 CSV 载入
ALL_CSV_LABELS = set()


def _init_labels():
    global ALL_CSV_LABELS
    if not os.path.exists(CSV_FILE):
        ALL_CSV_LABELS = set()
        return
    with io.open(CSV_FILE, "r", encoding="utf-8-sig", newline="") as fh:
        rows = [[clean(c) for c in r] for r in csv.reader(fh)]
    labels, cat, sub = set(), "", ""
    for r in rows[2:]:
        r = (r + [""] * 5)[:5]
        cat = r[0] or cat
        sub = r[1] or sub
        if not (cat and sub and r[2]):
            continue
        for ch in split_top(r[4]):
            labels.add(CHANNEL_ALIASES.get(ch, ch))
    ALL_CSV_LABELS = labels


_init_labels()

if __name__ == "__main__":
    sys.exit(main())
