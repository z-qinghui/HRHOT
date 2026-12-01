#!/usr/bin/env python3
"""友商情报卡维护脚本（仅标准库）。

字段是原子；总结块记录所依据内容的指纹，依据变化即标「待刷新」，避免僵尸总结。
头部 created 一经生成固定；updated 仅在卡片内容真实变化时更新。

  init <企业> [--out 路径]        从模板生成卡片
  set <卡> <字段ID> --value … [--src S1,S2] [--conf 1-5] [--status …] [--by …]
  src <卡> --id <信源id> --url … [--date …] [--excerpt …]   登记来源，输出 [S#]
  sync <卡>                       重算指纹/完成度/日期，标记过期总结
  stale <卡>                      输出待刷新总结及其依据材料
  seal <卡> <总结键…> [--text …]  重写完成后封印（键如 G:C1-G1、C:C1、T:TOP、K:TOP）
  check <卡>                      只读校验（退出码 1 表示有错误）
  upgrade <卡>                    按模板补齐缺失字段块
"""
import argparse, hashlib, os, re, sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
CONFIG = os.path.join(ROOT, "config")
TEMPLATE_DIR = os.path.join(ROOT, "template")
OUTPUT = os.path.join(ROOT, "output")
CARDS = os.path.join(OUTPUT, "cards")
TEMPLATE = os.path.join(TEMPLATE_DIR, "友商情报卡模板.md")
STATUS = {"待采": "⬜ 待采", "已采未验": "🟨 已采未验", "已验证": "✅ 已验证", "存疑": "⚠️ 存疑", "不适用": "➖ 不适用"}
FIELD_RE = re.compile(r"<!-- field:([\w-]+) -->(.*?)<!-- /field -->", re.S)
SUM_RE = re.compile(r"<!-- summary:(\w):([\w-]+)((?: based_on:\w+)?) -->\n(.*?)<!-- /summary -->", re.S)
AUTO_RE = re.compile(r"<!--auto:([\w:]+)-->(.*?)<!--/auto-->", re.S)
MARK_RE = re.compile(r"^> ⚠️ \*\*待刷新\*\*.*\n", re.M)
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)


README = os.path.join(ROOT, "agentInfo", "README.md")
FREF_RE = re.compile(r"(?<!\[)\bF:(C\d+-G\d+-F\d+)\b(?!\])")


def prompt_of(name):
    """从 README「总结生成规则与提示词」读取 #### prompt:<name> 下的 text 代码块。"""
    try:
        t = open(README, encoding="utf-8").read()
    except OSError:
        return "(README 不存在，无提示词)"
    m = re.search(r"#### prompt:%s\n\n```text\n(.*?)\n```" % re.escape(name), t, re.S)
    return m.group(1) if m else f"(README 缺少 prompt:{name})"


def positioning():
    """读取 README「我方定位」下方的一行定位 + 三条项目符号。"""
    try:
        t = open(README, encoding="utf-8").read()
    except OSError:
        return "(未配置)"
    i = t.find("**我方定位**")
    if i < 0:
        return "(未配置)"
    lines = t[i:].split("\n")
    out = [re.sub(r"\*\*", "", lines[0])]
    for ln in lines[1:]:
        if ln.startswith("- "):
            out.append(re.sub(r"\*\*", "", ln[2:]))
        elif ln.strip() and len(out) > 1:
            break
    if len(out) < 2:
        return "(未配置：README 我方定位未填写)"
    out[0] = re.sub(r"^我方定位[^：]*：", "", out[0])
    return "\n".join(out)


def linkify(body):
    return FREF_RE.sub(lambda m: f"[F:{m.group(1)}](#{m.group(1).lower()})", body)


def candidates(fs, n=15):
    rank = {"高": 0, "中": 1}
    ok = [f for f in fs if f["status"][:1] in ("🟨", "✅") and f["value"]]
    def conf(f):
        return int(f["conf"]) if (f["conf"] or "").isdigit() else 0
    ok.sort(key=lambda f: (rank.get(f["prio"], 1), -conf(f), f["date"] or ""), reverse=False)
    ok.sort(key=lambda f: (rank.get(f["prio"], 1), -conf(f)))
    return ok[:n]


def today():
    return os.environ.get("CARD_TODAY") or date.today().isoformat()


def h(s):
    return hashlib.sha1(s.encode("utf-8")).hexdigest()[:6]


