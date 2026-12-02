#!/usr/bin/env python3
"""友商情报库维护脚本（依赖 PyYAML，其余标准库）。

命令：
  add     写入一条情报（自动生成 id/采集时间/主题/标签，校验并按 URL 去重）
  review  人工复核：改状态/复核意见/复核人
  latest  查某信源（可限企业）已入库的最新发布日期（查看用；采集范围由 --window 时间窗口决定）
  list    按条件列出（可按 --field 查某卡片字段的候选情报；--json 供 card.py 消费）
  show    看一条情报全文（--json 供 card.py 的 --intel 引用）
  check   全库校验（exit 1 = 有错误），并按采集日期统计条数
  repair  按 collected 归位日期目录 + 按 title 重算文件名（幂等）
  migrate 把旧的单文件库拆成一条一个文件
定义见 template/情报库模板.yaml；友商见 config/友商清单.yaml。

数据落盘：**一条情报一个文件**，按 **采集日期 → 状态** 两级分目录：
  output/情报库/<YYYY-MM-DD>/<status>/<标题>.yaml
（日期取 collected；status 子目录取**落盘时**的状态，新条目一律进 待复核/。非法字符替换与超长截断见 sanitize()，
重名追加 [id前6位]）。
**状态变化不移动文件**：review / card.py src --intel 只改文件内的 status，文件留在原状态目录；
要按当前状态重新分组时显式运行 `repair`（幂等）。check 对「目录状态 ≠ 当前状态」只做统计，不报错。
已驳回条目保留在库里（URL 去重要用），但 list 默认不返回，需 --status 已驳回 或 --all 才列出。
列表/最新日期/校验都扫目录，不依赖索引文件；也认旧版平铺/仅日期目录的文件，repair 可归位。
"""
import argparse, datetime, json, os, random, re, string, sys
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
CONFIG = os.path.join(ROOT, "config")
OUTPUT = os.path.join(ROOT, "output")
IDIR = os.path.join(OUTPUT, "情报库")          # 一条情报一个 yaml，按采集日期分目录
STATUS = ["待复核", "已入库", "已引用", "已驳回"]
# 驳回原因：噪音/同名误报 → 应回补 资讯监测.yaml 的 exclude，从源头减少待复核量
REJECT = ["噪音", "同名误报", "字段误判", "日期不可信", "重复", "测试"]
DT = re.compile(r"^\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2})?$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def load(name):
    with open(os.path.join(CONFIG, name), encoding="utf-8") as f:
        return yaml.safe_load(f)


def refs():
    comp = [c["short"] for c in load("友商清单.yaml")["companies"]]
    src = [s["name"] for s in load("采集渠道信源.yaml")["sources"] if not s.get("deleted")]
    fmap = {}  # 字段名 -> (主题, 标签)
    doc = load("竞对信息采集字段.yaml")
    for c in doc["categories"]:
        for g in c["groups"]:
            for f in g["fields"]:
                fmap[f["name"]] = (c["name"], g["name"])
    ALIAS.clear()
    ALIAS.update(doc.get("aliases") or {})         # 被合并的原字段名 → 现字段名
    return comp, src, fmap


ALIAS = {}


def canon(names):
    """字段名规范化：合并前的旧名解析成现字段名，去重保序。"""
    return list(dict.fromkeys(ALIAS.get(n, n) for n in names))


# 不能进文件名的字符：/ 与反斜杠（路径分隔）、ASCII 冒号（Windows 非法、SMB 上用不了）、
# 以及 0x00-0x1f 控制字符。统一替换成全角等价字符，保留可读性而不是变成下划线。
_BAD_CHARS = {"/": "／", "\\": "＼", ":": "：", "*": "＊", "?": "？",
              '"': "＂", "<": "＜", ">": "＞", "|": "｜"}
_CTRL = re.compile(r"[\x00-\x1f]")
_MAX_BYTES = 200                                   # 文件名主体字节上限（.yaml 再占 5，远低于 255）


def sanitize(title):
    """title -> 跨平台安全、仍可读的文件名主体（只做必要替换，尽可能保留原标题）。"""
    s_ = _CTRL.sub(" ", title or "")
    for bad, good in _BAD_CHARS.items():
        s_ = s_.replace(bad, good)
    s_ = re.sub(r"\s+", " ", s_).strip().strip(". ")
    if len(s_.encode("utf-8")) > _MAX_BYTES:
        s_ = s_.encode("utf-8")[:_MAX_BYTES].decode("utf-8", "ignore").rstrip()
    return s_


def _yamls(d):
    return [os.path.join(d, n) for n in sorted(os.listdir(d))
            if n.endswith(".yaml") and not n.startswith("_") and os.path.isfile(os.path.join(d, n))]


def entry_files():
    """所有条目文件：output/情报库/<采集日期>/<状态>/<标题>.yaml；
    兼容旧版 <采集日期>/<标题>.yaml 与根目录平铺。跳过以 _ 开头的说明/归档文件与目录。"""
    if not os.path.isdir(IDIR):
        return []
    out = _yamls(IDIR)
    for name in sorted(os.listdir(IDIR)):
        p = os.path.join(IDIR, name)
        if name.startswith("_") or not os.path.isdir(p):
            continue
        out += _yamls(p)
        for st in STATUS:
            sp = os.path.join(p, st)
            if os.path.isdir(sp):
                out += _yamls(sp)
    return out


def dir_status(path):
    """文件所在的状态目录名（不在状态目录下返回 None）。"""
    d = os.path.basename(os.path.dirname(path))
    return d if d in STATUS else None


def date_dir(e):
    """条目所属目录名 = 采集日期（collected 的日期部分）；缺失或非法时退回「未标日期」。"""
    d = str(e.get("collected") or "")[:10]
    return d if DATE_RE.match(d) else "未标日期"


def orphan_files():
    """扫描范围之外的 yaml：递归找，扣掉 entry_files() 认得的那些。
    这些文件会被 read_db 静默忽略（等于丢数据），check 里要报出来而不是装作不存在。
    以 _ 开头的文件与目录是约定的说明/归档区，不算孤儿。"""
    known = set(os.path.realpath(p) for p in entry_files())
    out = []
    for root, dirs, files in os.walk(IDIR):
        dirs[:] = [d for d in dirs if not d.startswith("_")]
        for n in files:
            if not n.endswith(".yaml") or n.startswith("_"):
                continue
            p = os.path.join(root, n)
            if os.path.realpath(p) not in known:
                out.append(p)
    return out


def read_db():
    """读全部条目。文件损坏时明确报错，不静默跳过（静默跳过等于丢数据）。"""
    entries = []
    for path in entry_files():
        with open(path, encoding="utf-8") as f:
            doc = yaml.safe_load(f) or {}
        e = doc.get("entry") if isinstance(doc, dict) and "entry" in doc else doc
        if not isinstance(e, dict):
            sys.exit("文件格式不对，应为一条情报的记录：%s" % path)
        if not e.get("id"):
            sys.exit("文件缺少 id 字段（无法定位这条情报，也不该静默删除）：%s" % path)
        e["_path"] = path
        entries.append(e)
    return entries


def target_status(e, regroup):
    """该条目应落的状态目录：regroup（repair）时取当前 status；否则沿用文件已在的状态目录，
    新条目/旧版无状态目录的文件取当前 status。即「状态变化不移动文件」。"""
    if not regroup and e.get("_path"):
        st = dir_status(e["_path"])
        if st:
            return st
    return e.get("status") if e.get("status") in STATUS else STATUS[0]


def plan_files(entries, regroup=False):
    """给每条情报分配路径 output/情报库/<采集日期>/<状态>/<文件名>。按 id 排序分配，保证同样数据每次
    运行得到同样结果（若按文件名排序分配，同名条目的后缀会随排序互换，导致每次运行都改名）。"""
    used, plan = set(), {}
    for e in sorted(entries, key=lambda x: x["id"]):
        sub = os.path.join(date_dir(e), target_status(e, regroup))
        base = sanitize(e.get("title")) or e["id"]
        name = base + ".yaml"
        if (sub, name) in used:
            name = "%s [%s].yaml" % (base, e["id"][:6])
        k = 2
        while (sub, name) in used:
            name = "%s [%s-%d].yaml" % (base, e["id"][:6], k)
            k += 1
        used.add((sub, name))
        plan[e["id"]] = os.path.join(IDIR, sub, name)
    return [(plan[e["id"]], e) for e in entries]


def write_db(entries, regroup=False):
    """把全部条目落盘：每条一个文件，按 采集日期/状态 分目录（regroup=False 时已有文件不换状态目录），
    清掉已不在库里的条目文件与空目录。"""
    if not os.path.isdir(IDIR):
        os.makedirs(IDIR)
    head = "# 友商情报库条目（由 intel.py 维护，勿手改；字段定义见 template/情报库模板.yaml）\n"
    planned = plan_files(entries, regroup)
    keep = set()
    for path, e in planned:
        d = os.path.dirname(path)
        if not os.path.isdir(d):
            os.makedirs(d)
        body = {k: v for k, v in e.items() if k != "_path"}
        with open(path, "w", encoding="utf-8") as f:
            f.write(head + yaml.safe_dump(body, allow_unicode=True, sort_keys=False, width=1000))
        keep.add(path)
    for path in entry_files():
        if path not in keep:
            os.remove(path)
    for name in sorted(os.listdir(IDIR)):          # 清掉空的状态目录与日期目录（不动 _ 前缀目录）
        p = os.path.join(IDIR, name)
        if not os.path.isdir(p) or name.startswith("_"):
            continue
        for st in STATUS:
            sp = os.path.join(p, st)
            if os.path.isdir(sp) and not os.listdir(sp):
                os.rmdir(sp)
        if not os.listdir(p):
            os.rmdir(p)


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
    if e.get("status") == "已驳回" and e.get("reject_reason") not in REJECT:
        errs.append("已驳回须填 reject_reason（%s）" % "/".join(REJECT))
    return errs


def cmd_add(a):
    comp, src, fmap = refs()
    entries = read_db()
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fields = canon(split(a.field))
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


def cmd_migrate(a):
    """把旧的单文件情报库（config/情报库.yaml 那种 entries: 列表）拆成一条一个文件。"""
    if not os.path.exists(a.src):
        sys.exit("找不到源文件：%s" % a.src)
    with open(a.src, encoding="utf-8") as f:
        doc = yaml.safe_load(f) or {}
    entries = doc.get("entries") if isinstance(doc, dict) else None
    if not entries:
        sys.exit("源文件里没有 entries 列表：%s" % a.src)
    existing = {e["id"]: e for e in read_db()}
    added = updated = 0
    for e in entries:
        if e["id"] in existing:
            updated += 1
        else:
            added += 1
        existing[e["id"]] = e
    order = list(existing.values())
    write_db(order)
    print("已导入 %d 条（新增 %d，已存在 %d）→ %s" % (len(entries), added, updated, IDIR))
    print("源文件保留未动：%s（确认无误后可自行删除）" % a.src)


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
    if getattr(a, "reason", None):
        x["reject_reason"] = a.reason
    if a.note is not None:
        x["review_note"] = a.note
    if a.reviewer:
        x["reviewer"] = a.reviewer
    # 摘要重写：模板约定「摘要生成模块可重写，改后 summary_by 记录生成者」。
    # 只改摘要与字段归属，不碰 id/url/published 等事实字段。
    if a.summary is not None:
        x["summary"] = a.summary
        x["summary_by"] = a.summary_by or "人工"
    if a.field:
        x["fields"] = canon(split(a.field))
        # 字段变了，主题/标签按新字段重新推导，避免两者不一致
        x["topics"] = list(dict.fromkeys(fmap[f][0] for f in x["fields"] if f in fmap))
        x["tags"] = list(dict.fromkeys(fmap[f][1] for f in x["fields"] if f in fmap))
    errs = validate(x, comp, src, fmap)
    if errs:
        sys.exit("拒绝：\n  " + "\n  ".join(errs))
    write_db(entries)
    print("已更新", x["id"], x["status"])


def pick(a):
    """按 source / company / status / field 过滤。status 可写逗号分隔的多个状态。"""
    r = read_db()
    if getattr(a, "source", None):
        r = [x for x in r if x["source"] == a.source]
    if getattr(a, "company", None):
        r = [x for x in r if a.company in (x.get("companies") or [])]
    want = [s.strip() for s in str(getattr(a, "status", "") or "").split(",") if s.strip()]
    if want:
        r = [x for x in r if x["status"] in want]
    elif getattr(a, "exclude_rejected", False):
        r = [x for x in r if x["status"] != "已驳回"]   # 已驳回不再流转给人工
    fw = getattr(a, "field", None)
    if fw:
        if not ALIAS:
            refs()
        fw = ALIAS.get(fw, fw)
        r = [x for x in r if fw in (x.get("fields") or [])]
    return r


def brief(x):
    """条目的可机读摘要字段（不含 _path 与内部键）。"""
    return {k: x.get(k) for k in ("id", "title", "url", "source", "published", "collected",
                                  "status", "companies", "fields", "summary")}


def cmd_latest(a):
    r = pick(a)
    print(max((str(x["published"]) for x in r), default="无记录"))


def cmd_show(a):
    x = find(read_db(), a.id)
    if getattr(a, "json", False):
        print(json.dumps(brief(x), ensure_ascii=False))
        return
    print("%s | %s | %s" % (x["id"], x["status"], x["title"]))
    print("  URL    %s" % x["url"])
    print("  来源   %s ｜ 发布 %s ｜ 采集 %s" % (x["source"], x["published"], x["collected"]))
    print("  企业   %s" % "、".join(x.get("companies") or []))
    print("  字段   %s" % "、".join(x.get("fields") or []))
    print("  摘要   %s" % (x.get("summary") or ""))
    print("  复核   %s%s" % (x.get("reviewer") or "—",
                            ("：" + x["review_note"]) if x.get("review_note") else ""))


def cmd_list(a):
    a.exclude_rejected = not a.all
    rows = sorted(pick(a), key=lambda x: str(x["published"]), reverse=True)
    if getattr(a, "json", False):
        for x in rows:
            print(json.dumps(brief(x), ensure_ascii=False))
        return
    for x in rows:
        print("%s | %s | %s | %s | %s" % (x["id"], x["published"], "/".join(x["companies"]), x["status"], x["title"]))


def cmd_repair(a):
    """显式归位：按 collected 定日期目录、按**当前** status 定状态子目录、按 title 重算文件名。"""
    comp, src, fmap = refs()
    entries = read_db()
    before = {e["id"]: os.path.relpath(e["_path"], IDIR) for e in entries}
    renamed = 0
    for e in entries:                               # 字段合并后：旧字段名改写成现字段名，主题/标签重推
        new = canon(e.get("fields") or [])
        if new != (e.get("fields") or []):
            e["fields"] = new
            e["topics"] = list(dict.fromkeys(fmap[f][0] for f in new if f in fmap))
            e["tags"] = list(dict.fromkeys(fmap[f][1] for f in new if f in fmap))
            renamed += 1
    if renamed:
        print("字段名按合并结果改写 %d 条" % renamed)
    write_db(entries, regroup=True)
    after = {e["id"]: os.path.relpath(e["_path"], IDIR) for e in read_db()}
    changed = [(i, before[i], after.get(i)) for i in before if before[i] != after.get(i)]
    for i, b, af in changed:
        print("重命名 %s：%s → %s" % (i, b, af))
    print("共 %d 条，改名/移位 %d 条" % (len(entries), len(changed)))


def cmd_check(a):
    comp, src, fmap = refs()
    entries, bad, seen, urls = read_db(), 0, set(), set()
    moved = []
    paths = {}
    for x in entries:
        paths.setdefault(x["_path"], []).append(x)
    for path, xs in paths.items():
        if len(xs) > 1:
            bad += 1
            print("[error] 同一文件里有 %d 条情报：%s" % (len(xs), path))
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
    for x in entries:
        expect = sanitize(x.get("title")) or x["id"]
        rel = os.path.relpath(x["_path"], IDIR)
        name = os.path.basename(x["_path"])
        if not (name == expect + ".yaml" or name.startswith(expect + " [")):
            print("[warn] 文件名与 title 不一致（可运行 repair 重命名）：%s" % rel)
        parts = rel.split(os.sep)
        if len(parts) != 3 or parts[0] != date_dir(x) or parts[1] not in STATUS:
            print("[warn] 未按 采集日期/状态 归档（应放 %s/%s/，可运行 repair 归位）：%s"
                  % (date_dir(x), x.get("status"), rel))
        elif parts[1] != x.get("status"):
            moved.append(x)
    if moved:
        print("[info] %d 条状态已变、文件仍在原状态目录（设计如此；需重新分组时运行 repair）" % len(moved))
    for p in orphan_files():
        bad += 1
        print("[error] 该文件不在扫描范围内，条目会被漏读：%s"
              % os.path.relpath(p, IDIR))
    by_date, by_st = {}, {}
    for x in entries:
        by_date[date_dir(x)] = by_date.get(date_dir(x), 0) + 1
        by_st[x.get("status")] = by_st.get(x.get("status"), 0) + 1
    print("按采集日期：" + "，".join("%s %d 条" % (d, by_date[d]) for d in sorted(by_date)))
    print("按当前状态：" + "，".join("%s %d 条" % (k, by_st[k]) for k in STATUS if k in by_st))
    print("共 %d 条，%d 个错误（数据目录 %s）" % (len(entries), bad, os.path.relpath(IDIR, ROOT)))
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
    x.add_argument("--reason", choices=REJECT, help="驳回原因（status=已驳回 时必填）")
    x.add_argument("--summary", help="重写摘要（≤150 字），同时写 summary_by")
    x.add_argument("--summary-by", dest="summary_by", help="摘要生成者，缺省记「人工」")
    x.add_argument("--field", help="改提及字段（逗号分隔），主题/标签随之重新推导")
    x.set_defaults(fn=cmd_review)
    for n, fn in (("latest", cmd_latest), ("list", cmd_list)):
        x = s.add_parser(n)
        for k in ("source", "company", "status"):
            x.add_argument("--" + k)
        if n == "list":
            x.add_argument("--field", help="按卡片字段名过滤（取 fields 含该字段的条目）")
            x.add_argument("--json", action="store_true", help="每行一条 JSON，供脚本消费")
            x.add_argument("--all", action="store_true", help="含已驳回（默认不列出已驳回）")
        x.set_defaults(fn=fn)
    x = s.add_parser("show", help="查看一条情报全文（--json 供 card.py --intel 引用）")
    x.add_argument("id")
    x.add_argument("--json", action="store_true")
    x.set_defaults(fn=cmd_show)
    s.add_parser("check").set_defaults(fn=cmd_check)
    x = s.add_parser("migrate", help="把旧的单文件情报库拆成一条一个文件")
    x.add_argument("--from", dest="src", required=True)
    x.set_defaults(fn=cmd_migrate)
    s.add_parser("repair", help="按 collected 归位日期目录 + 按当前 status 归位状态子目录 + 按 title 重算文件名").set_defaults(fn=cmd_repair)
    a = p.parse_args()
    # 进程级互斥：write_db 是「读全库→整库回写」，并发写会互相删掉对方刚写的条目
    import fcntl
    os.makedirs(IDIR, exist_ok=True)
    with open(os.path.join(IDIR, "_lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        a.fn(a)


if __name__ == "__main__":
    main()
