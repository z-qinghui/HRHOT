#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浏览器版资讯采集器：渲染各媒体搜索结果页 → 过滤 → 归字段 → 写入情报库（待复核）。

分工
    news_watch_cdp.mjs 优先：经 web-access 的 CDP Proxy（用户 Chrome）渲染页面，只抽「标题/链接/上下文」；
    news_watch_pw.mjs  回退：CDP Proxy 不可用时用 Playwright（NEWS_ENGINE=pw 可强制）；两者输出契约一致；
    news_watch.py      读 config/资讯监测.yaml，过滤、抽日期、归字段、增量判断，经 intel_sink 入库。

入库前的四道关（宁可漏报，不把无关文章塞进待复核队列）
    1. 标题必须含 must_contain 里的某个词；
    2. 必须能抽到发布日期，且在本轮时间窗口内——抽不到日期的**不入库**（无法判断新旧）；
    3. 同一 URL 只入一次（intel.py 自带去重）；
    4. 每家每次最多 max_per_company_per_run 条。

时间窗口（--window，定义在 config/采集节奏.yaml 的 windows；只由人工发起，不接定时任务）
    full  全量：资讯近 6 个月；标题命中里程碑关键词（融资/上市/并购/更名…）的放宽到近 24 个月
    1m    增量 · 近一月
    6m    增量 · 近半年
    不用「已入库最新日期」作水位线：窗口内没入过库的都收，已入库的靠 URL 去重，窗口重叠无害。

用法
    python3 tools/news_watch.py --window full      # 全部友商、全部启用信源（缺省窗口 = full）
    python3 tools/news_watch.py --window 1m --company 容联
    python3 tools/news_watch.py --company 容联
    python3 tools/news_watch.py --source 36kr
    python3 tools/news_watch.py --dry-run          # 只看会入库什么，不写库

