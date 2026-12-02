#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""经 CDP Proxy（localhost:3456，用户正在用的 Chrome，含登录态）只读取一个页面的正文。

  python3 tools/cdp.py get <url> [--wait 3] [--scroll 2] [--max 8000] [--js '<表达式>'] [--links]

每次调用：开新后台 tab → 等待 → 可选滚动 → 取正文（或执行 --js）→ **关闭自己开的 tab**。
保护用户账号：同一站点（按主域名）全局串行、两次加载间隔 ≥ MIN_GAP 秒（多个 Agent 并发时靠文件锁排队），
并按站点记当日页面数，超过 DAY_CAP 直接拒绝。只读：本脚本不提供点击/输入。
退出码：3=风控/验证页（站点冷却 20 分钟，期间一律拒绝；调用方应停止该站点、不绕过）｜4=正文为空（渲染失败，可加大 --wait 重试一次）
｜5=登录墙（只影响本页，用户浏览器未登录该站点；不冷却）。判定只认强信号（验证页标题/URL、短正文拦截语），不因正文里出现「验证码登录」就误判。
"""
import argparse, fcntl, json, os, sys, time, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATE = os.path.join(ROOT, "process", "cdp")
BASE = os.environ.get("CDP_PROXY", "http://localhost:3456")
MIN_GAP = {"zhipin.com": 8, "maimai.cn": 8, "sogou.com": 6, "liepin.com": 4}
DAY_CAP = {"zhipin.com": 60, "maimai.cn": 80, "sogou.com": 40}   # 脉脉 80：2026-12-02 用户确认放宽（原 40）
# 风控判定只认「强信号」（2026-12-02 修订：原规则只要正文里出现「验证码」「登录/注册」就判拦截，
# 招聘站正常页面也会命中，导致猎聘/职友集被整日误封）：
#   ① 标题或最终 URL 是验证/拦截页；② 正文很短（<400 字）且含拦截提示语。正常长页面不会因为文案里
#   带「验证码登录」就被判拦截。
BLOCK_TITLE = ("安全验证", "人机验证", "访问验证", "验证码", "Access Denied", "Just a moment", "Attention Required",
               "403 Forbidden", "访问被拒绝", "请求过于频繁")
BLOCK_URL = ("captcha", "verify", "antispider", "/punish", "security-check", "/waf", "slider", "nocaptcha")
BLOCK_BODY = ("请完成安全验证", "请完成验证", "滑动验证", "访问过于频繁", "操作过于频繁", "异常访问", "请输入图中", "拖动滑块")
LOGIN_BODY = ("登录后查看", "请先登录", "扫码登录后", "登录后才能查看", "登录查看更多")
QUOTA_BODY = ("免费浏览额度已用完", "今日查看次数已达上限", "浏览次数已用完", "查看次数已用完")
LOGIN_TITLE = ("登录 - ", "用户登录", "登录/注册 - ", "Sign in", "Log in")
LOGIN_URL = ("/login", "/signin", "passport.", "/account/login")
PAY_URL = ("/pay/", "/vip/buy", "/member/buy")
COOLDOWN = 20 * 60          # 命中风控后该站点冷却 20 分钟（不是封一整天）；冷却后放行一次探测


def site_of(url):
    host = urllib.parse.urlsplit(url).netloc.lower().split(":")[0]
    parts = host.split(".")
    return ".".join(parts[-3:]) if host.endswith((".com.cn", ".gov.cn", ".org.cn")) else ".".join(parts[-2:])


def call(path, body=None, timeout=60):
    req = urllib.request.Request(BASE + path, data=body.encode("utf-8") if body is not None else None,
                                 method="POST" if body is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("get")
    x.add_argument("url")
    x.add_argument("--wait", type=float, default=3)
    x.add_argument("--scroll", type=int, default=0, help="向下滚动次数（懒加载列表）")
    x.add_argument("--max", type=int, default=8000, help="正文截断字符数")
    x.add_argument("--js", help="自定义 JS 表达式（返回字符串/JSON），缺省取 document.body.innerText")
    x.add_argument("--links", action="store_true", help="附带页面内链接（文本 + href，去重，前 200 条）")
    a = p.parse_args()

    os.makedirs(STATE, exist_ok=True)
    site = site_of(a.url)
    day = time.strftime("%Y-%m-%d")
    with open(os.path.join(STATE, site + ".lock"), "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        usage_p = os.path.join(STATE, "usage.json")
        with open(os.path.join(STATE, "usage.lock"), "a+") as ul:
            fcntl.flock(ul, fcntl.LOCK_EX)
            usage = json.load(open(usage_p)) if os.path.exists(usage_p) else {}
            rec = usage.setdefault(day, {}).setdefault(site, {"n": 0, "last": 0})
            wait_ = rec.get("blocked_until", 0) - time.time()
            if wait_ > 0:
                print("站点 %s 触发过风控（%s），冷却中，还需 %d 分钟；停止该站点，相关字段按「渠道未执行」处理"
                      % (site, rec.get("block_reason", "?"), wait_ // 60 + 1), file=sys.stderr)
                sys.exit(3)
            if site in DAY_CAP and rec["n"] >= DAY_CAP[site]:
                print("站点 %s 今日已达页面上限 %d" % (site, DAY_CAP[site]), file=sys.stderr)
                sys.exit(3)
            gap = MIN_GAP.get(site, 2) - (time.time() - rec["last"])
        if gap > 0:
            time.sleep(gap)
        tid = None
        try:
            tid = json.loads(call("/new", a.url, timeout=90)).get("targetId")
            time.sleep(a.wait)
            for _ in range(a.scroll):
                call("/scroll?target=%s&direction=down" % tid)
                time.sleep(1.2)
            info = call("/info?target=%s" % tid)
            js = a.js or "document.body ? document.body.innerText : ''"
            out = json.loads(call("/eval?target=%s" % tid, js)).get("value")
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            links = ""
            if a.links:
                lj = ("JSON.stringify(Array.from(new Map(Array.from(document.querySelectorAll('a[href]'))"
                      ".map(e=>[e.href,(e.innerText||'').trim().slice(0,40)]).filter(x=>x[0].startsWith('http')&&x[1])"
                      ").entries()).slice(0,200))")
                links = json.loads(call("/eval?target=%s" % tid, lj)).get("value") or ""
        finally:
            if tid:
                try:
                    call("/close?target=%s" % tid)
                except Exception:
                    pass
            with open(os.path.join(STATE, "usage.lock"), "a+") as ul:
                fcntl.flock(ul, fcntl.LOCK_EX)
                usage = json.load(open(usage_p)) if os.path.exists(usage_p) else {}
                rec = usage.setdefault(day, {}).setdefault(site, {"n": 0, "last": 0})
                rec["n"] += 1
                rec["last"] = time.time()
                json.dump(usage, open(usage_p, "w"), ensure_ascii=False, indent=1)
    text = text or ""
    try:
        meta = json.loads(info)
    except ValueError:
        meta = {}
    title, final_url = str(meta.get("title") or ""), str(meta.get("url") or "").lower()
    reason = ""
    if any(k in title for k in BLOCK_TITLE):
        reason = "标题=%s" % title[:30]
    elif any(k in final_url for k in BLOCK_URL) and not any(k in a.url.lower() for k in BLOCK_URL):
        reason = "跳转到验证页 %s" % final_url[:80]
    elif len(text) < 400 and any(k in text for k in BLOCK_BODY):
        reason = "短正文含拦截提示"
    blocked = bool(reason)
    req = a.url.lower()
    # 站点的免费额度用完 / 被导向付费页：当天不再访问该站点（不是风控，但继续请求没有意义，也不该去碰付费墙）
    quota = (not blocked) and (any(k in text for k in QUOTA_BODY)
                               or (any(k in final_url for k in PAY_URL) and not any(k in req for k in PAY_URL)))
    # 登录墙：被重定向到登录页（看标题/URL，不只看正文）
    login = (not blocked) and (not quota) and (
        (len(text) < 600 and any(k in text for k in LOGIN_BODY))
        or any(title.startswith(k) or k in title[:12] for k in LOGIN_TITLE)
        or (any(k in final_url for k in LOGIN_URL) and not any(k in req for k in LOGIN_URL)))
    print("[cdp] %s" % info.strip()[:300])
    print("[cdp] 正文 %d 字%s" % (len(text), "（已截断到 %d）" % a.max if len(text) > a.max else ""))
    print(text[:a.max])
    if links:
        print("\n[cdp] links\n" + links)
    if blocked:
        with open(os.path.join(STATE, "usage.lock"), "a+") as ul:
            fcntl.flock(ul, fcntl.LOCK_EX)
            usage = json.load(open(usage_p))
            usage[day][site]["blocked_until"] = time.time() + COOLDOWN
            usage[day][site]["block_reason"] = reason
            json.dump(usage, open(usage_p, "w"), ensure_ascii=False, indent=1)
        print("\n[cdp] ⚠ 风控/验证（%s）：该站点冷却 %d 分钟，相关字段按「渠道未执行」处理；不要绕过" % (reason, COOLDOWN // 60),
              file=sys.stderr)
        sys.exit(3)
    if quota:
        tomorrow = time.mktime(time.strptime(day, "%Y-%m-%d")) + 86400
        with open(os.path.join(STATE, "usage.lock"), "a+") as ul:
            fcntl.flock(ul, fcntl.LOCK_EX)
            usage = json.load(open(usage_p))
            usage[day][site]["blocked_until"] = tomorrow
            usage[day][site]["block_reason"] = "站点免费浏览额度已用完"
            json.dump(usage, open(usage_p, "w"), ensure_ascii=False, indent=1)
        print("\n[cdp] ⚠ 该站点今日免费浏览额度已用完（被导向付费页）：今天不再访问，相关字段写「渠道未执行：站点免费额度用完」",
              file=sys.stderr)
        sys.exit(3)
    if login:
        print("\n[cdp] ⚠ 登录墙：该页面需要登录态（用户浏览器未登录此站点？）；只影响本页，不冷却站点", file=sys.stderr)
        sys.exit(5)
    if len(text.strip()) < 80:
        print("\n[cdp] ⚠ 正文几乎为空（渲染失败或被拦），不要当作「没有数据」", file=sys.stderr)
        sys.exit(4)


if __name__ == "__main__":
    main()
