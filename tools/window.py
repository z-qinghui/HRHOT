#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集时间窗口：读 config/采集节奏.yaml 的 windows，换算成具体日期。

baseline.py（工作清单）与 news_watch.py（资讯采集）共用，保证「全量 / 近一月 / 近半年」只有一处定义。

    python3 tools/window.py            # 打印三个窗口今天对应的起止日期
"""
from __future__ import print_function

import datetime
import io
import os
import sys

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
CADENCE = os.path.join(os.path.dirname(HERE), "config", "采集节奏.yaml")
KIND_NAMES = {"snapshot": "现状快照", "news": "资讯", "milestone": "里程碑事件", "disclosure": "临时公告",
              "bid": "招投标", "review": "口碑"}


def load():
    with io.open(CADENCE, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def names(cfg=None):
    return list(((cfg or load()).get("windows") or {}).keys())


def get(key=None, cfg=None):
    """返回 (窗口键, 窗口定义)。key 为空取 default_window；未知键直接退出。"""
    cfg = cfg or load()
    wins = cfg.get("windows") or {}
    key = key or cfg.get("default_window")
    if key not in wins:
        sys.exit("未知窗口 %r，可选：%s" % (key, " / ".join(wins)))
    return key, wins[key]


def floor(win, kind, today=None):
    """某类内容的最早发布日期；现状快照（0 天）返回 None = 不按时间筛。"""
    days = int((win.get("kinds") or {}).get(kind) or 0)
    if days <= 0:
        return None
    return (today or datetime.date.today()) - datetime.timedelta(days=days)


def span(win, kind, today=None):
    """人读的范围说明，如「2026-06-05 ~ 2026-12-02（近 180 天）」。"""
    today = today or datetime.date.today()
    f = floor(win, kind, today)
    if f is None:
        return "当前快照，不按时间筛"
    return "%s ~ %s（近 %d 天）" % (f, today, (today - f).days)


def is_incremental(key, win):
    """增量窗口：除了待采字段，还要复核核验日期早于窗口起点的已采字段。"""
    return key != "full"


def main():
    cfg = load()
    for key in names(cfg):
        _, win = get(key, cfg)
        print("%-5s %s" % (key, win.get("name")))
        for kind in (win.get("kinds") or {}):
            print("      %-6s %s" % (KIND_NAMES.get(kind, kind), span(win, kind)))
    print("定期报告：%s" % cfg.get("disclosure_rule"))


if __name__ == "__main__":
    main()
