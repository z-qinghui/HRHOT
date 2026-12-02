#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""校验 config/采集节奏.yaml（只有 T0 一种模式 + 时间窗口）。

检查项（任一失败 → 退出码 1）
  1. 不得出现定时任务配置（cron / tiers / event_stream / triggers）；mode.scheduled_jobs 必须是 none；
  2. 必须有 full / 1m / 6m 三个窗口，每个窗口给全 6 类内容的天数（非负整数）；default_window 必须存在；
  3. 增量窗口的天数不得超过全量窗口的资讯天数以外的合理范围：1m 全部 ≤ 6m，且全量的每一类 ≥ 6m 对应类；
  4. 每个步骤的 window 必须是已定义的内容类别；步骤 id 不重复；
  5. 字段表里每个字段按主信源都能归到某个步骤（步骤覆盖全部字段）。

用法
    python3 tools/validate_cadence.py
"""
from __future__ import print_function

import collections
import io
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(os.path.dirname(HERE), "config")
sys.path.insert(0, HERE)

KINDS = ["snapshot", "news", "milestone", "disclosure", "bid", "review"]
BANNED = ["cron", "tiers", "event_stream", "triggers", "baseline"]


def load(name):
    with io.open(os.path.join(CONFIG, name), encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def main():
    cad = load("采集节奏.yaml")
    errors = []

    for k in BANNED:
        if k in cad:
            errors.append("出现已废弃的键 %r（项目只保留 T0，不设定时任务/分档）" % k)
    if (cad.get("mode") or {}).get("scheduled_jobs") != "none":
        errors.append("mode.scheduled_jobs 必须为 none")

    wins = cad.get("windows") or {}
    for need in ("full", "1m", "6m"):
        if need not in wins:
            errors.append("缺少窗口 %r" % need)
    if cad.get("default_window") not in wins:
        errors.append("default_window=%r 不在 windows 中" % cad.get("default_window"))
    for key, w in wins.items():
        kinds = w.get("kinds") or {}
        for k in KINDS:
            v = kinds.get(k)
            if not isinstance(v, int) or v < 0:
                errors.append("窗口 %s：kinds.%s 必须是非负整数天数，现为 %r" % (key, k, v))
        for k in kinds:
            if k not in KINDS:
                errors.append("窗口 %s：未知内容类别 %r" % (key, k))
    if not errors:
        for k in KINDS:
            a, b, c = wins["1m"]["kinds"][k], wins["6m"]["kinds"][k], wins["full"]["kinds"][k]
            if not a <= b <= c:
                errors.append("%s：应满足 1m ≤ 6m ≤ full，现为 %d / %d / %d" % (k, a, b, c))
    if not cad.get("milestone_keywords"):
        errors.append("milestone_keywords 为空（全量窗口靠它识别里程碑事件）")

    steps = cad.get("steps") or []
    ids = [s.get("id") for s in steps]
    for i, n in collections.Counter(ids).items():
        if n > 1:
            errors.append("步骤 id %s 重复" % i)
    for s in steps:
        if s.get("window") not in KINDS:
            errors.append("步骤 %s：window=%r 不是已定义的内容类别" % (s.get("id"), s.get("window")))

    # 步骤覆盖：字段按主信源归步骤（与 baseline.py plan 同一函数）
    import baseline as B
    import card as C
    per = collections.Counter()
    specs = C.field_specs()
    for fid, sp in specs.items():
        st = B.step_of(sp, sp.get("avail") or "W")
        per[st] += 1
        if st not in ids:
            errors.append("字段 %s 归到步骤 %s，但采集节奏里没有这一步" % (fid, st))

    print("窗口      " + "  ".join("%-10s" % k for k in KINDS))
    for key, w in wins.items():
        print("%-8s  " % key + "  ".join("%-10s" % (w.get("kinds") or {}).get(k) for k in KINDS))
    print("\n步骤  窗口类别     字段数")
    for s in steps:
        print("%-4s  %-11s  %d" % (s.get("id"), s.get("window"), per.get(s.get("id"), 0)))
    print("合计 %d 个字段" % sum(per.values()))

    print()
    if errors:
        for e in errors:
            print("[error] " + e)
        print("error %d" % len(errors))
        return 1
    print("通过：0 error（仅 T0；3 个窗口；%d 步覆盖 %d 个字段；无定时任务）" % (len(steps), sum(per.values())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