def cells(line):
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def parse_field(fid, body):
    rows = [l for l in body.split("\n") if l.startswith("|")]
    c = cells(rows[2]) if len(rows) >= 3 else [""] * 5
    c += [""] * (5 - len(c))
    name = re.search(r"#### `[\w-]+` (.*?) · `", body)
    val = "" if "{{" in c[0] else c[0]
    pr = re.search(r"· `(高|中)`", body)
    return dict(id=fid, name=name.group(1) if name else fid, value=val, src=c[1], conf=c[2],
                status=c[3], date=c[4], prio=pr.group(1) if pr else "中")


def fields(text):
    return [parse_field(m.group(1), m.group(2)) for m in FIELD_RE.finditer(text)]


def fhash(f):
    return h(f"{f['value']}|{f['conf']}|{f['status']}")


def filled(f):
    return not (f["status"].startswith("⬜") or f["status"].startswith("➖") or not f["status"])


def summaries(text):
    out = {}
    for m in SUM_RE.finditer(text):
        body = MARK_RE.sub("", m.group(4))
        based = m.group(3).split(":")[1] if m.group(3) else ""
        out[(m.group(1), m.group(2))] = dict(body=body, based=based, ph="{{" in body)
    return out


def sum_hash(s):
    return h(s["body"].strip())


def dep_hash(key, fs, sums):
    kind, sid = key
    if kind == "G":
        return h("".join(f"{f['id']}:{fhash(f)};" for f in fs if f["id"].startswith(sid + "-")))
    if kind == "C":
        return h("".join(f"{k[1]}:{sum_hash(v)};" for k, v in sorted(sums.items())
                         if k[0] == "G" and k[1].startswith(sid + "-")))
    return h("".join(f"{k[1]}:{sum_hash(v)};" for k, v in sorted(sums.items()) if k[0] == "C"))


def scope_fields(key, fs):
    kind, sid = key
    if kind == "G":
        return [f for f in fs if f["id"].startswith(sid + "-")]
    if kind == "C":
        return [f for f in fs if f["id"].startswith(sid + "-")]
    return fs


def states(text):
    fs, sums = fields(text), summaries(text)
    res = {}
    for key, s in sums.items():
        has = any(filled(f) for f in scope_fields(key, fs))
        if s["ph"]:
            res[key] = ("待撰写", "已有采集数据，总结仍是占位") if has else ("未填写", "")
        elif not s["based"]:
            res[key] = ("待封印", "总结已写但未封印")
        elif s["based"] != dep_hash(key, fs, sums):
            res[key] = ("过期", "依据内容已变化")
        else:
            res[key] = ("最新", "")
    return fs, sums, res


def auto_get(text, k):
    m = re.search(r"<!--auto:%s-->(.*?)<!--/auto-->" % re.escape(k), text, re.S)
    return m.group(1) if m else ""


def fm_get(text, k):
    m = re.search(rf'^{k}: "(.*)"$', text, re.M)
    return m.group(1) if m else ""


def fm_set(text, k, v):
    return re.sub(rf'^({k}: ").*(")$', lambda m: m.group(1) + v + m.group(2), text, count=1, flags=re.M)


def auto_set(text, k, v):
    return re.sub(rf"(<!--auto:{re.escape(k)}-->).*?(<!--/auto-->)", lambda m: m.group(1) + v + m.group(2),
                  text, flags=re.S)


def body_hash(text):
    t = FM_RE.sub("", text, count=1)
    t = AUTO_RE.sub("", t)
    return h(MARK_RE.sub("", t))


def seal_of(created, cid):
    return h(created + "|" + cid)


def first_sentence(body):
    t = re.sub(r"^> \*\*[^*]+\*\*：", "", body.strip()).replace("\n", " ").lstrip("> ").strip()
    return re.split(r"(?<=[。；;.])", t)[0] if t else "—"


