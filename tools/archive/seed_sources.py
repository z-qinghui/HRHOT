# -*- coding: utf-8 -*-
"""一次性播种「采集渠道信源.yaml」：把原表 44 个渠道标签展开为 24 条具体信源。

输入：input/竞对信息采集规整表 - Sheet4.csv（字段结构 + 采集渠道建议）
输出：config/采集渠道信源.yaml（信源主数据）

规则：
1. 原表一个渠道标签可展开为多个具体站点（招聘平台 → BOSS直聘 / 猎聘 / 拉勾 / 智联 / 前程无忧）。
2. 一个站点可承接多个原标签（脉脉 ← 脉脉、员工分享、员工爆料、职场社群、行业薪酬报告），
   用 legacy_labels 保留来源，便于追溯与后续重建映射。
3. 每条信源的 coverage（采集定位）= 其 legacy_labels 对应字段的并集，字段名与字段文件完全一致，
   保证原表 853 条字段-渠道关系零丢失。
4. 每条信源同时给出「首页 url」与「检索入口 search_url」：search_url 是含 {企业名称}
   占位符的站内检索地址，采集时只需代入企业名称即可逐站检索；没有公开检索入口的填
   null，并在 search_note 说明检索方式或限制。
5. 文件已存在时拒绝覆盖（沿用 industry/sources.json 的做法），需显式 --force。

用法：python3 tools/seed_sources.py [--force]
"""
import argparse
import csv
import datetime
import io
import os
import sys

import yaml

from csv_to_yaml import (CHANNEL_ALIASES, FIELD_EXPANSIONS, OVERRIDES,
                         IndentDumper, clean, split_top)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
SRC = os.path.join(ROOT, "input", "竞对信息采集规整表 - Sheet4.csv")
DST = os.path.join(ROOT, "config", "采集渠道信源.yaml")
TODAY = datetime.date.today().isoformat()


class FlowList(list):
    """行内输出（[a, b]）。"""


class FlowDict(dict):
    """行内映射（{k: v}）。"""


def _rep_flow_list(dumper, data):
    return dumper.represent_sequence("tag:yaml.org,2002:seq", list(data), flow_style=True)


def _rep_flow_dict(dumper, data):
    return dumper.represent_mapping("tag:yaml.org,2002:map", dict(data), flow_style=True)


IndentDumper.add_representer(FlowList, _rep_flow_list)
IndentDumper.add_representer(FlowDict, _rep_flow_dict)

TYPE_ORDER = [
    "官方披露", "工商与企业数据库", "知识产权与专利", "财经与行业媒体", "创投平台",
    "研究机构与数据", "券商研报", "招聘平台", "职场社区与点评", "企业自有站点",
    "自媒体", "应用商店", "舆情监测", "技术社区", "薪酬与人才咨询",
]

DICTIONARY = {
    "type": FlowList(TYPE_ORDER),
    "credibility_scale": {
        5: "法定披露/官方原始记录",
        4: "权威数据库/企业官方一手",
        3: "行业媒体/公开招聘信息/第三方研究",
        2: "二手转述/匿名员工自述",
        1: "传闻/单一匿名线索",
        0: "不可用",
    },
    "access_login": FlowList(["免登录", "需登录", "不适用"]),
    "access_cost": FlowList(["免费", "部分收费", "收费", "不适用"]),
    "access_openness": FlowList(["公开", "半公开", "非公开"]),
    "applicability": FlowList(["适用", "部分适用", "不适用"]),
}


def src(id, name, type_, *, url=None, credibility=3,
        login="免登录", cost="免费", openness="公开",
        listed="适用", non_listed="不适用", flag=False, note="",
        reason="", labels=()):
    return {
        "id": id,
        "name": name,
        "type": type_,
        "url": url,
        "credibility": credibility,
        "access": FlowDict(login=login, cost=cost, openness=openness),
        "applicability": FlowDict(
            listed=listed, non_listed=non_listed,
            non_listed_flag=flag, non_listed_note=note,
        ),
        "reason": reason,
        "legacy_labels": FlowList(labels),
    }


