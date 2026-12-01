#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""采集结果 → 情报库 的统一出口（页面指纹变化、浏览器版资讯采集器共用）。

为什么要有这一层
    采集脚本只负责「发现」，发现的东西必须进入同一条人工复核流程（情报库 status=待复核），
    否则会散落在各处的临时文件里没人读。这里是唯一写入点，复用 intel.py 的校验与去重，
    不绕过它：来源/企业/字段必须在册、同一 URL 只入一次、状态一律从「待复核」开始。

用法（被其它脚本 import）
    from intel_sink import submit
    submit(title=..., summary=..., url=..., published="2026-12-01", source="企业官网",
           company="容联", fields=["主力产品/服务清单"])  -> ("added"|"duplicate"|"rejected", 说明)
"""
from __future__ import print_function

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
INTEL = os.path.join(HERE, "intel.py")


def submit(title, summary, url, published, source, company, fields, collected=None, summary_by=""):
    """调用 intel.py add。不吞错：被拒绝时把原因原样返回，由调用方决定是否告警。"""
    cmd = [sys.executable, INTEL, "add",
           "--title", title[:200],
           "--summary", summary[:150],            # 模板要求 150 字内
           "--url", url,
           "--published", published,
           "--source", source,
           "--company", company if isinstance(company, str) else ",".join(company),
           "--field", fields if isinstance(fields, str) else ",".join(fields)]
    if collected:
        cmd += ["--collected", collected]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          universal_newlines=True)
    out = (proc.stdout or "") + (proc.stderr or "")
    if proc.returncode == 0:
        # add 不带 summary_by；摘要若是脚本/人工写的，入库后补记生成者，便于复核时区分
        if summary_by:
            new_id = out.strip().split()[-1]
            subprocess.run([sys.executable, INTEL, "review", new_id, "--summary", summary[:150],
                            "--summary-by", summary_by], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return "added", out.strip()
    if proc.returncode == 2 and "重复" in out:
        return "duplicate", out.strip()
    return "rejected", out.strip()


if __name__ == "__main__":
    sys.exit("这是库模块，请由 site_watch.py / news_watch.py 调用")