退出码：0 完成；1 配置/环境错误；2 有信源渲染失败（其余照常处理，且明确列出，不当作「没新增」）
"""
from __future__ import print_function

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

try:
    import yaml
except ImportError:
    sys.exit("缺少 PyYAML：pip3 install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, "config")
PROCESS = os.path.join(ROOT, "process")
PW = os.path.join(HERE, "news_watch_pw.mjs")
CDP_JS = os.path.join(HERE, "news_watch_cdp.mjs")
LOG_DIR = os.path.join(PROCESS, "news_watch")


def load_cfg():
    with io.open(os.path.join(CONFIG, "资讯监测.yaml"), encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


# ---------------------------------------------------------------- 日期抽取
_YMD = re.compile(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})")
_MD = re.compile(r"(?<!\d)(\d{1,2})[-/月](\d{1,2})(?:日)?(?!\d)")
_REL = re.compile(r"(\d+)\s*(分钟|小时|天)前")


def parse_date(ctx, today):
    """从上下文抽发布日期，返回 datetime.date 或 None。
    优先完整日期；其次「MM-DD」（媒体常省略年，取最近且不晚于今天的那一年）；再次「N 小时/天前」。"""
    m = _YMD.search(ctx)
    if m:
        try:
            return datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = _REL.search(ctx)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return today - datetime.timedelta(days=n if unit == "天" else 0)
    m = _MD.search(ctx)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        for year in (today.year, today.year - 1):
            try:
                cand = datetime.date(year, mo, d)
            except ValueError:
                continue
            if cand <= today:
                return cand
    return None


_URL_DATE = re.compile(r"(20\d{2})[-/]?(\d{2})[-/]?(\d{2})")


def parse_date_from_url(url, today):
    """部分媒体的列表项不带日期，但链接里有（如新浪 /roll/2026-11-18/、东方财富 /a/202610293914…）。
    只接受合法且不晚于今天的日期，避免把文章 ID 里的数字串误当日期。"""
    for m in _URL_DATE.finditer(url or ""):
        try:
            d = datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            continue
        if datetime.date(2015, 1, 1) <= d <= today:
            return d
    return None


_META_DATE = re.compile(
    r'(?:article:published_time|datePublished|pubdate|publishdate|og:release_date)["\']?\s*'
    r'(?:content=|[:=])\s*["\']?(20\d{2}-\d{2}-\d{2})', re.I)


def fetch_meta_date(url, today):
    """进文章页，只认「标准发布时间元数据」（article:published_time / JSON-LD datePublished 等）。
    不从正文里猜日期：正文常有「2023年5月17日」之类的引用日期，会把旧文当新文。
    取不到就返回 None，调用方应丢弃该条（宁漏勿错）。"""
    import ssl
    import urllib.request
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/120"})
        html = urllib.request.urlopen(req, timeout=12, context=ctx).read(600000).decode("utf-8", "replace")
    except Exception:
        return None
    m = _META_DATE.search(html)
    if not m:
        return None
    try:
        y, mo, d = (int(x) for x in m.group(1).split("-"))
        dt = datetime.date(y, mo, d)
    except ValueError:
        return None
    return dt if dt <= today else None


# 站点通用介绍语（出现在 meta description 里，不是文章摘要）。命中即视为无摘要。
_GENERIC_META = re.compile(
    r"旗下|平台提供|为广大投资者|致力于|提供.{0,12}(公告|资讯|行情|数据)|最全面|第一时间提供|汇聚|一站式|中心提供")


_SKIP_PARA = re.compile(r"免责|版权|声明|责任编辑|Copyright|下载|扫码|关注|点击|登录|注册|广告|作者创作过程")


def fetch_lead_summary(url, limit=140):
    """抓文章页，取正文首段作摘要（模板要求「150 字内精读摘要」）。
    取不到就返回 None——调用方必须如实标注，不能拿标题复述冒充摘要。
    优先级：正文首个像样的段落 → 页面 meta description（但剔除站点通用介绍语）。"""
    import html as _html
    import ssl
    import urllib.request
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Chrome/124"})
        raw = urllib.request.urlopen(req, timeout=12, context=ctx).read(900000)
    except Exception:
        return None
    t = raw.decode("utf-8", "replace")
    if "\ufffd" in t[:3000] or "charset=gb" in t[:2000].lower():
        t = raw.decode("gb18030", "replace")
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S | re.I)
    paras = []
    for ptxt in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S | re.I):
        ptxt = re.sub(r"\s+", " ", _html.unescape(re.sub(r"<[^>]+>", "", ptxt))).strip()
        if len(ptxt) >= 30 and not _SKIP_PARA.search(ptxt):
            paras.append(ptxt)
    cand = paras[0] if paras else None
    if not cand:
        m = re.search(r'<meta[^>]+(?:og:description|name=["\']description)["\'][^>]*content=["\']([^"\']+)', t, re.I)
        meta = _html.unescape(m.group(1)).strip() if m else ""
        # 站点通用介绍（如「东方财富网旗下……财富号」）不是文章摘要
        if meta and not _GENERIC_META.search(meta):
            cand = meta
    if not cand:
        return None
    return cand if len(cand) <= limit else cand[:limit - 1].rstrip("，、；： ") + "…"


def pick_fields(title, rules, default):
    for r in rules:
        if any(k in title for k in r["if"]):
            return r["fields"]
    return default


def _run_sidecar(script, targets):
    with tempfile.TemporaryDirectory() as tmp:
        tpath, opath = os.path.join(tmp, "t.json"), os.path.join(tmp, "o.json")
        with io.open(tpath, "w", encoding="utf-8") as fh:
            json.dump(targets, fh, ensure_ascii=False)
        proc = subprocess.run(["node", script, tpath, opath], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, universal_newlines=True, timeout=60 * 25)
        if proc.returncode != 0 or not os.path.exists(opath):
            raise RuntimeError("浏览器侧车 %s 失败（exit %s）：%s" % (
                os.path.basename(script), proc.returncode, (proc.stderr or proc.stdout)[-300:]))
        with io.open(opath, encoding="utf-8") as fh:
            return json.load(fh)


def run_browser(targets):
    """优先走 web-access 的 CDP Proxy（用户 Chrome，含登录态与 SNUID 等 cookie）；
    Proxy 不可用（侧车启动即失败）时回退 Playwright。NEWS_ENGINE=pw 可强制回退。"""
    if os.environ.get("NEWS_ENGINE", "cdp") != "pw":
        try:
            res = _run_sidecar(CDP_JS, targets)
            print("[news_watch] 渲染引擎：web-access CDP")
            return res
        except RuntimeError as exc:
            print("[news_watch] CDP 侧车不可用，回退 Playwright：%s" % str(exc)[:160])
    print("[news_watch] 渲染引擎：Playwright")
    return _run_sidecar(PW, targets)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--company", help="只采某家（简称）")
    ap.add_argument("--source", help="只采某信源（id）")
    ap.add_argument("--window", help="采集时间窗口 full / 1m / 6m（缺省 full）")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    sys.path.insert(0, HERE)
    import window as W
    cad = W.load()
    wkey, win = W.get(args.window, cad)

    cfg = load_cfg()
    inc = cfg.get("incremental") or {}
    cap = int(inc.get("max_per_company_per_run", 12))
    os.environ["NEWS_RATE_MS"] = str(int(float(inc.get("rate_limit_sec", 3.0)) * 1000))
    today = datetime.date.today()
    floor = W.floor(win, "news", today)
    floor_ms = W.floor(win, "milestone", today) or floor
    ms_words = cad.get("milestone_keywords") or []
    print("窗口 %s（%s）：资讯 %s；里程碑事件 %s" % (
        wkey, win.get("name"), W.span(win, "news", today), W.span(win, "milestone", today)))

    sources = [s for s in cfg.get("sources", []) if not args.source or s["id"] == args.source]
    companies = {k: v for k, v in (cfg.get("companies") or {}).items() if not args.company or k == args.company}
    if not sources or not companies:
        print("没有匹配的信源或友商")
        return 1

    targets = []
    for short, c in companies.items():
        for s in sources:
            for kw in c["keywords"]:
                targets.append({"source": s["id"], "source_name": s["name"], "company": short,
                                "keyword": kw, "url": s["url"].replace("{kw}", __import__("urllib.parse").parse.quote(kw))})
    print("计划渲染 %d 个页面（%d 家 × %d 信源 × 关键词）…" % (len(targets), len(companies), len(sources)))
    try:
        results = run_browser(targets)
    except RuntimeError as exc:
        print("✗ %s" % exc)
        return 1

    sys.path.insert(0, HERE)
    from intel_sink import submit

    # 只对「已验证文章页带标准发布时间元数据」的来源做补抓；其余来源无日期即丢弃
    meta_ok = set(cfg.get("meta_date_sources") or [])
    ex = cfg.get("exclude") or {}
    ex_words = ex.get("title_contains") or []
    ex_rx = [re.compile(x) for x in (ex.get("title_regex") or [])]
    failed = [r for r in results if r["status"] != "ok"]
    stats = {}
    seen_urls = set()
    for short, c in companies.items():
        must = c["must_contain"]
        default_fields = c.get("fields_default") or ["近期战略规划"]
        picked = []
        for r in results:
            if r["company"] != short or r["status"] != "ok":
                continue
            # 共享上下文检测：多个条目的 ctx 完全相同，说明容器是整个列表，ctx 里的日期不属于任何单条
            from collections import Counter
            ctx_count = Counter((it.get("ctx") or "") for it in r["items"])
            for it in r["items"]:
                title = it["title"]
                it["_ctx_shared"] = ctx_count[it.get("ctx") or ""] > 1
                if not any(k in title for k in must):
                    continue
                if any(w in title for w in ex_words) or any(rx.search(title) for rx in ex_rx):
                    stats[(short, "排除")] = stats.get((short, "排除"), 0) + 1
                    continue
                pub = (None if it.get("_ctx_shared") else parse_date(it.get("ctx", "") or "", today)) or parse_date_from_url(it.get("href", ""), today)
                if pub is None and r["source"] in meta_ok:
                    pub = fetch_meta_date(it["href"], today)
                    time.sleep(0.8)
                if pub is None:
                    stats[("无日期", short)] = stats.get(("无日期", short), 0) + 1
                    continue            # 抽不到日期 → 无法判断是否新增 → 不入库
                lo = floor_ms if any(w in title for w in ms_words) else floor
                if lo and pub < lo:
                    stats[("窗口外", short)] = stats.get(("窗口外", short), 0) + 1
                    continue
                if it["href"] in seen_urls:
                    continue
                seen_urls.add(it["href"])
                picked.append((pub, r["source_name"], title, it["href"], r["keyword"]))
        picked.sort(reverse=True)
        cut = max(0, len(picked) - cap)
        picked = picked[:cap]
        print("\n== %s：候选 %d 条（上限 %d%s）" % (
            short, len(picked), cap, "；另有 %d 条较早的超出上限未取，可再跑一次或调 max_per_company_per_run" % cut if cut else ""))
        for pub, sname, title, href, kw in picked:
            fields = pick_fields(title, cfg.get("field_rules") or [], default_fields)
            if args.dry_run:
                print("   · [%s] %s %s → %s" % (pub, sname, title[:34], "/".join(fields)))
                continue
            lead = fetch_lead_summary(href)
            time.sleep(0.8)
            if lead:
                summary, by = lead, "采集脚本(正文首段)"
            else:
                # 取不到正文就如实说明，由复核者去读原文；不用标题复述冒充摘要
                summary, by = "【待补摘要】未能自动抽取正文（页面为附件/视频/动态渲染），请据原文复核后用 intel.py review --summary 补写。", ""
            res, msg = submit(title=title, summary=summary,
                              url=href, published=str(pub), source=sname, company=short, fields=fields,
                              summary_by=by)
            stats[(res, short)] = stats.get((res, short), 0) + 1
            print("   %s [%s] %s %s" % ({"added": "★", "duplicate": "=", "rejected": "✗"}[res], pub, sname, title[:30]))
            if res == "rejected":
                print("       ", msg.replace("\n", " ")[:140])

    print("\n── 汇总 ──")
    for (k, comp), n in sorted(stats.items()):
        print("  %-8s %-6s %d" % (comp, k, n))
    if failed:
        print("\n⚠ %d 个页面渲染失败（不是「没新增」，需处理）：" % len(failed))
        for r in failed[:10]:
            print("   - %s / %s / %s：%s %s" % (r["source"], r["company"], r["keyword"], r["status"], r["note"]))
    os.makedirs(LOG_DIR, exist_ok=True)
    with io.open(os.path.join(LOG_DIR, time.strftime("%Y%m%d-%H%M%S") + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"stats": {"%s|%s" % k: v for k, v in stats.items()}, "failed": failed}, fh, ensure_ascii=False, indent=1)
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
