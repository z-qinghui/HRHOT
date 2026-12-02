# -*- coding: utf-8 -*-
"""逐条实测信源的检索入口是否真的能用。

方法：对每条 search_url 代入样本企业名（默认「第四范式」），用浏览器 UA 发起 HTTP GET，
跟随跳转，检查状态码、响应体大小、页面标题与风控/登录特征，给出可用性判定。
注意：本脚本不做 JS 渲染，前端渲染型站点（SPA）只能判到「需JS渲染」，需人工在浏览器确认。

用法：
    python3 tools/check_sources.py                 # 只出报告
    python3 tools/check_sources.py --write         # 同时把 last_checked / check_result 写回信源表
    python3 tools/check_sources.py --sample 商汤   # 换样本企业
报告输出：process/信源可用性检查.md 的「HTTP 基线」分节（与浏览器复核合并为一份报告，
已有浏览器复核结论的条目只列在「浏览器复核」分节，不在本节重复）
"""
import argparse
import datetime
import io
import os
import re
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request

import yaml

from source_report import REPORT_FILE, update_section

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
SOURCE_FILE = os.path.join(ROOT, "config", "采集渠道信源.yaml")

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
RISK_WORDS = ("验证码", "安全验证", "访问过于频繁", "请完成验证", "人机验证", "antispider")
JS_MARKERS = ("<div id=\"app\"></div>", "__NUXT__", "__NEXT_DATA__", "window.__INITIAL_STATE__",
              "id=\"root\"></div>")

VERDICT_ENUM = ["可用", "需登录", "反爬", "需JS渲染", "可达未确认", "不可用", "无检索入口"]


def fetch(url):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    })
    try:
        with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
            raw = resp.read()
            return resp.status, resp.geturl(), raw
    except urllib.error.HTTPError as exc:
        raw = exc.read() if hasattr(exc, "read") else b""
        return exc.code, url, raw
    except Exception as exc:  # 网络错误、超时、证书等
        return None, url, str(exc).encode("utf-8")


def decode(raw):
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def title_of(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
    return re.sub(r"\s+", " ", m.group(1)).strip()[:60] if m else ""


def judge(status, final_url, raw, sample):
    if status is None:
        return "不可用", "请求失败：%s" % decode(raw)[:60]
    if status in (403, 412, 418, 429):
        return "反爬", "HTTP %s（风控/限流）" % status
    if status >= 400:
        return "不可用", "HTTP %s" % status
    size = len(raw)
    if size < 800:
        return "不可用", "响应仅 %d 字节（空页/被拦截）" % size
    html = decode(raw)
    title = title_of(html)
    if any(word in html for word in RISK_WORDS):
        return "反爬", "出现验证/风控提示"
    if "login" in final_url.lower() or "登录" in title:
        return "需登录", "跳转登录页（%s）" % final_url[:70]
    if "404" in title or "页面不存在" in html:
        return "不可用", "404"
    if sample in html:
        return "可用", "页面含样本企业名「%s」" % sample
    if any(marker in html for marker in JS_MARKERS):
        return "需JS渲染", "页面为前端渲染壳（%s）" % (title or "无标题")
    return "可达未确认", "HTTP %s，未见样本内容，需人工确认（%s）" % (status, title or "无标题")


def write_results(results):
    """按行回填 check_result / last_checked，保留信源表原有排版（块/行内混排）。"""
    text = io.open(SOURCE_FILE, "r", encoding="utf-8").read()
    out, current = [], None
    for line in text.splitlines():
        match = re.match(r"^  - id: (\S+)$", line)
        if match:
            current = match.group(1)
        if current in results:
            verdict, checked, method = results[current]
            for key, value in (("check_result", verdict), ("last_checked", checked),
                               ("check_method", method)):
                if re.match(r"^\s+%s:" % key, line):
                    indent = line[:len(line) - len(line.lstrip())]
                    if value is None:
                        line = "%s%s: null" % (indent, key)
                    elif key == "last_checked":
                        line = "%s%s: '%s'" % (indent, key, value)
                    else:
                        line = "%s%s: %s" % (indent, key, value)
        out.append(line)
    with io.open(SOURCE_FILE, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", default="第四范式", help="实测用样本企业名")
    parser.add_argument("--write", action="store_true", help="把结果写回信源表")
    parser.add_argument("--force-http", action="store_true",
                        help="已有浏览器复核（check_method=browser）的条目也覆盖")
    args = parser.parse_args()

    with io.open(SOURCE_FILE, "r", encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    sources = doc.get("sources") or []
    sample_q = urllib.parse.quote(args.sample)
    today = datetime.date.today().isoformat()

    rows, browser_skipped = [], 0
    for src in sources:
        if src.get("deleted"):
            continue
        search_url = src.get("search_url")
        if src.get("check_method") == "api" and not args.force_http:
            rows.append((src["id"], src["name"], search_url, src.get("check_result"),
                         "API 接入，不做 HTTP 检查" + ("；" + src["search_note"] if src.get("search_note") else "")))
            continue
        if src.get("check_method") == "browser" and not args.force_http:
            browser_skipped += 1            # 结论列在报告的「浏览器复核」分节
            continue
        if not search_url:
            verdict, evidence = "无检索入口", src.get("search_note") or "未提供检索入口"
        else:
            url = search_url.replace("{企业名称}", sample_q)
            url = urllib.parse.quote(url, safe=":/?&=#%+")
            status, final_url, raw = fetch(url)
            verdict, evidence = judge(status, final_url, raw, args.sample)
            print("%-22s %-10s %s" % (src["id"], verdict, url[:80]))
        src["check_result"] = verdict
        src["check_method"] = "http" if search_url else src.get("check_method")
        src["last_checked"] = today if search_url else None
        rows.append((src["id"], src["name"], search_url, verdict, evidence))

    counts = {}
    for _, _, _, verdict, _ in rows:
        counts[verdict] = counts.get(verdict, 0) + 1

    lines = [
        "- 检查时间：%s" % today,
        "- 样本企业：%s" % args.sample,
        "- 方法：浏览器 UA 发起 HTTP GET 并跟随跳转，检查状态码、响应大小、标题、风控与登录特征；"
        "**不做 JS 渲染**，前端渲染型站点只判到「需JS渲染」，需在浏览器人工复核。",
        "- 范围：未做浏览器复核的条目 %d 条；另有 %d 条已有浏览器复核结论，见「浏览器复核」分节。"
        % (len(rows), browser_skipped),
        "- 结论分布：%s" % ("；".join("%s %d" % (k, v) for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
                            or "—"),
        "",
        "| 信源 | 检索入口 | 判定 | 依据 |",
        "|---|---|---|---|",
    ]
    for sid, name, search_url, verdict, evidence in rows:
        lines.append("| %s `%s` | %s | %s | %s |" % (
            name, sid, ("`%s`" % search_url) if search_url else "—", verdict, evidence))
    lines += [
        "",
        "### 人工复核建议",
        "",
        "- 「需JS渲染」：用浏览器打开确认结果是否能加载（招聘、社区类多为前端渲染）。",
        "- 「可达未确认」：HTTP 正常但页面未含样本企业名，可能是结果区异步加载或需登录。",
        "- 「不可用 / 反爬」：在信源表把 search_url 置 null 并写 search_note，或换成可用的入口。",
    ]
    update_section("http", lines)

    if args.write:
        write_results({src["id"]: (src.get("check_result"), src.get("last_checked"),
                                   src.get("check_method")) for src in sources})

    print("\n报告：%s（HTTP 基线分节）" % os.path.basename(REPORT_FILE))
    print("分布：" + "；".join("%s %d" % (k, v) for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
