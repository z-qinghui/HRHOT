#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T0 采集的编排与验收。步骤与时间窗口定义见 config/采集节奏.yaml。

  plan   <简称> [--window full|1m|6m]
                  出这张卡的分步工作清单：每一步（B1~B10）涉及哪些字段、去哪个信源、按什么口径、往回看多久。
                  full 全量（默认）：待采 + 渠道未执行的字段；1m / 6m 增量：另加核验日期早于窗口起点的已采字段
  report <简称…>  验收报告：按分组/可得性统计 已采/应采、列出仍待采的字段、渠道未执行的字段、低置信字段
                  （不带简称 = 友商清单全部）；--write 同时写 process/baseline/<日期>-验收报告.md
  退出码：report 时任一张卡仍有 ⬜ 待采 → 1（T0 未验收通过）

本脚本不联网、不采集：S 级走 qcc.py / cninfo.py，W/M 级由 Agent 按 plan 用浏览器逐信源取证后
`card.py src` + `card.py set` 落卡。它只回答「还差什么、去哪采、验收过没过」。
"""
import argparse, collections, datetime, io, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import yaml
import card as C
import window as W

AV = ["S", "W", "M", "I", "X"]
AVN = {"S": "API直取", "W": "公开网页", "M": "登录/口碑", "I": "推断", "X": "不可得"}


def companies():
    with io.open(os.path.join(C.CONFIG, "友商清单.yaml"), encoding="utf-8") as fh:
        return (yaml.safe_load(fh) or {}).get("companies") or []


def load_card(short):
    path = os.path.join(C.CARDS, short + ".md")
    if not os.path.exists(path):
        sys.exit("没有卡片：%s（先 card.py init %s）" % (path, short))
    t = C.load(path)
    return path, t, C.fm_get(t, "listed") == "是"


def step_of(spec, av):
    """字段归到 T0 的哪一步：按主信源判断。"""
    prim = [p.split(":")[0] for p in spec.get("primary") or []]
    if av == "I":
        return "B9"
    if "qcc" in prim[:1]:
        return "B1"
    if "cninfo-api" in prim[:1]:
        return "B2"
    if prim and prim[0] in ("cninfo", "eastmoney-research", "hkex"):
        return "B4"
    if prim and prim[0] in ("ccgp", "std-samr"):
        return "B6"
    if prim and prim[0] in ("liepin", "boss-zhipin", "campus-site", "nowcoder", "yingjiesheng"):
        return "B7"
    if prim and prim[0] in ("maimai", "jobui"):
        return "B8"
    if prim and prim[0] in ("jiemian", "36kr", "sogou-weixin"):
        return "B5"
    return "B3"


def cmd_plan(a):
    path, t, listed = load_card(a.company)
    specs = C.field_specs()
    cfg = W.load()
    steps = cfg.get("steps") or []
    wkey, win = W.get(a.window, cfg)
    today = datetime.date.today()
    meta = C.company_meta(a.company)
    # 增量窗口：核验日期早于窗口起点的已采字段也要复核
    days = max([int(v or 0) for v in (win.get("kinds") or {}).values()] or [0])
    cutoff = str(today - datetime.timedelta(days=days)) if W.is_incremental(wkey, win) and days else None
    todo = []
    for f in C.fields(t):
        if f["status"].startswith("⬜") or not f["status"]:
            todo.append((f, "待采"))
        elif f["status"].startswith("➖") and f["value"].startswith("渠道未执行"):
            todo.append((f, "补采"))
        elif cutoff and C.filled(f) and (f["date"] or "") < cutoff:
            todo.append((f, "复核"))
    by = collections.OrderedDict((s["id"], []) for s in steps)
    for f, why in todo:
        sp = specs.get(f["id"], {})
        by.setdefault(step_of(sp, C.avail_of(sp, listed)), []).append((f, sp, why))
    cnt = collections.Counter(w for _, w in todo)
    print("# T0 工作清单 · %s（%s｜%s）" % (a.company, meta.get("full") or "", "上市轨" if listed else "非上市轨"))
    print("主体口径：%s" % C.entity_line(meta))
    print("窗口：%s（--window %s）｜ 字段范围：%s" % (win.get("name"), wkey, win.get("fields")))
    print("涉及 %d 个字段（待采 %d、补采 %d、复核 %d）；卡片 %s" % (
        len(todo), cnt["待采"], cnt["补采"], cnt["复核"], os.path.relpath(path, C.ROOT)))
    print("定期报告：%s\n" % cfg.get("disclosure_rule"))
    for s in steps:
        rows = by.get(s["id"]) or []
        kind = s.get("window") or "snapshot"
        print("## %s ｜ %s ｜ 登录/凭证：%s ｜ 涉及字段 %d 个" % (s["id"], s["do"], s.get("login") or "否", len(rows)))
        print("  时间范围（%s）：%s" % (W.KIND_NAMES.get(kind, kind), W.span(win, kind, today)))
        if s["id"] == "B5":
            print("  里程碑事件（%s 等）：%s" % ("、".join((cfg.get("milestone_keywords") or [])[:6]),
                                         W.span(win, "milestone", today)))
        for f, sp, why in rows:
            print("  - [%s] %s %s [%s] ｜ 主 %s ｜ 备 %s ｜ %s%s" % (
                why, f["id"], f["name"], f["prio"], "、".join(sp.get("primary") or []) or "—",
                "、".join(sp.get("backup") or []) or "—", sp.get("rule") or "",
                "｜上次核验 %s" % f["date"] if why == "复核" else ""))
        print()
    print("带发布日期的内容只取上述时间范围内的；窗口外的旧内容不入库、不落卡。")
    print("落卡：card.py src <卡> --id <信源id> --url <具体页面URL> --excerpt <摘录> → card.py set <卡> <字段ID> --value … --src S# --conf N --status 已验证")
    print("查无：card.py set <卡> <字段ID> --status 不适用 --value '已查无此项：<查了哪些信源、日期>'")


def stat(short):
    path, t, listed = load_card(short)
    specs = C.field_specs()
    fs = C.fields(t)
    rows = []
    for f in fs:
        sp = specs.get(f["id"], {})
        rows.append((f, C.avail_of(sp, listed), f["id"][:5]))
    return path, t, listed, rows


def cmd_report(a):
    shorts = a.company or [c["short"] for c in companies()]
    out, fail = [], False
    out.append("# T0 验收报告（%s）\n" % C.today())
    out.append("| 友商 | 轨 | 已采/应采 | 完成度 | 高优先 | 已验证 | 低置信 | 查无/未执行 | 不适用(不计分母) | 仍待采 | 验收 |")
    out.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    detail = []
    for short in shorts:
        path, t, listed, rows = stat(short)
        due = [r for r in rows if not C.excluded(r[0])]
        done = [r for r in due if C.filled(r[0])]
        todo = [r for r in due if r[0]["status"].startswith("⬜") or not r[0]["status"]]
        missed = [r for r in due if r[0]["status"].startswith("➖")]
        hi = [r for r in due if r[0]["prio"] == "高"]
        hi_done = [r for r in hi if C.filled(r[0])]
        low = [r for r in done if r[0]["value"].startswith(C.LOW)]
        ver = [r for r in done if r[0]["status"].startswith("✅")]
        na = [r for r in rows if C.excluded(r[0])]
        ok = not todo
        fail = fail or not ok
        out.append("| %s | %s | %d/%d | %.1f%% | %d/%d | %d | %d | %d | %d | %d | %s |" % (
            short, "上市" if listed else "非上市", len(done), len(due), len(done) * 100.0 / max(1, len(due)),
            len(hi_done), len(hi), len(ver), len(low), len(missed), len(na), len(todo),
            "✅ 通过" if ok else "❌ 未通过"))
        d = ["\n## %s\n" % short, "**按可得性**（已采/应采）：" + "；".join(
            "%s %s %d/%d" % (av, AVN[av], sum(1 for r in done if r[1] == av), sum(1 for r in due if r[1] == av))
            for av in AV if any(r[1] == av for r in due)), ""]
        d.append("| 分组 | 已采/应采 | 查无/未执行 | 不适用 | 待采 |")
        d.append("| --- | --- | --- | --- | --- |")
        for g in sorted({r[2] for r in rows}):
            d.append("| %s | %d/%d | %d | %d | %d |" % (
                g, sum(1 for r in done if r[2] == g), sum(1 for r in due if r[2] == g),
                sum(1 for r in missed if r[2] == g),
                sum(1 for r in na if r[2] == g), sum(1 for r in todo if r[2] == g)))
        kinds = collections.Counter(r[0]["value"].split("：")[0].split("（")[0] for r in na + missed)
        d.append("\n**➖ 原因分布**：" + "；".join("%s %d" % kv for kv in kinds.most_common()))
        nf = [r for r in missed if r[0]["value"].startswith("已查无此项")]
        if nf:
            d.append("\n**已查无此项（仍计入应采）**：" + "、".join("%s %s" % (r[0]["id"], r[0]["name"]) for r in nf))
        skipped = [r for r in missed if r[0]["value"].startswith("渠道未执行")]
        if skipped:
            d.append("\n**渠道未执行（不是「无数据」，条件具备后需补采）**：" + "、".join(
                "%s %s" % (r[0]["id"], r[0]["name"]) for r in skipped))
        if todo:
            d.append("\n**仍待采（验收未通过）**：" + "、".join("%s %s〔%s〕" % (r[0]["id"], r[0]["name"], r[1]) for r in todo))
        detail += d
    text = "\n".join(out + detail) + "\n"
    print(text)
    if a.write:
        folder = os.path.join(C.PROCESS, "baseline")
        os.makedirs(folder, exist_ok=True)
        p = os.path.join(folder, "%s-验收报告.md" % C.today())
        with io.open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        print("已写", os.path.relpath(p, C.ROOT))
    sys.exit(1 if fail else 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("plan"); x.add_argument("company")
    x.add_argument("--window", choices=W.names(), help="采集时间窗口，缺省 full（全量）")
    x.set_defaults(fn=cmd_plan)
    x = s.add_parser("report"); x.add_argument("company", nargs="*"); x.add_argument("--write", action="store_true")
    x.set_defaults(fn=cmd_report)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