def sync(text, init=False):
    fs, sums, res = states(text)
    # 总结标记
    def fix(m):
        key = (m.group(1), m.group(2))
        st, why = res[key]
        body = MARK_RE.sub("", m.group(4))
        if st in ("过期", "待撰写", "待封印"):
            body = f"> ⚠️ **待刷新**（{st}：{why}）\n" + body
        return f"<!-- summary:{m.group(1)}:{m.group(2)}{m.group(3)} -->\n{body}<!-- /summary -->"
    text = SUM_RE.sub(fix, text)
    # 完成度 / 最近核验 / 速览
    def cnt(sub):
        tot = [f for f in sub if not f["status"].startswith("➖")]
        a = sum(1 for f in tot if filled(f))
        return f"{a}/{len(tot)} = {a / len(tot) * 100:.1f}%" if tot else "0/0"
    tot_all = [f for f in fs if not f["status"].startswith("➖")]
    hi = [f for f in tot_all if f["prio"] == "高"]
    hi_done = sum(1 for f in hi if filled(f))
    ver = sum(1 for f in tot_all if f["status"].startswith("✅"))
    extra = f"（高优先 {hi_done}/{len(hi)} = {hi_done / len(hi) * 100:.1f}%；已验证 {ver}）" if hi else ""
    text = auto_set(text, "done:ALL", cnt(fs) + extra)
    rows = ["| 维度 | 一句话小结 | 完成度 | 最近核验 |", "| --- | --- | --- | --- |"]
    for m in re.finditer(r"## (.)\s+(.*?)\n\n完成度 <!--auto:done:(C\d+)-->", text):
        cid = m.group(3)
        sub = [f for f in fs if f["id"].startswith(cid + "-")]
        dates = [f["date"] for f in sub if f["date"]]
        text = auto_set(text, f"done:{cid}", cnt(sub))
        text = auto_set(text, f"last:{cid}", max(dates) if dates else "—")
        s = sums.get(("C", cid))
        summ = "—" if not s or s["ph"] else first_sentence(s["body"])
        rows.append(f"| [{m.group(2)}](#{cid.lower()}) | {summ} | {cnt(sub)} | {max(dates) if dates else '—'} |")
    text = auto_set(text, "overview", "\n".join(rows))
    pend = [f"{k[0]}:{k[1]}" for k, v in res.items() if v[0] in ("过期", "待撰写", "待封印")]
    text = auto_set(text, "stale", f"⚠️ **{len(pend)} 处总结待刷新**：{'、'.join(pend)}" if pend else "✅ 总结均为最新")
    # 日期
    bh = body_hash(text)
    if init or not fm_get(text, "content_hash"):
        text = fm_set(text, "content_hash", bh)
    elif bh != fm_get(text, "content_hash"):
        text = fm_set(text, "content_hash", bh)
        text = fm_set(text, "updated", today())
    text = auto_set(text, "created", fm_get(text, "created"))
    text = auto_set(text, "updated", fm_get(text, "updated"))
    return text


def load(p):
    return open(p, encoding="utf-8").read()


def save(p, t):
    open(p, "w", encoding="utf-8").write(t)


def cmd_init(a):
    t = load(TEMPLATE)
    d = today()
    cid = f"CARD-{a.company}-{d.replace('-', '')}"
    for k, v in {"card_id": cid, "company": a.company, "created": d, "updated": d}.items():
        t = t.replace("{{" + k + "}}", v)
    t = fm_set(t, "created_seal", seal_of(d, cid))
    out = a.out or os.path.join(CARDS, f"{a.company}.md")
    if os.path.exists(out):
        sys.exit(f"已存在：{out}")
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    save(out, sync(t, init=True))
    print("已生成", out)


def cmd_set(a):
    t = load(a.card)
    m = next((m for m in FIELD_RE.finditer(t) if m.group(1) == a.fid), None)
    if not m:
        sys.exit(f"字段不存在：{a.fid}")
    f = parse_field(a.fid, m.group(2))
    body = m.group(2)
    if a.value is not None:
        v = a.value.replace("|", r"\|").replace("\n", "<br>")
    else:
        v = f["value"]
    src = "".join(f"[{s.strip()}]" for s in a.src.split(",")) if a.src is not None else f["src"]
    conf = a.conf if a.conf is not None else f["conf"]
    if a.status:
        if a.status not in STATUS:
            sys.exit("status 可选：" + "/".join(STATUS))
        st = STATUS[a.status]
    elif a.value is not None and f["status"].startswith("⬜"):
        st = STATUS["已采未验"]
    else:
        st = f["status"]
    for s in re.findall(r"\[(S\d+)\]", src):
        if f"| [{s}] |" not in t:
            sys.exit(f"来源 [{s}] 未登记，先用 src 命令登记")
    if st.startswith("✅") and not src:
        sys.exit("已验证必须有来源引用")
    if conf and not re.fullmatch(r"[1-5]", conf):
        sys.exit("conf 须为 1-5")
    row = f"| {v or '{{值}}'} | {src} | {conf} | {st} | {today()} |"
    body = re.sub(r"(\| --- \|[^\n]*\n)\|[^\n]*", lambda _: _.group(1) + row, body, count=1)
    if f["value"] and a.value is not None and v != f["value"]:
        old = f["value"][:40] + ("…" if len(f["value"]) > 40 else "")
        rec = f"旧值「{old}」({f['date'] or today()})"
        body = re.sub(r"历史：(.*?)</sub>",
                      lambda x: "历史：" + (rec if x.group(1) == "—" else x.group(1) + "；" + rec) + "</sub>", body, count=1)
    t = t[:m.start(2)] + body + t[m.end(2):]
    note = a.note or ("更新值" if a.value is not None else "更新属性")
    t = t.replace("<!-- log:end -->", f"| {today()} | {a.fid} | {note} | {a.by} |\n<!-- log:end -->")
    save(a.card, sync(t))
    print("已更新", a.fid)
    cmd_stale(argparse.Namespace(card=a.card, brief=True))


