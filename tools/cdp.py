#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""经 CDP Proxy（localhost:3456，用户正在用的 Chrome，含登录态）只读取一个页面的正文。

  python3 tools/cdp.py get <url> [--wait 3] [--scroll 2] [--max 8000] [--js '<表达式>'] [--links]

每次调用：开新后台 tab → 等待 → 可选滚动 → 取正文（或执行 --js）→ **关闭自己开的 tab**。
保护用户账号：同一站点（按主域名）全局串行、两次加载间隔 ≥ MIN_GAP 秒（多个 Agent 并发时靠文件锁排队），
并按站点记当日页面数，超过 DAY_CAP 直接拒绝。只读：本脚本不提供点击/输入。
正文出现验证码/登录墙/频控特征时退出码 3，调用方应**停止该站点**而不是重试。
"""
import argparse, fcntl, json, os, sys, time, urllib.request, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
STATE = os.path.join(ROOT, "process", "cdp")
BASE = os.environ.get("CDP_PROXY", "http://localhost:3456")
MIN_GAP = {"zhipin.com": 8, "maimai.cn": 8, "kanzhun.com": 6, "sogou.com": 6, "liepin.com": 4}
DAY_CAP = {"zhipin.com": 60, "maimai.cn": 40, "kanzhun.com": 60, "sogou.com": 40}
BLOCK = ("安全验证", "请完成验证", "滑动验证", "验证码", "访问过于频繁", "操作过于频繁", "异常访问", "人机验证",
         "请输入图中", "Access Denied", "403 Forbidden")
LOGIN = ("登录后查看", "请先登录", "扫码登录", "登录/注册后", "登录查看更多")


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
            rec = usage.setdefault(day, {}).setdefault(site, {"n": 0, "last": 0, "blocked": False})
            if rec.get("blocked"):
                sys.exit("站点 %s 今日已触发风控/验证，停止访问（process/cdp/usage.json）" % site) if False else (
                    print("站点 %s 今日已触发风控/验证，已停止访问" % site, file=sys.stderr), sys.exit(3))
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
                rec = usage.setdefault(day, {}).setdefault(site, {"n": 0, "last": 0, "blocked": False})
                rec["n"] += 1
                rec["last"] = time.time()
                json.dump(usage, open(usage_p, "w"), ensure_ascii=False, indent=1)
    text = text or ""
    head = text[:1500]
    blocked = len(text) < 1200 and any(k in head for k in BLOCK)
    login = len(text) < 800 and any(k in head for k in LOGIN)
    print("[cdp] %s" % info.strip()[:300])
    print("[cdp] 正文 %d 字%s" % (len(text), "（已截断到 %d）" % a.max if len(text) > a.max else ""))
    print(text[:a.max])
    if links:
        print("\n[cdp] links\n" + links)
    if blocked or login:
        with open(os.path.join(STATE, "usage.lock"), "a+") as ul:
            fcntl.flock(ul, fcntl.LOCK_EX)
            usage = json.load(open(usage_p))
            usage[day][site]["blocked"] = blocked
            json.dump(usage, open(usage_p, "w"), ensure_ascii=False, indent=1)
        print("\n[cdp] ⚠ 疑似%s：停止该站点，相关字段按「渠道未执行」处理" % ("风控/验证码" if blocked else "登录墙"),
              file=sys.stderr)
        sys.exit(3)
    if len(text.strip()) < 80:
        print("\n[cdp] ⚠ 正文几乎为空（渲染失败或被拦），不要当作「没有数据」", file=sys.stderr)
        sys.exit(4)


if __name__ == "__main__":
    main()
