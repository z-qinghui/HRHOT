#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""页面指纹检测：官网/校招站内容变了才入库，没变不入库。

做什么
    1. 从 process/entities.yaml 取每家友商官网（企查查「是否是官网=是」的网址），
       再按 config/页面监测.yaml 里的路径清单（首页、产品、关于我们、新闻、招聘……）逐页抓取；
    2. 只取页面可见正文，去掉脚本/样式/导航噪声，规整空白后算 SHA256 指纹；
    3. 与 process/site_watch/<简称>/state.json 里的上次指纹比较：
         首次 → 记基线（不入库）；没变 → 只更新「最近检查时间」；变了 → 存快照 + 生成差异摘要，
         并**写入情报库（status=待复核）**——与资讯采集同一条人工复核流程，不留在临时文件里；
    4. 失败（超时、4xx/5xx、页面过短像被拦）记为 fail，**不当作「没变」**，也不覆盖旧指纹。

设计取舍
    - 先走 HTTP（标准库，快、无副作用）：官网首页多数服务端渲染。HTTP 失败或正文过短（JS 渲染/被拦）时，
      自动改用 web-access 的 CDP Proxy（localhost:3456，用户 Chrome）渲染取 DOM；Proxy 不可用才如实标
      fail / js_rendered（不静默当成无变化）。用 --no-cdp 可关闭兜底。
    - 指纹按引擎分开：state 记 engine（http/cdp）；同一页引擎切换时重建基线、不当作「内容变化」。
    - 变化直接作为「待复核」情报入库（经 intel_sink.py，复用 intel.py 的校验与去重）；字段归属由 config/页面监测.yaml 声明，不猜。
    - 只对「公开、免登录」页面工作，不碰任何登录态来源。

用法
    python3 tools/site_watch.py                      # 全部友商
    python3 tools/site_watch.py --company 容联        # 单家
    python3 tools/site_watch.py --dry-run            # 只检查不落盘
    python3 tools/site_watch.py --show 容联           # 看某家当前状态