# --- 24 条信源元数据（顺序即文件顺序，仅在末尾追加新记录） -------------------
SOURCE_META = [
    # 官方披露
    src("cninfo", "巨潮资讯网", "官方披露", url="https://www.cninfo.com.cn/", credibility=5,
        listed="适用", non_listed="不适用", note="仅覆盖上市/挂牌公司法定披露",
        reason="A股公告、年报与股权激励计划全文，一手法定披露，可核验营收结构与激励条款。",
        labels=["招股书/年报", "招股书/公告", "招股书/股权激励公告", "投融资公告", "合作公告"]),
    src("sse", "上海证券交易所", "官方披露", url="https://www.sse.com.cn/", credibility=5,
        listed="适用", non_listed="不适用", note="仅覆盖沪市上市/挂牌公司",
        reason="沪市公司公告与招股说明书的第一发布渠道，可与巨潮口径互校。",
        labels=["招股书/年报", "招股书/公告", "招股书/股权激励公告"]),
    src("szse", "深圳证券交易所", "官方披露", url="https://www.szse.cn/", credibility=5,
        listed="适用", non_listed="不适用", note="仅覆盖深市上市/挂牌公司",
        reason="深市公告原文，含问询回复等巨潮未单列的披露。",
        labels=["招股书/年报", "招股书/公告", "招股书/股权激励公告"]),
    # 工商与企业数据库
    src("qcc", "企查查", "工商与企业数据库", url="https://www.qcc.com/", credibility=4,
        login="需登录", cost="部分收费", non_listed="适用", flag=True,
        note="非上市企业工商与股权信息同样完整",
        reason="工商注册、股东实控、对外投资、资质与风险一站式，非上市企业同样覆盖。",
        labels=["企查查", "专利信息"]),
    src("tianyancha", "天眼查", "工商与企业数据库", url="https://www.tianyancha.com/", credibility=4,
        login="需登录", cost="部分收费", non_listed="适用", flag=True,
        note="可穿透非上市企业股权与关联方",
        reason="股权穿透与关联企业图谱，适合梳理集团与分公司关系。",
        labels=["天眼查"]),
    # 知识产权与专利
    src("cnipa", "国家知识产权局", "知识产权与专利", url="https://www.cnipa.gov.cn/", credibility=5,
        non_listed="适用", flag=True, note="专利商标对非上市企业同样公开",
        reason="专利、商标、著作权登记的一手数据，可与商业库互校。",
        labels=["知识产权局官网", "专利信息"]),
    # 财经与行业媒体
    src("36kr", "36氪", "财经与行业媒体", url="https://36kr.com/", credibility=3,
        non_listed="适用", flag=True, note="非上市企业融资与业务动态的主要报道源",
        reason="融资、估值、新业务与人事变动的首发报道，科技赛道覆盖密。",
        labels=["36氪", "创投分析", "行业分析"]),
    src("tmtpost", "钛媒体", "财经与行业媒体", url="https://www.tmtpost.com/", credibility=3,
        non_listed="适用", note="非上市企业产品技术报道较少，需交叉验证",
        reason="产品与技术路线报道偏深，适合补技术叙事。",
        labels=["行业媒体", "行业分析"]),
    src("jiemian", "界面新闻", "财经与行业媒体", url="https://www.jiemian.com/", credibility=3,
        non_listed="适用", note="非上市企业动态有覆盖但密度低",
        reason="公司动态与人事报道规范，适合整理时间线。",
        labels=["行业媒体", "媒体报道"]),
    src("caixin", "财新网", "财经与行业媒体", url="https://www.caixin.com/", credibility=4,
        login="需登录", cost="部分收费", non_listed="部分适用",
        note="非上市企业以合规与资本事件为主",
        reason="财经调查与合规报道权威，适合核查资本与风险事件。",
        labels=["媒体报道"]),
    src("thepaper", "澎湃新闻", "财经与行业媒体", url="https://www.thepaper.cn/", credibility=3,
        non_listed="部分适用", note="非上市企业多出现在区域产业报道",
        reason="地方与产业新闻覆盖广，适合补区域布局线索。",
        labels=["媒体报道"]),
    src("yicai", "第一财经", "财经与行业媒体", url="https://www.yicai.com/", credibility=3,
        non_listed="适用", note="非上市企业投融资与产业报道可参考",
        reason="产业与资本市场报道，适合跟踪战略与投融资。",
        labels=["媒体报道"]),
    src("sina-finance", "新浪财经", "财经与行业媒体", url="https://finance.sina.com.cn/", credibility=2,
        non_listed="部分适用", note="以转载为主，非上市信息需回溯原文",
        reason="转载聚合量大，用于快速检索与时间定位，需回溯原文。",
        labels=["媒体报道"]),
    # 研究机构与数据
    src("iresearch", "艾瑞咨询", "研究机构与数据", url="https://www.iresearch.com.cn/", credibility=4,
        cost="部分收费", non_listed="部分适用",
        note="第三方数据以头部企业为主，非上市样本有限",
        reason="市场规模与用户数据方法论公开，适合份额测算。",
        labels=["行业报告", "第三方数据机构"]),
    src("analysys", "易观分析", "研究机构与数据", url="https://www.analysys.cn/", credibility=4,
        login="需登录", cost="部分收费", non_listed="部分适用",
        note="非上市企业App数据可查但样本少",
        reason="App 活跃与行业榜单数据，适合核对用户规模口径。",
        labels=["行业报告", "第三方数据机构"]),
    # 券商研报
    src("eastmoney-research", "东方财富研报中心", "券商研报",
        url="https://data.eastmoney.com/report/", credibility=4,
        listed="适用", non_listed="不适用", note="研报以上市公司为主，非上市极少",
        reason="研报集中检索，适合快速取财务拆解与盈利预测。",
        labels=["券商研报"]),
    # 招聘平台
    src("boss-zhipin", "BOSS直聘", "招聘平台", url="https://www.zhipin.com/", credibility=3,
        non_listed="适用", flag=True, note="非上市企业无强制披露，招聘页是主要窗口",
        reason="在招岗位反推部门设置、扩招方向与薪资带宽区间。",
        labels=["招聘平台"]),
    src("liepin", "猎聘", "招聘平台", url="https://www.liepin.com/", credibility=3,
        non_listed="适用", flag=True, note="中高端岗位与薪酬报告覆盖非上市企业",
        reason="中高端岗位与人才/薪酬报告，适合看管理层与专家岗配置。",
        labels=["招聘平台", "行业人才报告", "行业薪酬报告"]),
    # 职场社区与点评
    src("maimai", "脉脉", "职场社区与点评", url="https://maimai.cn/", credibility=2,
        login="需登录", openness="半公开", non_listed="适用", flag=True,
        note="员工自述补充非上市企业组织与薪酬",
        reason="员工职级、薪资与组织变动的一手匿名信息，覆盖面最广。",
        labels=["脉脉", "员工分享", "员工爆料", "职场社群", "行业薪酬报告"]),
    src("jobui", "职友集", "职场社区与点评", url="https://www.jobui.com/", credibility=2,
        openness="半公开", non_listed="适用", flag=True, note="薪酬区间覆盖非上市企业",
        reason="按公司汇总薪酬区间与岗位分布，适合做初筛基线。",
        labels=["职场点评平台"]),
    src("yingjiesheng", "应届生求职网", "职场社区与点评", url="https://www.yingjiesheng.com/",
        credibility=3, non_listed="适用", note="校招信息覆盖非上市企业",
        reason="校招宣讲会与笔试面试信息聚合，适合看校招节奏与目标院校。",
        labels=["校招宣讲", "宣讲会信息"]),
    src("nowcoder", "牛客网", "职场社区与点评", url="https://www.nowcoder.com/", credibility=3,
        non_listed="适用", note="校招笔面信息覆盖非上市企业",
        reason="校招笔试与面经集中，适合反推岗位要求与薪资包。",
        labels=["校招宣讲", "宣讲会信息"]),
    # 企业自有站点
    src("company-site", "企业官网", "企业自有站点", credibility=4,
        non_listed="适用", flag=True, note="非上市企业官网常是唯一一手产品信息来源",
        reason="产品线、客户案例、招聘与合作公告的第一出处，非上市企业同样有官网。",
        labels=["官网", "产品页面", "品牌宣传", "招商资料", "发布会", "产品发布会", "合作公告"]),
    src("campus-site", "企业校招官网", "企业自有站点", credibility=4,
        non_listed="适用", flag=True, note="非上市企业校招页公开薪资与目标院校",
        reason="校招岗位、薪资包与目标院校说明最完整。",
        labels=["校招官网", "校招宣讲"]),
]

