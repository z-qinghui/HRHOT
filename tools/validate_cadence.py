#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 config/采集节奏.yaml 与字段表、信源表的一致性。

检查项（任一失败 → 退出码 1）
  1. 4 档分组合计必须覆盖字段表的全部分组，不重复、不遗漏、不多余；
  2. 每档引用的信源 id 必须存在于 采集渠道信源.yaml 且未删除；
  3. trigger 必须是 auto / semi / manual；
  4. 凡标 auto 的档，不得包含 login_required 的信源，也不得含 cninfo-api（token 2 小时过期）；
  5. 输出每档字段数 / 高优先字段数，供 AGENT.md §5.0-B 的数字核对。

用法
    python3 tools/validate_cadence.py
"""
from __future__ import print_function

import io
import os
import sys

try:
    import yaml
except ImportError:
    sys.exit("缺少 PyYAML：pip3 install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(os.path.dirname(HERE), "config")


def load(name):
    with io.open(os.path.join(CONFIG, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def main():
    cadence = load("采集节奏.yaml")
    fields = load("竞对信息采集字段.yaml")
    sources = load("采集渠道信源.yaml")

    errors = []
    live_ids = {s["id"] for s in sources["sources"] if not s.get("deleted")}

    # 字段表：{(类, 组): (字段数, 高优先数)}
    truth = {}
    for cat in fields["categories"]:
        for grp in cat["groups"]:
            high = sum(1 for f in grp["fields"] if f.get("priority") == "高")
            truth[(cat["name"], grp["name"])] = (len(grp["fields"]), high)

    seen = {}
    valid_triggers = set((cadence.get("triggers") or {}).keys())
    print("档位   字段数  高优先  节奏")
    total = total_high = 0
    for tier in cadence["tiers"]:
        tid = tier["id"]
        if tier.get("trigger") not in valid_triggers:
            errors.append("%s：trigger=%r 不在 %s" % (tid, tier.get("trigger"), sorted(valid_triggers)))
        n = h = 0
        for g in tier["groups"]:
            key = (g["category"], g["group"])
            if key not in truth:
                errors.append("%s：分组 %s/%s 不在字段表中" % (tid, key[0], key[1]))
                continue
            if key in seen:
                errors.append("%s：分组 %s/%s 已在 %s 中出现（重复分档）" % (tid, key[0], key[1], seen[key]))
            seen[key] = tid
            n += truth[key][0]
            h += truth[key][1]
        total += n
        total_high += h

        for sid in tier.get("sources") or []:
            if sid not in live_ids:
                errors.append("%s：信源 %r 不存在或已删除" % (tid, sid))
        for sid in tier.get("login_required") or []:
            if sid not in live_ids:
                errors.append("%s：login_required 里的信源 %r 不存在" % (tid, sid))

        if tier.get("trigger") == "auto":
            bad = set(tier.get("login_required") or []) & set(tier.get("sources") or [])
            if bad:
                errors.append("%s：auto 档不得含登录态信源 %s" % (tid, sorted(bad)))
            if "cninfo-api" in (tier.get("sources") or []):
                errors.append("%s：auto 档不得含 cninfo-api（token 2 小时过期）" % tid)
        print("%-5s %6d %7d  %s（%s）" % (tid, n, h, tier.get("cadence"), tier.get("trigger")))

    missing = [k for k in truth if k not in seen]
    for k in missing:
        errors.append("字段表分组 %s/%s 没有归入任何一档" % k)

    truth_total = sum(v[0] for v in truth.values())
    truth_high = sum(v[1] for v in truth.values())
    print("合计 %6d %7d  （字段表：%d / %d，共 %d 个分组）" % (
        total, total_high, truth_total, truth_high, len(truth)))
    if total != truth_total:
        errors.append("4 档字段总数 %d ≠ 字段表 %d" % (total, truth_total))

    print()
    if errors:
        for e in errors:
            print("[error] " + e)
        print("error %d" % len(errors))
        return 1
    print("通过：0 error（4 档完整覆盖 %d 个分组 / %d 字段）" % (len(truth), truth_total))
    return 0


if __name__ == "__main__":
    sys.exit(main())