退出码：0 全部检查完成（含有变化）；1 配置/环境错误；2 有页面抓取失败（其余照常处理）
"""
from __future__ import print_function

import argparse
import difflib
import hashlib
import io
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import yaml
except ImportError:
    sys.exit("缺少 PyYAML：pip3 install pyyaml")

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CONFIG = os.path.join(ROOT, "config")
PROCESS = os.path.join(ROOT, "process")
WATCH_DIR = os.path.join(PROCESS, "site_watch")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36"

MIN_TEXT = 200          # 可见正文少于这个字数，视为 JS 渲染或被拦
SNIPPET_LINES = 8       # 差异摘要里最多展示几行


def load_yaml(path):
    with io.open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_targets(only=None):
    """返回 [(简称, 全称, 官网 base, 页面清单)]。官网取自 entities.yaml，缺失则跳过并提示。"""
    ents = load_yaml(os.path.join(PROCESS, "entities.yaml")).get("entities") or []
    cfg = load_yaml(os.path.join(CONFIG, "页面监测.yaml"))
    default_pages = cfg.get("default_pages") or [{"name": "首页", "path": "/"}]
    overrides = cfg.get("companies") or {}
    out = []
    for e in ents:
        if only and only not in (e.get("short"), e.get("resolved_full")):
            continue
        site = e.get("official_site")
        ov = overrides.get(e["short"]) or {}
        site = ov.get("site") or site
        if not site:
            out.append((e["short"], e.get("resolved_full"), None, []))
            continue
        if not re.match(r"^https?://", site):
            site = "https://" + site
        pages = ov.get("pages") or default_pages
        out.append((e["short"], e.get("resolved_full"), site.rstrip("/"), pages))
    return out


def fetch(url):
    """返回 (状态, html 文本, 说明)。状态：ok / fail。"""
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=ctx) as resp:
            raw = resp.read(3 * 1024 * 1024)
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                return "ok", raw.decode(charset, "replace"), "HTTP %s" % resp.status
            except LookupError:
                return "ok", raw.decode("utf-8", "replace"), "HTTP %s" % resp.status
    except urllib.error.HTTPError as exc:
        return "fail", "", "HTTP %s" % exc.code
    except Exception as exc:
        return "fail", "", "%s" % str(exc)[:80]


CDP_PROXY = os.environ.get("CDP_PROXY", "http://127.0.0.1:3456")


def fetch_cdp(url):
    """经 web-access CDP Proxy 渲染后取 DOM（POST /new 传 URL，只开自己的后台 tab，取完即关）。
    返回 (状态, html, 说明)；Proxy 不可用返回 fail。"""
    def call(path, body=None, timeout=60):
        req = urllib.request.Request(CDP_PROXY + path, data=body.encode("utf-8") if body is not None else None,
                                     method="POST" if body is not None else "GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    tid = None
    try:
        if not json.loads(call("/health", timeout=5)).get("connected"):
            return "fail", "", "CDP Proxy 未连接"
        tid = json.loads(call("/new", url, timeout=90))["targetId"]
        time.sleep(5)
        call("/eval?target=%s" % tid, "window.scrollBy(0,1600);0", timeout=30)
        time.sleep(1)
        val = json.loads(call("/eval?target=%s" % tid, "document.documentElement.outerHTML", timeout=30)).get("value") or ""
        return "ok", val, "CDP"
    except Exception as exc:
        return "fail", "", "CDP：%s" % str(exc)[:70]
    finally:
        if tid:
            try:
                call("/close?target=%s" % tid, timeout=15)
            except Exception:
                pass


_DROP_BLOCKS = re.compile(r"<(script|style|noscript|svg|iframe|head)\b.*?</\1>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")
_NOISE = re.compile(r"(\d{4}[-/年]\d{1,2}[-/月]\d{1,2}[日]?\s*\d{0,2}:?\d{0,2}:?\d{0,2}|\bv?\d+\.\d+\.\d+\b|\b[0-9a-f]{16,}\b)")


def visible_lines(html):
    """抽取可见正文并按块拆行（用块级标签作换行）。"""
    html = _DROP_BLOCKS.sub(" ", html)
    html = re.sub(r"</?(p|div|li|ul|ol|h[1-6]|tr|td|section|article|br|a)\b[^>]*>", "\n", html, flags=re.I)
    text = _TAG.sub(" ", html)
    text = (text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
            .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))
    lines = []
    for ln in text.split("\n"):
        ln = re.sub(r"\s+", " ", ln).strip()
        if len(ln) >= 2:
            lines.append(ln)
    return lines


# 站点通用噪声：cookie 同意条、备案/版权/访问统计、返回顶部、分享按钮等。
# 它们的出现/消失不代表业务内容变化，混进指纹会造成假阳性（实测：容联首页的 cookie 弹窗）。
_NOISE_LINES = re.compile(
    r"(cookie|Cookie|COOKIE|隐私政策|隐私协议|知道啦|我知道了|同意并继续|接受全部|"
    r"京ICP备|ICP备|公网安备|版权所有|Copyright|©|All Rights Reserved|"
    r"返回顶部|回到顶部|在线咨询|立即咨询|扫码关注|扫一扫|微信公众号|分享到|"
    r"访问量|浏览量|当前位置|^首页$|^登录$|^注册$|^搜索$|^更多$|^了解更多$)"
)


def drop_noise(lines):
    return [ln for ln in lines if not _NOISE_LINES.search(ln) and len(ln) <= 400]


def fingerprint(lines):
    """指纹前先抹掉时间戳、版本号、长哈希：这些每次加载都变，会造成假阳性。"""
    norm = [_NOISE.sub("#", ln) for ln in lines]
    # 去重保序：滚动展示/重复导航不影响指纹
    seen, uniq = set(), []
    for ln in norm:
        if ln not in seen:
            seen.add(ln)
            uniq.append(ln)
    return hashlib.sha256("\n".join(uniq).encode("utf-8")).hexdigest(), uniq


def short_diff(old_lines, new_lines):
    sm = difflib.unified_diff(old_lines, new_lines, lineterm="", n=0)
    added, removed = [], []
    for ln in sm:
        if ln.startswith("+++") or ln.startswith("---") or ln.startswith("@@"):
            continue
        (added if ln.startswith("+") else removed).append(ln[1:].strip())
    return added, removed


def check_page(state, key, url, now, dry, use_cdp=True):
    """检查一页，返回 (结果, 说明, 差异)。结果：baseline / unchanged / changed / fail / js_rendered。
    先 HTTP；失败或正文过短时用 CDP 渲染兜底（use_cdp）。"""
    engine = "http"
    status, html, note = fetch(url)
    lines = drop_noise(visible_lines(html)) if status == "ok" else []
    if (status != "ok" or sum(len(x) for x in lines) < MIN_TEXT) and use_cdp:
        c_status, c_html, c_note = fetch_cdp(url)
        if c_status == "ok":
            c_lines = drop_noise(visible_lines(c_html))
            if sum(len(x) for x in c_lines) >= MIN_TEXT:
                status, lines, note, engine = "ok", c_lines, "CDP 渲染", "cdp"
    if status != "ok":
        return "fail", note, None
    if sum(len(x) for x in lines) < MIN_TEXT:
        return "js_rendered", "可见正文仅 %d 字，疑似被拦（HTTP 与 CDP 均未取到足量正文）" % sum(len(x) for x in lines), None
    fp, uniq = fingerprint(lines)
    prev = state.get(key)
    snap_dir = os.path.join(WATCH_DIR, "_snap")
    detail = None
    if prev is None:
        result = "baseline"
    elif prev.get("engine", "http") != engine:
        result = "baseline"            # 引擎切换：DOM 与源码指纹不可比，重建基线
        note = "引擎 %s→%s，重建基线" % (prev.get("engine", "http"), engine)
    elif prev.get("fp") == fp:
        result = "unchanged"
    else:
        old = prev.get("lines") or []
        added, removed = short_diff(old, uniq)
        detail = {"added": added, "removed": removed}
        result = "changed"
    if not dry:
        entry = prev or {}
        entry.update({"url": url, "fp": fp, "engine": engine, "last_checked": now, "lines": uniq[:400]})
        if result in ("baseline", "changed"):
            entry["last_changed"] = now
        state[key] = entry
    return result, note, detail


def main():
    ap = argparse.ArgumentParser(description="页面指纹检测")
    ap.add_argument("--company", help="只检查某家（简称或全称）")
    ap.add_argument("--dry-run", action="store_true", help="只检查，不落盘")
    ap.add_argument("--no-cdp", action="store_true", help="不用 web-access CDP 兜底（只走 HTTP）")
    ap.add_argument("--show", metavar="简称", help="查看某家当前监测状态")
    args = ap.parse_args()

    if not os.path.exists(os.path.join(PROCESS, "entities.yaml")):
        print("缺 process/entities.yaml：先运行 python3 tools/resolve_entities.py")
        return 1
    if not os.path.exists(os.path.join(CONFIG, "页面监测.yaml")):
        print("缺 config/页面监测.yaml")
        return 1

    if args.show:
        path = os.path.join(WATCH_DIR, args.show, "state.json")
        if not os.path.exists(path):
            print("还没有 %s 的监测记录" % args.show)
            return 0
        with io.open(path, encoding="utf-8") as fh:
            st = json.load(fh)
        for k, v in st.items():
            print("%-10s %s  指纹 %s…  最近检查 %s  最近变化 %s" % (
                k, v.get("url"), v.get("fp", "")[:10], v.get("last_checked"), v.get("last_changed")))
        return 0

    targets = load_targets(args.company)
    if not targets:
        print("没有匹配的友商")
        return 1
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    any_fail = False
    pending = []
    summary = []
    for short, full, site, pages in targets:
        print("== %s（%s）" % (short, full))
        if not site:
            print("   ! entities.yaml 里没有官网地址，跳过（可在 config/页面监测.yaml 的 companies 下手工补 site）")
            summary.append((short, "无官网", ""))
            continue
        state_path = os.path.join(WATCH_DIR, short, "state.json")
        state = {}
        if os.path.exists(state_path):
            with io.open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
        counts = {}
        for pg in pages:
            url = site + pg["path"] if pg["path"].startswith("/") else pg["path"]
            result, note, detail = check_page(state, pg["name"], url, now, args.dry_run, not args.no_cdp)
            counts[result] = counts.get(result, 0) + 1
            mark = {"unchanged": "·", "baseline": "◎", "changed": "★", "fail": "✗", "js_rendered": "!"}[result]
            print("   %s %-8s %-10s %s" % (mark, pg["name"], result, note if result in ("fail", "js_rendered") or "引擎" in (note or "") else url))
            if result in ("fail", "js_rendered"):
                any_fail = True
            if result == "changed":
                pending.append((short, full, pg["name"], url, detail, pg.get("fields") or []))
            time.sleep(1.0)
        if not args.dry_run:
            os.makedirs(os.path.dirname(state_path), exist_ok=True)
            with io.open(state_path, "w", encoding="utf-8") as fh:
                fh.write(json.dumps(state, ensure_ascii=False, indent=1))
        summary.append((short, counts, ""))

    if pending and not args.dry_run:
        sys.path.insert(0, HERE)
        from intel_sink import submit
        added = dup = rej = 0
        for short, full, name, url, detail, fields in pending:
            added_rows = [r for r in detail["added"] if len(r) >= 4][:6]
            removed_rows = [r for r in detail["removed"] if len(r) >= 4][:3]
            bits = []
            if added_rows:
                bits.append("新增：" + "；".join(r[:40] for r in added_rows[:3]))
            if removed_rows:
                bits.append("移除：" + "；".join(r[:30] for r in removed_rows[:2]))
            summary = "官网「%s」页内容发生变化。%s" % (name, " ".join(bits) or "文字有改动")
            # 同一页面同一天的变化用「页面URL#日期」区分，避免第二次变化被 URL 去重吞掉
            uniq_url = "%s#changed-%s" % (url, time.strftime("%Y%m%d-%H%M"))
            res, msg = submit(
                title="%s官网「%s」页内容有更新" % (short, name),
                summary=summary, url=uniq_url,
                published=time.strftime("%Y-%m-%d"), source="企业官网",
                company=short, fields=fields)
            print("   %s %s · %s → %s" % ({"added": "★", "duplicate": "=", "rejected": "✗"}[res], short, name, msg.splitlines()[-1] if msg else res))
            added += res == "added"
            dup += res == "duplicate"
            rej += res == "rejected"
            if res == "rejected":
                any_fail = True
        print("\n★ %d 页变化 → 情报库（待复核）：新增 %d，重复 %d，被拒 %d" % (len(pending), added, dup, rej))
    print("\n汇总：" + "；".join("%s %s" % (x[0], x[1]) for x in summary))
    return 2 if any_fail else 0


if __name__ == "__main__":
    sys.exit(main())
