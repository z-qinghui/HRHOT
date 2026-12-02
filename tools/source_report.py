# -*- coding: utf-8 -*-
"""信源可用性检查报告（合并版）的读写。

HTTP 基线（check_sources.py）与浏览器复核（browser_check.py）共用一份报告：
process/信源可用性检查.md。两个脚本各自只重写自己的分节，另一节原样保留。
分节用 HTML 注释标记定界：<!-- section:http --> ... <!-- /section:http -->。
"""
import io
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
REPORT_FILE = os.path.join(ROOT, "process", "信源可用性检查.md")

# 分节顺序即报告内的呈现顺序
SECTIONS = [("http", "HTTP 基线"), ("browser", "浏览器复核")]

HEADER = [
    "# 信源可用性检查",
    "",
    "- 本报告合并两层结论：「HTTP 基线」由 `tools/check_sources.py` 生成，"
    "「浏览器复核」由 `tools/browser_check.py` 生成；两个脚本各自只重写自己的分节。",
    "- 同一信源只出现在一节：已有浏览器复核结论（`check_method: browser`）的条目只列在「浏览器复核」，"
    "其余列在「HTTP 基线」；冲突时以浏览器结论为准。",
]


def read_sections(path=REPORT_FILE):
    """返回 {key: 分节正文}，文件不存在或分节缺失时对应键不出现。"""
    if not os.path.exists(path):
        return {}
    text = io.open(path, "r", encoding="utf-8").read()
    found = {}
    for key, _ in SECTIONS:
        m = re.search(r"<!-- section:%s -->\n(.*?)\n?<!-- /section:%s -->" % (key, key), text, re.S)
        if m:
            found[key] = m.group(1).rstrip("\n")
    return found


def update_section(key, body_lines, path=REPORT_FILE):
    """重写一个分节（body_lines 不含二级标题），其余分节保留。"""
    titles = dict(SECTIONS)
    if key not in titles:
        raise ValueError("未知分节：%s" % key)
    sections = read_sections(path)
    sections[key] = "\n".join(["## %s" % titles[key], ""] + list(body_lines)).rstrip("\n")
    lines = list(HEADER)
    for sec_key, title in SECTIONS:
        body = sections.get(sec_key) or "## %s\n\n（尚未生成）" % title
        lines += ["", "<!-- section:%s -->" % sec_key, body, "<!-- /section:%s -->" % sec_key]
    with io.open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path