def cmd_src(a):
    t = load(a.card)
    n = max([int(x) for x in re.findall(r"\| \[S(\d+)\] \|", t)] or [0]) + 1
    ex = (a.excerpt or "").replace("|", "\\|")
    row = f"| [S{n}] | {a.id} | {a.url} | {a.date or today()} | {ex} |"
    t = t.replace("<!-- sources:end -->", row + "\n<!-- sources:end -->")
    save(a.card, sync(t))
    print(f"[S{n}]")


def cmd_sync(a):
    t = load(a.card)
    save(a.card, sync(t))
    cmd_stale(argparse.Namespace(card=a.card, brief=True))


def cmd_stale(a):
    t = load(a.card)
    fs, sums, res = states(t)
    pend = [k for k, v in res.items() if v[0] in ("过期", "待撰写", "待封印")]
    print(f"待刷新总结：{len(pend)}")
    for k in pend:
        print(f"  - {k[0]}:{k[1]}  [{res[k][0]}] {res[k][1]}")
    if getattr(a, "brief", False) or not pend:
        return
    for k in pend:
        print(f"\n===== {k[0]}:{k[1]} 生成要求 =====\n{prompt_of('common')}\n\n{prompt_of(k[0])}")
        if k[0] == "T":
            print(f"整体完成度：{auto_get(t, 'done:ALL')}\n我方定位：{positioning()}")
        if k[0] == "K":
            print("候选字段（已按优先级/置信度排序）：")
            for f in candidates(fs):
                print(f"  F:{f['id']} {f['name']} | {f['value']} | 置信{f['conf'] or '-'} | {f['status']} | 核验{f['date'] or '-'}")
        print(f"\n===== {k[0]}:{k[1]} 当前总结 =====\n{sums[k]['body'].strip()}\n----- 依据材料 -----")
        if k[0] == "G":
            for f in scope_fields(k, fs):
                print(f"{f['id']} {f['name']} | {f['value'] or '(空)'} | 来源{f['src'] or '无'} | 置信{f['conf'] or '-'} | {f['status']}")
        else:
            want = "G" if k[0] == "C" else "C"
            for kk, v in sorted(sums.items()):
                if kk[0] == want and (k[0] == "T" or k[0] == "K" or kk[1].startswith(k[1] + "-")):
                    print(f"{kk[0]}:{kk[1]}: {v['body'].strip()}")
    print("\n重写后执行：card.py seal <卡> <总结键…>")


def cmd_seal(a):
    t = load(a.card)
    for key in a.keys:
        kind, sid = key.split(":", 1)
        mm = next((m for m in SUM_RE.finditer(t) if (m.group(1), m.group(2)) == (kind, sid)), None)
        if not mm:
            sys.exit(f"总结不存在：{key}")
        if a.text is not None:
            body = linkify(a.text.strip("\n")) + "\n"
            t = t[:mm.start(4)] + body + t[mm.end(4):]
        fs, sums, _ = states(t)
        if sums[(kind, sid)]["ph"]:
            sys.exit(f"{key} 仍含 {{{{占位}}}}，请先写入实际内容")
        hh = dep_hash((kind, sid), fs, sums)
        t = SUM_RE.sub(lambda m: f"<!-- summary:{m.group(1)}:{m.group(2)} based_on:{hh} -->\n{MARK_RE.sub('', m.group(4))}<!-- /summary -->"
                       if (m.group(1), m.group(2)) == (kind, sid) else m.group(0), t)
        save(a.card, sync(t))
        t = load(a.card)
    print("已封印", " ".join(a.keys))
    cmd_stale(argparse.Namespace(card=a.card, brief=True))


