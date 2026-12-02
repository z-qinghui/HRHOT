#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SEC EDGAR 取数（只读）。身份取自 config/.env 的 SEC_USER_AGENT（「姓名 邮箱」，用户本人授权）。

  python3 tools/sec.py filings <CIK> [--form 20-F,6-K] [--limit 20]   列最近申报（data.sec.gov submissions）
  python3 tools/sec.py get <url> [--out process/sec/<名>]              下载一个文档（落 process/sec/）

SEC 公平访问规则：声明真实身份、请求 ≤10 次/秒——本脚本固定间隔 ≥1 秒，且只做 GET。
没有配置 SEC_USER_AGENT 时直接拒绝，不使用任何默认/编造身份。
"""
import argparse, json, os, re, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "process", "sec")


def ua():
    path = os.path.join(ROOT, "config", ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if line.startswith("SEC_USER_AGENT="):
                v = line.split("=", 1)[1].strip()
                if v:
                    return v
    sys.exit("缺少 SEC_USER_AGENT（config/.env）：SEC 要求声明真实身份，由使用者本人配置，脚本不提供默认值")


def fetch(url):
    time.sleep(1.0)
    req = urllib.request.Request(url, headers={"User-Agent": ua(), "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    f = s.add_parser("filings"); f.add_argument("cik"); f.add_argument("--form", default=""); f.add_argument("--limit", type=int, default=20)
    g = s.add_parser("get"); g.add_argument("url"); g.add_argument("--out")
    a = p.parse_args()
    if a.cmd == "filings":
        cik = a.cik.zfill(10)
        d = json.loads(fetch("https://data.sec.gov/submissions/CIK%s.json" % cik))
        print("%s（CIK %s）" % (d.get("name"), cik))
        want = {x.strip() for x in a.form.split(",") if x.strip()}
        r = d["filings"]["recent"]
        n = 0
        for i, form in enumerate(r["form"]):
            if want and form not in want:
                continue
            acc = r["accessionNumber"][i]
            print("%s | %-6s | %s | https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (
                r["filingDate"][i], form, acc, int(d["cik"]), acc.replace("-", ""), r["primaryDocument"][i]))
            n += 1
            if n >= a.limit:
                break
    else:
        os.makedirs(OUT, exist_ok=True)
        out = a.out or os.path.join(OUT, re.sub(r"[^\w.-]", "_", a.url.split("/")[-1]))
        data = fetch(a.url)
        open(out, "wb").write(data)
        print("已下载 %d 字节 → %s" % (len(data), os.path.relpath(out, ROOT)))


if __name__ == "__main__":
    main()