assert len(SOURCE_META) == 24, "信源元数据应为 24 条，当前 %d" % len(SOURCE_META)

# 每条信源的检索入口：(含 {企业名称} 的站内检索地址, 无检索入口时的说明)
# 采集时把 {企业名称} 替换成调研对象（如「第四范式」），逐条打开即可定位该企业信息。
SEARCH = {
    "cninfo": ("https://www.cninfo.com.cn/new/fulltextSearch?keyWord={企业名称}", None),
    "sse": ("https://www.sse.com.cn/home/search/index.shtml?webswd={企业名称}", None),
    "szse": ("https://www.szse.cn/application/search/index.html?keyword={企业名称}", None),
    "qcc": ("https://www.qcc.com/search?key={企业名称}", None),
    "tianyancha": ("https://www.tianyancha.com/search?key={企业名称}", "未登录会跳转登录页"),
    "cnipa": ("https://www.cnipa.gov.cn/jsearchfront/search.do?websiteid=100000000000000&pg=&p=&tpl=20&category=&q={企业名称}", None),
    "36kr": ("https://36kr.com/search/articles/{企业名称}", None),
    "tmtpost": ("https://www.tmtpost.com/search?q={企业名称}", None),
    "jiemian": ("https://a.jiemian.com/index.php?m=search&a=index&opt=old&msg={企业名称}", None),
    "caixin": ("https://search.caixin.com/newsearch/search?keyword={企业名称}", "部分内容需订阅"),
    "thepaper": ("https://www.thepaper.cn/searchResult?id={企业名称}", None),
    "yicai": ("https://www.yicai.com/search?keys={企业名称}", None),
    "sina-finance": ("https://biz.finance.sina.com.cn/suggest/lookup_n.php?country=&q={企业名称}", None),
    "iresearch": ("https://www.iresearch.com.cn/search?keyword={企业名称}", None),
    "analysys": ("https://www.analysys.cn/es/search?keyword={企业名称}", None),
    "eastmoney-research": ("https://so.eastmoney.com/web/s?keyword={企业名称}", None),
    "boss-zhipin": ("https://www.zhipin.com/web/geek/job?query={企业名称}", "浏览器实测跳登录页（未登录态）"),
    "liepin": ("https://www.liepin.com/zhaopin/?key={企业名称}", None),
    "maimai": ("https://maimai.cn/web/search_center?query={企业名称}", None),
    "jobui": ("https://www.jobui.com/cmp?keyword={企业名称}", None),
    "yingjiesheng": (None, "首页会弹登录框、站内职位检索需登录（q.yingjiesheng.com 检索页另需滑动验证）；免登录路径为宣讲会列表 https://my.yingjiesheng.com/xuanjianghui.html，在 input[name=word] 填企业名后回车检索（POST 表单，URL 参数无效），返回公司/学校/时间/地点"),
    "nowcoder": ("https://www.nowcoder.com/search?query={企业名称}", None),
    "company-site": ("https://www.bing.com/search?q={企业名称}+官网", "先定位官网域名，再访问官网页面"),
    "campus-site": ("https://www.bing.com/search?q={企业名称}+校园招聘", "先定位校招页，再访问"),
}
assert set(SEARCH) == {m["id"] for m in SOURCE_META}, "SEARCH 与 SOURCE_META 的 id 不一致"


