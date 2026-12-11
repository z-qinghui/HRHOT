# -*- coding: utf-8 -*-
"""用真实浏览器复核信源检索入口。

引擎（--engine，缺省 auto）：
- auto（默认）：优先 cdp；web-access 的 CDP Proxy 未就绪时自动回退 playwright。
- cdp：经 web-access 技能的 CDP Proxy（localhost:3456）连用户日常 Chrome，带登录态。
  Proxy 由 `node ~/.agents/skills/web-access/scripts/check-deps.mjs` 拉起（run_browser_check.sh 会自动做）。
- playwright：Node Playwright 自带 Chromium，管道连接，不触发 Chrome 授权弹窗；登录态在独立 profile。

用法：
    python3 tools/browser_check.py                                  # 默认 auto（优先 CDP）+ 第四范式，只看结果
    python3 tools/browser_check.py --write                          # 回填信源表 + 重写 process/信源可用性检查.md 的「浏览器复核」分节
    python3 tools/browser_check.py --ids aiqicha,boss-zhipin --write # 登录后复测指定条目
    python3 tools/browser_check.py --report-only                    # 不测，只按信源表重写报告分节（手工改过 search_note 后用）
    python3 tools/browser_check.py --headed                         # 有窗口（首次登录用）
    python3 tools/browser_check.py --engine playwright --write      # 强制 Playwright
"""
import argparse
import datetime
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

import yaml

from source_report import REPORT_FILE, update_section

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
SOURCE_FILE = os.path.join(ROOT, "config", "采集渠道信源.yaml")
DEFAULT_PROXY = "http://127.0.0.1:3456"


def http_json(method, url, data=None, timeout=120):
    req = urllib.request.Request(url, data=(data.encode("utf-8") if data else None),
                                 method=method)
    return json.loads(urllib.request.urlopen(req, timeout=timeout).read())


def proxy_ready(base):
    try:
        health = http_json("GET", base + "/health", timeout=5)
        return bool(health.get("status") == "ok" and health.get("connected"))
    except Exception:
        return False


def evaluate(base, target, expression):
    return http_json("POST", base + "/eval?target=" + target, expression).get("value") or {}


def classify(info):
    title = info.get("title") or ""
    url = info.get("url") or ""
    text = title + " " + (info.get("snippet") or "")
    if (info.get("len") or 0) < 60:
        return "不可用", "页面空白或加载失败"
    if any(w in text for w in ("验证码", "安全验证", "访问异常", "访问过于频繁")):
        return "反爬", "出现验证/风控提示"
    if "login" in url.lower() or "登录" in title:
        return "需登录", "跳转登录页"
    if info.get("has"):
        return "可用", "页面命中样本企业"
    return "可达未确认", "页面渲染正常但未见样本内容"


def collect_playwright(todo, sample, wait, headed):
    targets = [{"id": s["id"], "url": s["search_url"].replace("{企业名称}", urllib.parse.quote(sample))}
               for s in todo]
    tmpdir = tempfile.mkdtemp(prefix="wa-pw-")
    targets_path = os.path.join(tmpdir, "targets.json")
    results_path = os.path.join(tmpdir, "results.json")
    with io.open(targets_path, "w", encoding="utf-8") as fh:
        json.dump(targets, fh, ensure_ascii=False)
    cmd = ["node", os.path.join(HERE, "browser_check_pw.mjs"), targets_path, results_path,
           sample, str(wait), "1" if headed else "0"]
    subprocess.run(cmd, check=True)
    with io.open(results_path, "r", encoding="utf-8") as fh:
        return {item["id"]: item for item in json.load(fh)}


def collect_cdp(todo, sample, wait, proxy):
    quoted = urllib.parse.quote(sample)
    js = ("(() => {const t=(document.body.innerText||'').replace(/\\s+/g,' ');"
          "return {title:document.title.slice(0,90),url:location.href.slice(0,150),"
          "len:t.length,has:(document.title+t).indexOf('%s')>=0,snippet:t.slice(0,300)};})()"
          % sample)
    infos = {}
    for s in todo:
        url = s["search_url"].replace("{企业名称}", quoted)
        target = None
        try:
            target = http_json("POST", proxy + "/new", url)["targetId"]
            time.sleep(wait)
            info = evaluate(proxy, target, js)
            if (info.get("len") or 0) < 100:
                time.sleep(4)
                info = evaluate(proxy, target, js) or info
        except Exception as exc:
            info = {"title": "", "len": 0, "error": str(exc)[:120]}
        finally:
            if target:
                try:
                    http_json("GET", proxy + "/close?target=" + target, timeout=20)
                except Exception:
                    pass
        infos[s["id"]] = info
    return infos


def update_yaml(results, today):
    """按行回填，保留信源表原有块/行内混排格式。"""
    text = io.open(SOURCE_FILE, "r", encoding="utf-8").read()
    blocks = re.split(r"(?m)^(?=  - id: )", text)
    out = []
    for block in blocks:
        m = re.match(r"  - id: (\S+)\n", block)
        if not m or m.group(1) not in results:
            out.append(block)
            continue
        verdict = results[m.group(1)]
        block = re.sub(r"(?m)^    check_result: .*$", "    check_result: " + verdict, block)
        block = re.sub(r"(?m)^    last_checked: .*$", "    last_checked: '%s'" % today, block)
        if re.search(r"(?m)^    check_method:", block):
            block = re.sub(r"(?m)^    check_method: .*$", "    check_method: browser", block)
        else:
            block = re.sub(r"(?m)^(    check_result: .*)$", r"\1\n    check_method: browser", block)
        out.append(block)
    io.open(SOURCE_FILE, "w", encoding="utf-8").write("".join(out))


