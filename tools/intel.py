#!/usr/bin/env python3
"""友商情报库维护脚本（依赖 PyYAML，其余标准库）。

命令：
  add     写入一条情报（自动生成 id/采集时间/主题/标签，校验并按 URL 去重）
  review  人工复核：改状态/复核意见/复核人
  latest  查某信源（可限企业）已入库的最新发布日期，作增量采集水位线
  list    按条件列出
  check   全库校验（exit 1 = 有错误）
定义见 template/情报库模板.yaml；友商见 config/友商清单.yaml。数据在 config/情报库.yaml。
"""
import argparse, datetime, os, random, re, string, sys
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
CONFIG = os.path.join(ROOT, "config")
DB = os.path.join(CONFIG, "情报库.yaml")
STATUS = ["待复核", "已入库", "已引用", "已驳回"]
DT = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2})?$")


def load(name):
    with open(os.path.join(CONFIG, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


def refs():
    comp = [c["short"] for c in load("友商清单.yaml")["companies"]]
    src = [s["name"] for s in load("采集渠道信源.yaml")["sources"] if not s.get("deleted")]
    fmap = {}  # 字段名 -> (主题, 标签)
    for c in load("竞对信息采集字段.yaml")["categories"]:
        for g in c["groups"]:
            for f in g["fields"]:
                fmap[f["name"]] = (c["name"], g["name"])
    return comp, src, fmap


def read_db():
    if not os.path.exists(DB):
        return []
    with open(DB, encoding="utf-8") as f:
        return (yaml.safe_load(f) or {}).get("entries") or []


def write_db(entries):
    head = "# 友商情报库（由 intel.py 维护，勿手改 entries；字段定义见 template/情报库模板.yaml）\nschema_version: 1\n"
    body = yaml.safe_dump({"entries": entries}, allow_unicode=True, sort_keys=False, width=1000)
    with open(DB, "w", encoding="utf-8") as f:
        f.write(head + body)


def norm_url(u):
    p = urlsplit(u.strip())
    q = [(k, v) for k, v in parse_qsl(p.query) if not k.startswith("utm_")]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), urlencode(q), ""))


def split(s):
    return [x.strip() for x in re.split(r"[,，、]", s or "") if x.strip()]


def validate(e, comp, src, fmap):
    errs = []
    for k in ("id", "title", "summary", "url", "published", "collected", "source", "companies", "fields", "status"):
        if not e.get(k):
            errs.append("缺少 %s" % k)
    if e.get("summary") and len(e["summary"]) > 150:
        errs.append("摘要 %d 字，超过 150" % len(e["summary"]))
    if e.get("url") and not re.match(r"^https?://", e["url"]):
        errs.append("原文链接须以 http(s):// 开头")
    if e.get("published") and not DT.match(str(e["published"])):
        errs.append("发布日期格式应为 YYYY-MM-DD 或 YYYY-MM-DD hh:mm:ss")
    if e.get("collected") and not re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", str(e["collected"])):
        errs.append("采集时间格式应为 YYYY-MM-DD hh:mm:ss")
    if e.get("source") and e["source"] not in src:
        errs.append("来源 %r 不在信源表" % e["source"])
    for c in e.get("companies") or []:
        if c not in comp:
            errs.append("提及企业 %r 不在友商清单" % c)
    for f in e.get("fields") or []:
        if f not in fmap:
            errs.append("提及字段 %r 不在字段表" % f)
    if e.get("status") not in STATUS:
        errs.append("状态须为 " + "/".join(STATUS))
    if e.get("status") in STATUS[1:] and not e.get("reviewer"):
        errs.append("状态为 %s 时复核人必填" % e["status"])
    return errs


def cmd_add(a):
    comp, src, fmap = refs()
    entries = read_db()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fields = split(a.field)
    e = {
        "id": "",
        "title": a.title, "summary": a.summary, "url": a.url,
        "published": a.published, "collected": a.collected or now, "source": a.source,
        "companies": split(a.company), "fields": fields,
        "topics": split(a.topics) or list(dict.fromkeys(fmap[f][0] for f in fields if f in fmap)),
        "tags": split(a.tags) or list(dict.fromkeys(fmap[f][1] for f in fields if f in fmap)),
        "status": "待复核", "review_note": "", "reviewer": "",
    }
    rnd = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(6))
    e["id"] = "%s-%s" % (rnd, re.sub(r"\D", "", e["collected"]))
    errs = validate(e, comp, src, fmap)
    if errs:
        sys.exit("拒绝写入：\n  " + "\n  ".join(errs))
    key = norm_url(e["url"])
    for x in entries:
        if norm_url(x["url"]) == key:
            print("重复，已存在 %s（状态 %s），未写入" % (x["id"], x["status"]))
            sys.exit(2)
    entries.append(e)
    write_db(entries)
    print("已写入", e["id"])


def find(entries, i):
    for x in entries:
        if x["id"] == i:
            return x
    sys.exit("找不到情报 " + i)


def cmd_review(a):
    comp, src, fmap = refs()
    entries = read_db()
    x = find(entries, a.id)
    if a.status:
        x["status"] = a.status
    if a.note is not None:
        x["review_note"] = a.note
    if a.reviewer:
        x["reviewer"] = a.reviewer
    errs = validate(x, comp, src, fmap)
    if errs:
        sys.exit("拒绝：\n  " + "\n  ".join(errs))
    write_db(entries)
    print("已更新", x["id"], x["status"])


def pick(a):
    r = read_db()
    for k, f in (("source", lambda x: x["source"] == a.source), ("company", lambda x: a.company in x["companies"]),
                 ("status", lambda x: x["status"] == a.status)):
        if getattr(a, k, None):
            r = [x for x in r if f(x)]
    return r


def cmd_latest(a):
    r = pick(a)
    print(max((str(x["published"]) for x in r), default="无记录"))


def cmd_list(a):
    for x in sorted(pick(a), key=lambda x: str(x["published"]), reverse=True):
        print("%s | %s | %s | %s | %s" % (x["id"], x["published"], "/".join(x["companies"]), x["status"], x["title"]))


def cmd_check(a):
    comp, src, fmap = refs()
    entries, bad, seen, urls = read_db(), 0, set(), set()
    for x in entries:
        errs = validate(x, comp, src, fmap)
        if x["id"] in seen:
            errs.append("id 重复")
        seen.add(x["id"])
        k = norm_url(x["url"])
        if k in urls:
            errs.append("URL 重复")
        urls.add(k)
        for e in errs:
            bad += 1
            print("[error] %s: %s" % (x["id"], e))
    print("共 %d 条，%d 个错误" % (len(entries), bad))
    sys.exit(1 if bad else 0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("add")
    for k in ("title", "summary", "url", "published", "source", "company", "field"):
        x.add_argument("--" + k, required=True)
    for k in ("collected", "topics", "tags"):
        x.add_argument("--" + k)
    x.set_defaults(fn=cmd_add)
    x = s.add_parser("review")
    x.add_argument("id")
    x.add_argument("--status", choices=STATUS)
    x.add_argument("--note")
    x.add_argument("--reviewer")
    x.set_defaults(fn=cmd_review)
    for n, fn in (("latest", cmd_latest), ("list", cmd_list)):
        x = s.add_parser(n)
        for k in ("source", "company", "status"):
            x.add_argument("--" + k)
        x.set_defaults(fn=fn)
    s.add_parser("check").set_defaults(fn=cmd_check)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