def load_fields():
    """与 csv_to_yaml.py 完全一致的字段口径，附带该行的原渠道标签。"""
    with io.open(SRC, "r", encoding="utf-8-sig", newline="") as fh:
        rows = [[clean(c) for c in r] for r in csv.reader(fh)]
    header = rows[1][:5]
    assert header == ["一级大类", "二级字段分类", "细分信息字段", "采集优先级", "采集渠道建议"], header

    fields, cat, sub = [], "", ""
    for lineno, r in enumerate(rows[2:], start=3):
        r = (r + [""] * 5)[:5]
        cat = r[0] or cat
        sub = r[1] or sub
        if not (cat and sub and r[2]):
            continue
        names = []
        for n in split_top(r[2]):
            names.extend(FIELD_EXPANSIONS.get((lineno, n)) or [OVERRIDES.get((lineno, n), n)])
        labels = []
        for ch in split_top(r[4]):
            ch = CHANNEL_ALIASES.get(ch, ch)
            if ch not in labels:
                labels.append(ch)
        for name in names:
            fields.append({
                "category": cat, "group": sub, "field": name,
                "priority": r[3], "labels": labels,
            })
    return fields


def coverage_for(meta, fields):
    """该信源可采集的字段：按 category/group 分组，组与字段均保持字段文件顺序。"""
    order, buckets = [], {}
    for f in fields:
        if not (set(f["labels"]) & set(meta["legacy_labels"])):
            continue
        key = (f["category"], f["group"])
        if key not in buckets:
            buckets[key] = []
            order.append(key)
        if f["field"] not in buckets[key]:
            buckets[key].append(f["field"])
    return [
        FlowDict(category=c, group=g, fields=FlowList(buckets[(c, g)]))
        for c, g in order
    ]