def write_report(today, sample, engine):
    """按信源表重写报告的「浏览器复核」分节（不含已删除条目；未复核的列为「未复核」）。"""
    doc = yaml.safe_load(io.open(SOURCE_FILE, encoding="utf-8").read())
    rows = [s for s in doc["sources"] if s.get("check_method") == "browser" and not s.get("deleted")]
    counts = {}
    for s in rows:
        verdict = s.get("check_result") or "未复核"
        counts[verdict] = counts.get(verdict, 0) + 1
    lines = [
        "- 报告生成：%s（每条的复核日期见表内；样本企业 %s，采集实测的条目以实际友商为准）" % (today, sample),
        "- 引擎：%s；采集实测走 `tools/cdp.py`（用户浏览器）" % (
            "Playwright（管道驱动本机 Chrome，无授权弹窗）" if engine == "playwright"
            else "本机 Chrome + web-access CDP"),
        "- 结论分布：%s" % "；".join("%s %d" % (k, v) for k, v in sorted(counts.items(), key=lambda x: -x[1])),
        "- 说明：登录墙条目需先在 `--headed` 窗口登录，再用 `--ids` 复测；"
        "限额、频控、登录态等采集实测结论写在信源表的 `search_note`，本表原样列出。",
        "",
        "| 信源 | 检索入口 | 判定 | 复核日期 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for s in rows:
        lines.append("| %s `%s` | %s | %s | %s | %s |" % (
            s["name"], s["id"],
            ("`%s`" % s["search_url"]) if s.get("search_url") else "—",
            s.get("check_result") or "未复核", s.get("last_checked") or "—",
            s.get("search_note") or "—"))
    update_section("browser", lines)
    return counts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", default="第四范式", help="实测用样本企业名")
    parser.add_argument("--wait", type=float, default=6, help="页面渲染等待秒数")
    parser.add_argument("--engine", choices=["auto", "playwright", "cdp"], default="auto")
    parser.add_argument("--proxy", default=DEFAULT_PROXY, help="仅 --engine cdp 使用")
    parser.add_argument("--ids", default="", help="只测指定 id，逗号分隔")
    parser.add_argument("--write", action="store_true", help="回填信源表并生成报告")
    parser.add_argument("--force", action="store_true", help="连已浏览器复核的条目也重测")
    parser.add_argument("--headed", action="store_true", help="有窗口运行（首次登录用）")
    parser.add_argument("--report-only", action="store_true",
                        help="不打开浏览器，只按信源表现有结论重写报告的「浏览器复核」分节")
    args = parser.parse_args()

    if args.report_only:
        total = write_report(datetime.date.today().isoformat(), args.sample, args.engine)
        print("已按信源表重写报告 %s（%d 条）" % (REPORT_FILE, sum(total.values())))
        return 0

    doc = yaml.safe_load(io.open(SOURCE_FILE, encoding="utf-8").read())
    only = {x.strip() for x in args.ids.split(",") if x.strip()}
    todo = []
    for s in doc["sources"]:
        if s.get("deleted") or not s.get("search_url"):
            continue
        if only and s["id"] not in only:
            continue
        if s.get("check_method") == "api" and not (only and s["id"] in only):
            continue
        if not only and s.get("check_method") == "browser" and not args.force:
            continue
        todo.append(s)
    if not todo:
        print("没有需要复核的条目（--force 可强制重测）")
        return 0

    if args.engine == "auto":
        if proxy_ready(args.proxy):
            args.engine = "cdp"
        else:
            print("[browser_check] web-access CDP Proxy 未就绪，回退 Playwright", file=sys.stderr)
            args.engine = "playwright"
    if args.engine == "cdp" and not proxy_ready(args.proxy):
        print("proxy 未就绪。先执行：\n"
              "  CLAUDE_SKILL_DIR=~/.agents/skills/web-access node ~/.agents/skills/web-access/scripts/check-deps.mjs\n"
              "  curl -s http://127.0.0.1:3456/health", file=sys.stderr)
        return 2
    print("[browser_check] 引擎：%s" % ("web-access CDP" if args.engine == "cdp" else "Playwright"))

    today = datetime.date.today().isoformat()
    if args.engine == "playwright":
        infos = collect_playwright(todo, args.sample, args.wait, args.headed)
    else:
        infos = collect_cdp(todo, args.sample, args.wait, args.proxy)

    results, failures = {}, 0
    for s in todo:
        info = infos.get(s["id"]) or {"len": 0}
        verdict, _ = classify(info)
        results[s["id"]] = verdict
        if verdict == "不可用":
            failures += 1
        print("%-22s %-8s %s" % (s["id"], verdict, (info.get("title") or "")[:42]))

    counts = {}
    for verdict in results.values():
        counts[verdict] = counts.get(verdict, 0) + 1
    print("\n本次 %d 条：%s" % (len(results), "；".join("%s %d" % kv for kv in counts.items())))

    if args.write:
        update_yaml(results, today)
        total = write_report(today, args.sample, args.engine)
        print("已回填信源表；报告 %s（累计 %d 条）" % (REPORT_FILE, sum(total.values())))
    return 1 if failures == len(results) else 0


if __name__ == "__main__":
    sys.exit(main())