def cmd_check(a):
    t = load(a.card)
    err, warn = [], []
    cid, created = fm_get(t, "card_id"), fm_get(t, "created")
    if fm_get(t, "created_seal") != seal_of(created, cid):
        err.append("created 与 created_seal 不符：创建日期被改动")
    fs, sums, res = states(t)
    reg = set(re.findall(r"\| \[(S\d+)\] \|", t))
    for f in fs:
        if f["status"].startswith("✅") and not f["src"]:
            err.append(f"{f['id']} 已验证但无来源引用")
        for s in re.findall(r"\[(S\d+)\]", f["src"]):
            if s not in reg:
                err.append(f"{f['id']} 引用的 [{s}] 未登记")
        if f["status"].startswith("🟨") and not f["value"]:
            err.append(f"{f['id']} 状态为已采但值为空")
    tmpl = {f["id"] for f in fields(load(TEMPLATE))}
    miss = tmpl - {f["id"] for f in fs}
    if miss:
        warn.append(f"缺 {len(miss)} 个模板字段，可执行 upgrade")
    fids = {f["id"] for f in fs}
    for (kind, sid), sm in sums.items():
        if sm["ph"]:
            continue
        b = sm["body"]
        if kind == "T":
            if not re.search(r"\*\*威胁等级\*\*：(高|中|低)（依据：", b):
                err.append("T:TOP 威胁等级格式不符（应为 高/中/低（依据：…））")
            if not re.search(r"\*\*建议动作\*\*：(跟进|对标|预警|无需动作)", b):
                err.append("T:TOP 建议动作须为 跟进/对标/预警/无需动作")
            if not re.search(r"\*\*一句话判断\*\*：\S", b):
                err.append("T:TOP 缺少一句话判断")
        if kind == "K":
            for n in (1, 2, 3):
                m = re.search(r"\*\*关键事实 %d\*\*：(.+?) → \[F:(C\d+-G\d+-F\d+)\]" % n, b)
                if not m:
                    warn.append(f"K:TOP 关键事实 {n} 缺失或未带 F:ID 链接")
                elif m.group(2) not in fids:
                    err.append(f"K:TOP 关键事实 {n} 引用的 {m.group(2)} 不存在")
        for r in FREF_RE.findall(b):
            warn.append(f"{kind}:{sid} 含未链接的 F:{r}，seal 时会自动转链接")
    pend = [k for k, v in res.items() if v[0] in ("过期", "待撰写", "待封印")]
    if pend:
        warn.append(f"{len(pend)} 处总结待刷新")
    if body_hash(t) != fm_get(t, "content_hash"):
        warn.append("内容有改动尚未 sync，updated 未更新")
    for e in err:
        print("[error]", e)
    for w_ in warn:
        print("[warn] ", w_)
    print(f"{len(err)} error / {len(warn)} warning")
    sys.exit(1 if err else 0)


def cmd_upgrade(a):
    t, tm = load(a.card), load(TEMPLATE)
    have = {m.group(1) for m in FIELD_RE.finditer(t)}
    prev, added = None, 0
    for m in FIELD_RE.finditer(tm):
        fid = m.group(1)
        if fid in have:
            prev = fid
            continue
        block = re.search(rf'<a id="{fid.lower()}"></a>\n<!-- field:{fid} -->.*?<!-- /field -->\n', tm, re.S).group(0)
        anchor = re.search(rf"<!-- field:{prev} -->.*?<!-- /field -->\n", t, re.S) if prev else None
        if not anchor:
            print("跳过（无法定位，需手工合并）", fid)
            continue
        t = t[:anchor.end()] + "\n" + block + t[anchor.end():]
        have.add(fid)
        prev = fid
        added += 1
    t = fm_set(t, "template_version", fm_get(tm, "template_version"))
    save(a.card, sync(t))
    print(f"补入 {added} 个字段块")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("init"); x.add_argument("company"); x.add_argument("--out"); x.set_defaults(fn=cmd_init)
    x = s.add_parser("set"); x.add_argument("card"); x.add_argument("fid")
    for k in ("value", "src", "conf", "status", "note"):
        x.add_argument("--" + k)
    x.add_argument("--by", default="agent"); x.set_defaults(fn=cmd_set)
    x = s.add_parser("src"); x.add_argument("card"); x.add_argument("--id", required=True)
    x.add_argument("--url", required=True); x.add_argument("--date"); x.add_argument("--excerpt"); x.set_defaults(fn=cmd_src)
    for n, fn in (("sync", cmd_sync), ("check", cmd_check), ("upgrade", cmd_upgrade)):
        x = s.add_parser(n); x.add_argument("card"); x.set_defaults(fn=fn)
    x = s.add_parser("stale"); x.add_argument("card"); x.add_argument("--brief", action="store_true"); x.set_defaults(fn=cmd_stale)
    x = s.add_parser("seal"); x.add_argument("card"); x.add_argument("keys", nargs="+"); x.add_argument("--text"); x.set_defaults(fn=cmd_seal)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