def build_doc():
    fields = load_fields()
    all_labels = {label for f in fields for label in f["labels"]}
    mapped = {label for m in SOURCE_META for label in m["legacy_labels"]}

    sources = []
    for meta in SOURCE_META:
        search_url, search_note = SEARCH[meta["id"]]
        sources.append({
            "id": meta["id"],
            "name": meta["name"],
            "type": meta["type"],
            "url": meta["url"],
            "search_url": search_url,
            "search_note": search_note,
            "last_checked": None,
            "check_result": None,
            "check_method": None,
            "credibility": meta["credibility"],
            "access": meta["access"],
            "applicability": meta["applicability"],
            "reason": meta["reason"],
            "legacy_labels": meta["legacy_labels"],
            "coverage": coverage_for(meta, fields),
            "created_at": TODAY,
            "updated_at": TODAY,
            "deleted": False,
            "deleted_at": None,
        })

    return {
        "schema_version": 1,
        "title": "竞对信息采集渠道信源表（科技类友商调研）",
        "description": "每条信源含 URL、可信度、门槛、上市/非上市适用性、入选理由与采集定位；"
        "coverage 是字段与信源关系的唯一真源，竞对信息采集字段.yaml 的 channels 由脚本反查生成。",
        "updated_at": TODAY,
        "excluded_legacy_labels": [
            {"label": "行业交流", "reason": "线下访谈，Agent 无法执行，已从信源清单移除"},
            {"label": "产品体验", "reason": "需人工试用产品并主观判断，Agent 无法执行，已从信源清单移除"},
        ],
        "dictionary": DICTIONARY,
        "sources": sources,
    }, fields, all_labels, mapped


COMMENT = """\
# 竞对信息采集渠道信源表（主数据，人工维护）
#
# 维护约定
# - coverage 是「字段 ↔ 信源」关系的唯一真源；改完本文件后重跑：
#     python3 csv_to_yaml.py && python3 validate_sources.py
# - 新增信源：复制一条记录，改 id/name/url，按需填 coverage，created_at/updated_at 写当天。
# - 停用信源：deleted: true，并填 deleted_at（coverage 保留，恢复时置回 false/null 即可）。
# - URL 唯一：同一站点不要建两条记录；多渠道含义用 legacy_labels 合并。
# - id 稳定不变（URL 改了也不改 id），字段文件通过 id 引用。
#
# 字段口径
# - credibility：0-5，按 dictionary.credibility_scale。
# - access：login（免登录/需登录/不适用）、cost（免费/部分收费/收费/不适用）、openness（公开/半公开/非公开）。
# - applicability：listed / non_listed 各取 适用|部分适用|不适用；non_listed_flag=true
#   表示「非上市企业信息可获取且值得优先投入」（人工判断，不与 non_listed 等值推导）。
# - url 是站点首页；search_url 是检索入口，固定用 {企业名称} 占位（采集时代入调研对象名称）。
#   没有公开检索入口的信源，search_url 为 null，用 search_note 说明检索方式或限制。
# - legacy_labels：来源的原表渠道标签（44 个），用于追溯与重建映射。
#
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="覆盖已存在的信源表")
    args = parser.parse_args()

    if os.path.exists(DST) and not args.force:
        print("拒绝覆盖：%s 已存在（确需重建请加 --force）" % os.path.basename(DST), file=sys.stderr)
        return 1

    doc, fields, all_labels, mapped = build_doc()
    text = yaml.dump(doc, Dumper=IndentDumper, allow_unicode=True, sort_keys=False,
                     default_flow_style=False, width=100000)
    with io.open(DST, "w", encoding="utf-8") as fh:
        fh.write(COMMENT + text)

    links = sum(len(g["fields"]) for s in doc["sources"] for g in s["coverage"])
    print("生成 %s" % os.path.basename(DST))
    print("  信源 %d 条 | 字段-信源关系 %d 条 | 覆盖字段 %d 个 | 原标签 %d/%d"
          % (len(doc["sources"]), links, len(fields), len(mapped), len(all_labels)))
    if all_labels - mapped:
        print("  未映射标签：%s" % "、".join(sorted(all_labels - mapped)), file=sys.stderr)
        return 1
    print("  非上市适用标记：%d 条"
          % sum(1 for s in doc["sources"] if s["applicability"]["non_listed_flag"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
