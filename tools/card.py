#!/usr/bin/env python3
"""友商情报卡维护脚本（仅标准库；情报回链通过子进程调用 intel.py，需要 PyYAML）。

字段是原子；总结只有「第 0 层」一页结论，记录所引用字段的指纹，这些字段变化即标「待刷新」，避免僵尸总结。
头部 created 一经生成固定；updated 仅在卡片内容真实变化时更新。

  init <企业> [--out 路径]        从模板生成卡片
  set <卡> <字段ID> --value … [--src S1,S2] [--conf 1-5] [--status …] [--by …]
  src <卡> --id <信源id> --url … [--date …] [--excerpt …]   登记来源，输出 [S#]
  src <卡> --intel <情报id>                                 引用已审核情报（自动填 title/URL/信源，置「已引用」）
  candidates <卡> <字段ID>                                  列该字段的已入库/已引用情报，按发布日倒序
  sync <卡>                       重算指纹/完成度/日期，标记过期总结
  stale <卡>                      输出待刷新总结及其依据材料
  seal <卡> <总结键…> [--text …]  重写完成后封印（键：K:TOP 关键事实、A:ANALYSIS 分析项覆盖、T:TOP 一页判断；先 K 后 A 再 T）
  check <卡>                      只读校验（退出码 1 表示有错误；A 块缺项/无依据字段只告警）
  upgrade <卡>                    按模板补齐缺失字段块与总结块、迁移来源登记表到 6 列
"""
import argparse, hashlib, json, os, re, subprocess, sys
from datetime import date

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # HRHOT/
CONFIG = os.path.join(ROOT, "config")
TEMPLATE_DIR = os.path.join(ROOT, "template")
OUTPUT = os.path.join(ROOT, "output")            # 最终产出：情报卡、情报库
PROCESS = os.path.join(ROOT, "process")          # 过程数据：entities.yaml 等
CARDS = os.path.join(OUTPUT, "情报卡")
TEMPLATE = os.path.join(TEMPLATE_DIR, "友商情报卡模板.md")
STATUS = {"待采": "⬜ 待采", "已采未验": "🟨 已采未验", "已验证": "✅ 已验证", "存疑": "⚠️ 存疑", "不适用": "➖ 不适用"}
FIELD_RE = re.compile(r"<!-- field:([\w-]+) -->(.*?)<!-- /field -->", re.S)
SUM_RE = re.compile(r"<!-- summary:(\w):([\w-]+)((?: based_on:\w+)?) -->\n(.*?)<!-- /summary -->", re.S)
AUTO_RE = re.compile(r"<!--auto:([\w:]+)-->(.*?)<!--/auto-->", re.S)
MARK_RE = re.compile(r"^> ⚠️ \*\*待刷新\*\*.*\n", re.M)
FM_RE = re.compile(r"\A---\n(.*?)\n---\n", re.S)


README = os.path.join(ROOT, "README.md")
FREF_RE = re.compile(r"(?<!\[)\bF:(C\d+-G\d+-F\d+)\b(?!\])")
INTEL = os.path.join(HERE, "intel.py")
# 来源登记表：六列。情报ID 列把卡片来源回链到情报库条目；API 类来源填「—」。
SRC_HEADER = "| 标识 | 情报ID | 信源（信源表 id） | 标题/摘录 | 具体页面 URL（含查询词） | 访问日期 |"
SRC_SEP = "| --- | --- | --- | --- | --- | --- |"
INTEL_OK = ("已入库", "已引用")          # 只有复核通过的情报才能当卡片依据
LOW = "🔸低置信｜"                       # 置信 1~2 的值的醒目前缀（口碑/匿名来源）
AVAIL_LABEL = {"S": "API 结构化直取", "W": "公开网页可抽取", "M": "需登录态/口碑抽样", "I": "多源推断", "X": "公开不可得"}
HEAD_RE = re.compile(r"^#### `([\w-]+)` .*$", re.M)
LEGEND_RE = re.compile(r"^## (?:填写与更新规范|阅读说明)\n.*?(?=^---$)", re.S | re.M)
NOTE_RE = re.compile(r"\n<sub>.*?</sub>\n", re.S)
ENTITY_SRC = ("qcc", "cninfo-api", "cnipa", "creditchina", "tianyancha")   # 按法人主体取数的信源


def company_meta(short):
    """友商清单里该简称的记录（没有返回 {}）。"""
    try:
        import yaml
        with open(os.path.join(CONFIG, "友商清单.yaml"), encoding="utf-8") as fh:
            for c in (yaml.safe_load(fh) or {}).get("companies") or []:
                if c.get("short") == short:
                    return c
    except Exception:
        pass
    return {}


def field_specs():
    """{字段ID: 字段表记录}（avail / avail_nl / primary / backup / rule）。"""
    import yaml
    with open(os.path.join(CONFIG, "竞对信息采集字段.yaml"), encoding="utf-8") as fh:
        d = yaml.safe_load(fh) or {}
    return {f["id"]: f for c in d.get("categories") or [] for g in c.get("groups") or [] for f in g.get("fields") or []}


def avail_of(spec, listed):
    return spec.get("avail") if listed else spec.get("avail_nl", spec.get("avail"))


def analysis_specs():
    """字段表里的分析项：{name, replaces, basis, group, gid}，顺序同字段表（第 0 层 A:ANALYSIS 的行名来自这里）。"""
    import yaml
    with open(os.path.join(CONFIG, "竞对信息采集字段.yaml"), encoding="utf-8") as fh:
        d = yaml.safe_load(fh) or {}
    out = []
    for c in d.get("categories") or []:
        for g in c.get("groups") or []:
            for a in g.get("analysis") or []:
                out.append(dict(name=a["name"], replaces=list(a.get("replaces") or []),
                                basis=a.get("basis") or "", group=g["name"], gid=g["id"]))
    return out


def basis_fields(ana, specs=None):
    """分析项 basis 里点名的字段 → ([(字段ID, 字段名)], [找不到对应采集字段的名字])。"""
    specs = specs or field_specs()
    by_name = {f["name"]: fid for fid, f in specs.items()}
    ids, missing = [], []
    for part in re.split(r"[、，,]", ana.get("basis") or ""):
        nm = re.sub(r"（[^）]*）$", "", part.strip()).strip()
        if not nm:
            continue
        fid = by_name.get(nm)
        if not fid:                              # 容错：basis 是简称，如「研发投入」→「研发投入与费用占比」
            cand = [i for n, i in by_name.items() if n.startswith(nm) or nm.startswith(n)]
            fid = cand[0] if len(cand) == 1 else None
        if fid:
            if fid not in [i for i, _ in ids]:
                ids.append((fid, specs[fid]["name"]))
        elif nm not in missing:
            missing.append(nm)
    return ids, missing


def heading(spec, listed=None):
    """字段标题行：ID 名称 · 优先级 · 可得性（写全称，不用字母代号）。listed=None 用于模板（两种口径都写）。"""
    if listed is None:
        av = AVAIL_LABEL[spec["avail"]]
        if spec.get("avail_nl"):
            av += "（非上市主体：%s）" % AVAIL_LABEL[spec["avail_nl"]]
    else:
        av = AVAIL_LABEL[avail_of(spec, listed)]
    return "#### `%s` %s · `优先级 %s` · `%s`" % (spec["id"], spec["name"], spec["priority"], av)


def refresh_blocks(text):
    """字段区块与字段表对齐：标题行（名称/优先级/可得性）每次按字段表重写；
    主备信源与口径只在字段表维护、不进卡片，区块里只保留本卡自己的「历史」。"""
    try:
        specs = field_specs()
    except Exception:
        return text
    listed = fm_get(text, "listed") == "是"
    try:                                   # 说明段与模板保持一致（旧卡的「填写与更新规范」换成面向读者的「阅读说明」）
        tm = LEGEND_RE.search(load(TEMPLATE))
        if tm:
            text = LEGEND_RE.sub(lambda _: tm.group(0), text, count=1)
    except OSError:
        pass
    text, _ = migrate_log(text)
    text = re.sub(r"<!-- summary:[GC]:[\w-]+(?: based_on:\w+)? -->\n.*?<!-- /summary -->\n\n?", "", text, flags=re.S)
    def fix(m):
        fid, body = m.group(1), m.group(2)
        sp = specs.get(fid)
        if sp:
            body = HEAD_RE.sub(lambda _: heading(sp, listed), body, count=1)
        def note(n):
            hm = re.search(r"历史：(.*?)</sub>", n.group(0), re.S)
            hist = hm.group(1).strip() if hm else ""
            return "\n<sub>历史：%s</sub>\n" % hist if hist and hist != "—" else ""
        body = NOTE_RE.sub(note, body, count=1)
        body = re.sub(r"\n{3,}", "\n\n", body)
        return f"<!-- field:{fid} -->{body}<!-- /field -->"
    return FIELD_RE.sub(fix, text)


def entity_line(meta):
    if not meta:
        return "未在友商清单登记主体口径"
    parts = [meta.get("entity_note") or ("法人主体=" + (meta.get("full") or ""))]
    if meta.get("group_listing"):
        parts.append(meta["group_listing"])
    if meta.get("scope_tag"):
        parts.append("来自工商/知产/风险类信源的值标〔%s〕" % meta["scope_tag"])
    return "；".join(parts)


def preset_na(text, listed, today_):
    """把可得性为 X（公开不可得）的待采字段预置为 ➖ 不适用，写明原因。返回 (新文本, 预置数)。"""
    specs, n = field_specs(), 0
    def fix(m):
        nonlocal n
        sp = specs.get(m.group(1))
        if not sp or avail_of(sp, listed) != "X" or "⬜ 待采" not in m.group(2):
            return m.group(0)
        why = "公开不可得：" + (sp.get("rule") or "无公开来源")
        if sp.get("avail") != "X":
            why = "公开不可得（非上市主体）：" + (sp.get("rule") or "")
        row = f"| {why} | | | ➖ 不适用 | {today_} |"
        body = re.sub(r"(\| --- \|[^\n]*\n)\|[^\n]*", lambda _: _.group(1) + row, m.group(2), count=1)
        n += 1
        return f"<!-- field:{m.group(1)} -->{body}<!-- /field -->"
    return FIELD_RE.sub(fix, text), n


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


def src_rows(text):
    """来源登记表的数据行（已按 | 拆成单元格；旧 5 列格式原样返回，由 upgrade 迁移）。"""
    return [cells(line) for line in text.split("\n") if re.match(r"^\|\s*\[S\d+\]\s*\|", line)]


def intel_cmd(*args):
    proc = subprocess.run([sys.executable, INTEL] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
    return proc.returncode, proc.stdout, proc.stderr


def intel_get(iid):
    """读一条情报（--json）。不存在返回 None，不打印、不吞错细节。"""
    rc, out, err = intel_cmd("show", iid, "--json")
    if rc != 0:
        return None
    try:
        return json.loads(out.strip().splitlines()[0])
    except (IndexError, ValueError):
        return None


def intel_list(company=None, field=None, status="已入库,已引用"):
    """按企业与字段列候选情报（intel.py list --json）。"""
    args = ["list", "--json", "--status", status]
    if company:
        args += ["--company", company]
    if field:
        args += ["--field", field]
    rc, out, err = intel_cmd(*args)
    if rc != 0:
        sys.exit("读取情报库失败：" + (err or out).strip())
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def parse_field(fid, body):
    rows = [l for l in body.split("\n") if l.startswith("|")]
    c = cells(rows[2]) if len(rows) >= 3 else [""] * 5
    c += [""] * (5 - len(c))
    name = re.search(r"#### `[\w-]+` (.*?) · `", body)
    val = "" if "{{" in c[0] else c[0]
    pr = re.search(r"· `(?:优先级 )?(高|中)`", body)
    return dict(id=fid, name=name.group(1) if name else fid, value=val, src=c[1], conf=c[2],
                status=c[3], date=c[4], prio=pr.group(1) if pr else "中")


def fields(text):
    return [parse_field(m.group(1), m.group(2)) for m in FIELD_RE.finditer(text)]


def fhash(f):
    return h(f"{f['value']}|{f['conf']}|{f['status']}")


MISS = ("已查无此项", "渠道未执行")     # ➖ 但仍属应采：查过没查到 / 渠道没跑成，留在分母里，不算已采


def excluded(f):
    """是否从应采分母剔除：➖ 且原因是 公开不可得 / 对本主体不适用（而非「查了没查到」）。"""
    return f["status"].startswith("➖") and not f["value"].startswith(MISS)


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


LOG_HEADER = "| 日期 | 字段 ID | 变更说明 | 更新前值 | 更新后值 | 操作人 |"
LOG_SEP = "| --- | --- | --- | --- | --- | --- |"
LOG_UNKNOWN = "（此前未记录）"


def migrate_log(t):
    """更新记录迁到 6 列（加「更新前值 / 更新后值」）。旧行当时没记值：两列写「此前未记录」，
    只有每个字段最后一行的「更新后值」可以确定（就是卡片现值），据实补上。"""
    lines = t.split("\n")
    try:
        i = next(k for k, line in enumerate(lines) if line.startswith("| 日期 | 字段 ID | 变更说明 | 操作人"))
    except StopIteration:
        return t, 0
    j = i
    while j < len(lines) and lines[j].startswith("|"):
        j += 1
    cur = {f["id"]: f["value"] for f in fields(t)}
    rows = [cells(line) for line in lines[i + 2:j]]
    last = {r[1]: k for k, r in enumerate(rows) if len(r) >= 4}
    new = [LOG_HEADER, LOG_SEP]
    for k, r in enumerate(rows):
        if len(r) < 4:
            continue
        after = cur.get(r[1]) if last.get(r[1]) == k and cur.get(r[1]) else LOG_UNKNOWN
        new.append("| %s | %s | %s | %s | %s | %s |" % (r[0], r[1], r[2], LOG_UNKNOWN, after, r[3]))
    return "\n".join(lines[:i] + new + lines[j:]), len(new) - 2


CITE_RE = re.compile(r"F:(C\d+-G\d+-F\d+)")


def cited(key, sums):
    """总结所依据的字段 ID：关键事实(K)/分析项覆盖(A)=自己引用的字段；一页判断(T)=自己引用的 + 关键事实引用的。"""
    ids = set(CITE_RE.findall(sums[key]["body"]))
    if key[0] == "T" and ("K", key[1]) in sums:
        ids |= set(CITE_RE.findall(sums[("K", key[1])]["body"]))
    return ids


def dep_hash(key, fs, sums):
    """第 0 层三块总结（T 判断 / K 关键事实 / A 分析项覆盖），直接依据所引用的字段；这些字段的值/置信度/状态一变即过期。"""
    ids = cited(key, sums)
    return h("".join(f"{f['id']}:{fhash(f)};" for f in fs if f["id"] in ids))


def scope_fields(key, fs):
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
    text = refresh_blocks(text)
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
        tot = [f for f in sub if not excluded(f)]
        a = sum(1 for f in tot if filled(f))
        return f"{a}/{len(tot)} = {a / len(tot) * 100:.1f}%" if tot else "0/0"
    def cnt_full(sub):
        """全量口径：分母不扣 ➖，四卡同一维度分母相同（40/24/21/33/47，合计 165），用于跨卡比较。"""
        a = sum(1 for f in sub if filled(f))
        return f"{a}/{len(sub)} = {a / len(sub) * 100:.1f}%" if sub else "0/0"
    tot_all = [f for f in fs if not excluded(f)]
    hi = [f for f in tot_all if f["prio"] == "高"]
    hi_done = sum(1 for f in hi if filled(f))
    ver = sum(1 for f in tot_all if f["status"].startswith("✅"))
    na = len(fs) - len(tot_all)
    low = sum(1 for f in tot_all if f["value"].startswith(LOW))
    miss = sum(1 for f in tot_all if f["status"].startswith("➖"))
    extra = (f"（高优先 {hi_done}/{len(hi)} = {hi_done / len(hi) * 100:.1f}%；已验证 {ver}；低置信 {low}；"
             f"查无/未执行 {miss}；全量口径 {cnt_full(fs)}；不适用 {na}）") if hi else ""
    text = auto_set(text, "done:ALL", cnt(fs) + extra)
    rows = ["| 维度 | 完成度（应采） | 全量口径 | 已验证 | 低置信 | 查无/未执行 | 最近核验 |",
            "| --- | --- | --- | --- | --- | --- | --- |"]
    for m in re.finditer(r"## (.)\s+(.*?)\n\n完成度 <!--auto:done:(C\d+)-->", text):
        cid = m.group(3)
        sub = [f for f in fs if f["id"].startswith(cid + "-")]
        dates = [f["date"] for f in sub if f["date"]]
        text = auto_set(text, f"done:{cid}", cnt(sub))
        text = auto_set(text, f"last:{cid}", max(dates) if dates else "—")
        ins = [f for f in sub if not excluded(f)]
        rows.append("| [%s](#%s) | %s | %s | %d | %d | %d | %s |" % (
            m.group(2), cid.lower(), cnt(sub), cnt_full(sub), sum(1 for f in ins if f["status"].startswith("✅")),
            sum(1 for f in ins if f["value"].startswith(LOW)), sum(1 for f in ins if f["status"].startswith("➖")),
            max(dates) if dates else "—"))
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


def resolved_name(short):
    """卡片抬头用调研解析出的现行主体全称（process/entities.yaml，由 resolve_entities.py 生成）。
    友商清单不被改动；解析不到就沿用传入名称。返回 (抬头, 是否被替换)。"""
    path = os.path.join(PROCESS, "entities.yaml")
    if not os.path.exists(path):
        return short, False
    try:
        import yaml
        with open(path, encoding="utf-8") as fh:
            for e in (yaml.safe_load(fh) or {}).get("entities", []):
                if e.get("short") == short and e.get("resolved_full"):
                    return e["resolved_full"], e["resolved_full"] != short
    except Exception:
        pass
    return short, False


def cmd_init(a):
    t = load(TEMPLATE)
    d = today()
    title, swapped = resolved_name(a.company)
    # 文件名与卡片 ID 仍用简称（稳定、好找）；抬头 company 用调研查到的全称
    cid = f"CARD-{a.company}-{d.replace('-', '')}"
    meta = company_meta(a.company)
    if meta.get("full"):
        title = meta["full"]
    listed = bool(meta.get("listed"))
    for k, v in {"card_id": cid, "company": title, "created": d, "updated": d,
                 "entity": meta.get("full") or title, "listed": "是" if listed else "否",
                 "scope_tag": meta.get("scope_tag") or "", "entity_line": entity_line(meta)}.items():
        t = t.replace("{{" + k + "}}", v)
    t, n_na = preset_na(t, listed, d)
    print(f"预置 ➖ 不适用 {n_na} 个（公开不可得，不计入应采分母）")
    if swapped:
        print(f"抬头使用调研解析的主体：{title}（简称 {a.company}）")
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
    if st.startswith("➖") and not (v or "").strip():
        sys.exit("不适用必须写明原因，--value 以下列之一开头：公开不可得：… / 对本主体不适用：…（这两类不计入应采）"
                 "/ 已查无此项：<查了哪些信源> / 渠道未执行：<原因>（这两类仍计入应采、不算已采）")
    if st.startswith("➖") and not v.startswith(("公开不可得", "对本主体不适用") + MISS):
        sys.exit("不适用的原因须以 公开不可得 / 对本主体不适用 / 已查无此项 / 渠道未执行 开头")
    if a.value is not None and not st.startswith("➖"):
        core = v[len(LOW):] if v.startswith(LOW) else v
        tag = fm_get(t, "scope_tag")
        if tag and f"〔{tag}〕" not in core:
            ids = {c[2] for c in src_rows(t) if len(c) >= 6 and c[0].strip("[]") in re.findall(r"S\d+", src)}
            if ids & set(ENTITY_SRC):
                core = core + f"〔{tag}〕"
        v = (LOW + core) if conf in ("1", "2") else core
    row = f"| {v or '{{值}}'} | {src} | {conf} | {st} | {today()} |"
    body = re.sub(r"(\| --- \|[^\n]*\n)\|[^\n]*", lambda _: _.group(1) + row, body, count=1)
    if f["value"] and a.value is not None and v != f["value"]:
        old = f["value"][:40] + ("…" if len(f["value"]) > 40 else "")
        rec = f"旧值「{old}」({f['date'] or today()})"
        if "历史：" in body:
            body = re.sub(r"历史：(.*?)</sub>",
                          lambda x: "历史：" + (rec if x.group(1) == "—" else x.group(1) + "；" + rec) + "</sub>", body, count=1)
        else:
            body = body.rstrip("\n") + "\n\n<sub>历史：" + rec + "</sub>\n\n"
    t = t[:m.start(2)] + body + t[m.end(2):]
    note = a.note or ("更新值" if a.value is not None else "更新属性")
    if a.value is None or v == f["value"]:          # 值没变：把变了的属性写进说明，便于回溯
        ch = [f"{k} {o or '空'}→{n or '空'}" for k, o, n in
              (("状态", f["status"], st), ("置信", f["conf"], conf), ("来源", f["src"], src)) if o != n]
        if ch and not a.note:
            note = "更新属性：" + "；".join(ch)
    t, _ = migrate_log(t)
    t = t.replace("<!-- log:end -->", f"| {today()} | {a.fid} | {note} | {f['value'] or '（空）'} | {v or '（空）'} | {a.by} |\n<!-- log:end -->")
    save(a.card, sync(t))
    print("已更新", a.fid)
    cmd_stale(argparse.Namespace(card=a.card, brief=True))


def cmd_src(a):
    t = load(a.card)
    iid = getattr(a, "intel", None)
    e = None
    if iid:
        e = intel_get(iid)
        if not e:
            sys.exit(f"情报库没有 {iid}（先 intel.py add 再复核入库）")
        if e["status"] not in INTEL_OK:
            sys.exit(f"情报 {iid} 状态为「{e['status']}」，只有 已入库/已引用 的情报才能作卡片依据"
                     f"（先 intel.py review {iid} --status 已入库 --reviewer …）")
        if a.id and a.id != e["source"]:
            sys.exit(f"--id {a.id} 与情报来源「{e['source']}」不一致，去掉 --id 由情报自动填")
        for c in src_rows(t):
            if len(c) >= 6 and c[1] == iid:        # 同一情报重复登记 → 复用编号（幂等）
                print(c[0])
                return
        sid, url, title, ex = e["source"], e["url"], e["title"], ""
    else:
        if not (a.id and a.url):
            sys.exit("非 --intel 登记必须同时给 --id 与 --url")
        sid, url, title, ex = a.id, a.url, "", a.excerpt or ""
    n = max([int(x) for x in re.findall(r"\| \[S(\d+)\] \|", t)] or [0]) + 1
    row = "| [S%d] | %s | %s | %s | %s | %s |" % (
        n, iid or "—", sid,
        (title or ex).replace("|", "\\|"), url.replace("|", "\\|"), a.date or today())
    t = t.replace("<!-- sources:end -->", row + "\n<!-- sources:end -->")
    save(a.card, sync(t))
    print(f"[S{n}]")
    if iid and e["status"] == "已入库":
        rc, out, err = intel_cmd("review", iid, "--status", "已引用",
                                 "--reviewer", getattr(a, "by", None) or "agent")
        if rc == 0:
            print(f"情报 {iid} → 已引用")
        else:
            print("⚠️ 情报状态未能置为「已引用」：" + (err or out).strip(), file=sys.stderr)


def cmd_candidates(a):
    """列某字段可用的已审核情报：已入库（待引用）+ 已引用（可复用）。"""
    t = load(a.card)
    f = next((x for x in fields(t) if x["id"] == a.fid), None)
    if not f:
        sys.exit(f"字段不存在：{a.fid}")
    company = os.path.splitext(os.path.basename(a.card))[0]
    rows = intel_list(company, f["name"])
    if not rows:
        full = fm_get(t, "company")
        if full and full != company:
            rows = intel_list(full, f["name"])
    reg = {}
    for c in src_rows(t):
        if len(c) >= 6 and re.fullmatch(r"S\d+", c[0].strip("[]")):
            reg.setdefault(c[1], c[0])
    print(f"{a.fid} {f['name']} ｜ 企业 {company} ｜ 已审核候选 {len(rows)} 条（按发布日倒序）")
    for x in rows:
        tag = reg.get(x["id"], "新引用")
        print(f"  {tag} ｜ {x['published']} ｜ {x['source']} ｜ {x['id']} ｜ {x['title']}")
        print(f"      {x['url']}")
    if rows:
        print(f"引用：card.py src {a.card} --intel <id>")
    else:
        print("  该字段暂无已入库情报；先采集，再用 intel.py review --status 已入库 复核")


def cmd_gaps(a):
    """列未闭环的字段（⬜ 待采）：按可得性分组，带主/备信源与口径——建卡首轮全量（T0）的工作清单。"""
    t = load(a.card)
    specs = field_specs()
    listed = fm_get(t, "listed") == "是"
    fs = fields(t)
    todo = [f for f in fs if f["status"].startswith("⬜") or not f["status"]]
    want = set((a.avail or "").upper().replace(",", "")) or set("SWMIX")
    order = "SWMIX"
    label = AVAIL_LABEL
    print(f"待采 {len(todo)} / 全量 {len(fs)}（{'上市' if listed else '非上市'}口径）")
    for av in order:
        rows = [f for f in todo if avail_of(specs.get(f["id"], {}), listed) == av and av in want]
        if not rows:
            continue
        print(f"\n== {av} {label[av]}：{len(rows)} 个 ==")
        for f in rows:
            sp = specs.get(f["id"], {})
            print(f"  {f['id']} {f['name']} [{f['prio']}] ｜ 主 {'、'.join(sp.get('primary') or []) or '—'}"
                  f" ｜ 备 {'、'.join(sp.get('backup') or []) or '—'} ｜ {sp.get('rule') or ''}")
    sys.exit(1 if (a.strict and todo) else 0)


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
        print(f"\n===== {k[0]}:{k[1]} 当前总结 =====\n{sums[k]['body'].strip()}")
    print("\n----- 依据材料：全部已采字段 -----")
    for f in fs:
        if filled(f):
            print(f"F:{f['id']} {f['name']} [{f['prio']}] | {f['value']} | 置信{f['conf'] or '-'} | {f['status']}")
    if any(k[0] == "A" for k in pend):
        specs, by_id = field_specs(), {f["id"]: f for f in fs}
        print("\n----- A:ANALYSIS 分析项与依据字段（7 行，行名照抄，逐项写一句话结论） -----")
        for i, ana in enumerate(analysis_specs(), 1):
            ids, missing = basis_fields(ana, specs)
            print(f"\n{i}. {ana['name']}（{ana['gid']} {ana['group']}）依据：{ana['basis']}")
            for fid, name in ids:
                f = by_id.get(fid)
                if f:
                    print(f"   [{f['status'][:1]}] F:{fid} {f['name']} | {f['value'] or '（空）'} | 置信{f['conf'] or '-'}")
            for nm in missing:
                print(f"   ⚠ 无对应采集字段：{nm}")
    order = {"K": 0, "A": 1, "T": 2}
    keys = sorted({k for k in pend}, key=lambda k: (order.get(k[0], 9), k[1]))
    print("\n重写后执行：" + " → ".join(f"card.py seal <卡> {k[0]}:{k[1]}" for k in keys))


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
        if f["status"].startswith("➖") and not f["value"]:
            err.append(f"{f['id']} 标了不适用但没写原因")
        if filled(f) and f["conf"] in ("1", "2") and not f["value"].startswith(LOW):
            err.append(f"{f['id']} 置信 {f['conf']} 的值缺「{LOW}」前缀（用 card.py set 重写）")
        if filled(f) and not f["conf"]:
            err.append(f"{f['id']} 已采但缺置信度")
    tf = {f["id"]: f["name"] for f in fields(load(TEMPLATE))}
    cf = {f["id"]: f["name"] for f in fs}
    if tf != cf:
        err.append(f"卡片字段与模板不一致（模板 {len(tf)} / 卡片 {len(cf)}，差异 "
                   f"{len(set(tf.items()) ^ set(cf.items()))} 处）：字段表改过后须迁移卡片")
    tm_keys = {(m.group(1), m.group(2)) for m in SUM_RE.finditer(load(TEMPLATE))}
    for key in sorted(tm_keys - set(sums)):
        warn.append(f"模板有总结块 {key[0]}:{key[1]}，卡片缺块（运行 card.py upgrade）")
    if fm_get(t, "scope_tag"):
        tag = fm_get(t, "scope_tag")
        reg_src = {c[0].strip("[]"): c[2] for c in src_rows(t) if len(c) >= 6}
        for f in fs:
            if filled(f) and f"〔{tag}〕" not in f["value"] and \
                    any(reg_src.get(s_) in ENTITY_SRC for s_ in re.findall(r"S\d+", f["src"])):
                err.append(f"{f['id']} 来自法人主体信源但缺〔{tag}〕标注")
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
            if not CITE_RE.search(b):
                err.append("T:TOP 未引用任何字段 ID（依据须含 ≥1 个 F:ID）")
        if kind == "K":
            for n in (1, 2, 3):
                m = re.search(r"\*\*关键事实 %d\*\*：(.+?) → \[F:(C\d+-G\d+-F\d+)\]" % n, b)
                if not m:
                    warn.append(f"K:TOP 关键事实 {n} 缺失或未带 F:ID 链接")
                elif m.group(2) not in fids:
                    err.append(f"K:TOP 关键事实 {n} 引用的 {m.group(2)} 不存在")
        if kind == "A":
            names = [x["name"] for x in analysis_specs()]
            rows = [cells(line) for line in b.split("\n")
                    if line.startswith("|") and not line.startswith("| ---") and "| 分析项 |" not in line]
            got = [r[0] for r in rows if r]
            miss = [n for n in names if n not in got]
            extra = [n for n in got if n not in names]
            if miss:
                warn.append(f"A:ANALYSIS 缺 {len(miss)} 项：{'、'.join(miss)}")
            if extra:
                warn.append(f"A:ANALYSIS 有多余行（未在字段表 analysis 中）：{'、'.join(extra)}")
            by_id = {f["id"]: f for f in fs}
            for r in rows:
                if not r:
                    continue
                rowtxt = " | ".join(r)
                refs = CITE_RE.findall(rowtxt)
                if not refs:
                    warn.append(f"A:ANALYSIS「{r[0]}」未标依据字段（每项至少 1 个 F:ID）")
                    continue
                for rid in refs:
                    if rid not in fids:
                        err.append(f"A:ANALYSIS「{r[0]}」引用的 {rid} 不存在")
                cell = r[1] if len(r) > 1 else ""
                norm = re.sub(r"\s+", "", cell.strip().rstrip("。；;"))
                for rid in refs:
                    v = (by_id[rid]["value"] if rid in by_id else "").strip().rstrip("。；;")
                    if norm and v and norm == re.sub(r"\s+", "", v):
                        warn.append(f"A:ANALYSIS「{r[0]}」只复述了字段值，未写结论")
                        break
        for r in FREF_RE.findall(b):
            warn.append(f"{kind}:{sid} 含未链接的 F:{r}，seal 时会自动转链接")
    pend = [k for k, v in res.items() if v[0] in ("过期", "待撰写", "待封印")]
    if pend:
        warn.append(f"{len(pend)} 处总结待刷新")
    if body_hash(t) != fm_get(t, "content_hash"):
        warn.append("内容有改动尚未 sync，updated 未更新")
    # 来源登记表：情报回链必须存在且处于已审核状态（旧 5 列格式先迁移）
    if not any(line.startswith("| 标识 | 情报ID |") for line in t.split("\n")):
        warn.append("来源登记表为旧 5 列格式，运行 card.py upgrade 迁移（补「情报ID」列）")
    cache = {}
    for c in src_rows(t):
        sn = c[0]
        if len(c) < 6:
            continue
        iid, url = c[1], c[4]
        if not iid or iid in ("—", "-"):
            continue
        if iid not in cache:
            cache[iid] = intel_get(iid)
        e = cache[iid]
        if not e:
            err.append(f"来源 {sn} 引用的情报 {iid} 不在情报库")
            continue
        if e["status"] not in INTEL_OK:
            err.append(f"来源 {sn} 引用的情报 {iid} 状态为「{e['status']}」，只有 已入库/已引用 可作依据")
        elif e["status"] == "已入库":
            warn.append(f"情报 {iid} 已被 {sn} 引用但状态仍是 已入库（应由 src --intel 自动置 已引用）")
        if e["url"] != url:
            warn.append(f"来源 {sn} 的 URL 与情报 {iid} 的原文 URL 不一致")
    for e in err:
        print("[error]", e)
    for w_ in warn:
        print("[warn] ", w_)
    print(f"{len(err)} error / {len(warn)} warning")
    sys.exit(1 if err else 0)


def migrate_sources(t):
    """把来源登记表迁到 6 列（加「情报ID」）。旧行 标识|信源|URL|日期|摘录 → 标识|—|信源|摘录|URL|日期。"""
    lines = t.split("\n")
    try:
        i = next(k for k, line in enumerate(lines) if line.startswith("| 标识 | 信源"))
    except StopIteration:
        return t, 0
    j = i
    while j < len(lines) and lines[j].startswith("|"):
        j += 1
    rows = []
    for line in lines[i:j]:
        if line.startswith("| ---") or line.startswith("| 标识 |"):
            continue
        c = cells(line)
        if len(c) == 5:
            rows.append([c[0], "—", c[1], c[4], c[2], c[3]])
        elif len(c) >= 6:
            rows.append(c[:6])
    new = [SRC_HEADER, SRC_SEP] + ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines[:i] + new + lines[j:]), len(rows)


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
    migrated = 0
    if not any(line.startswith("| 标识 | 情报ID |") for line in t.split("\n")):
        t, migrated = migrate_sources(t)
    # 模板新增的总结块（目前只有第 0 层的 A:ANALYSIS）补进卡片，占位由后续 stale → seal 填写
    tm_sums = {(m.group(1), m.group(2)): m.group(0) for m in SUM_RE.finditer(tm)}
    card_sums = {(m.group(1), m.group(2)) for m in SUM_RE.finditer(t)}
    added_sums = 0
    for key in [k for k in tm_sums if k not in card_sums]:
        anchor = next((m for m in SUM_RE.finditer(t) if (m.group(1), m.group(2)) == ("K", "TOP")), None) \
            or next((m for m in SUM_RE.finditer(t) if (m.group(1), m.group(2)) == ("T", "TOP")), None)
        if not anchor:
            print("跳过总结块（无法定位第 0 层）", "%s:%s" % key)
            continue
        t = t[:anchor.end()] + "\n\n" + tm_sums[key] + t[anchor.end():]
        added_sums += 1
    t = fm_set(t, "template_version", fm_get(tm, "template_version"))
    save(a.card, sync(t))
    print(f"补入 {added} 个字段块" + (f"、{added_sums} 个总结块" if added_sums else ""))
    if added_sums:
        print("新总结块为占位：card.py stale <卡> 取材料 → 写入 → card.py seal <卡> A:ANALYSIS")
    if migrated:
        print(f"来源登记表迁移 {migrated} 行（补「情报ID」列）")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("init"); x.add_argument("company"); x.add_argument("--out"); x.set_defaults(fn=cmd_init)
    x = s.add_parser("set"); x.add_argument("card"); x.add_argument("fid")
    for k in ("value", "src", "conf", "status", "note"):
        x.add_argument("--" + k)
    x.add_argument("--by", default="agent"); x.set_defaults(fn=cmd_set)
    x = s.add_parser("src"); x.add_argument("card")
    x.add_argument("--id", help="信源表 id（情报/API 来源，如 qcc / cninfo-api / 新浪财经）")
    x.add_argument("--url", help="具体页面 URL（含查询词）；--intel 模式由情报自动填")
    x.add_argument("--intel", help="引用一条已审核情报（已入库/已引用），自动填 title/URL/信源")
    x.add_argument("--date"); x.add_argument("--excerpt", help="标题/摘录列（非情报来源时写坐标或接口）")
    x.add_argument("--by", default="agent", help="复核人（写入情报的 reviewer）")
    x.set_defaults(fn=cmd_src)
    x = s.add_parser("candidates"); x.add_argument("card"); x.add_argument("fid")
    x.set_defaults(fn=cmd_candidates)
    for n, fn in (("sync", cmd_sync), ("check", cmd_check), ("upgrade", cmd_upgrade)):
        x = s.add_parser(n); x.add_argument("card"); x.set_defaults(fn=fn)
    x = s.add_parser("gaps", help="列待采字段及其主/备信源（T0 工作清单）"); x.add_argument("card")
    x.add_argument("--avail", help="只看某些可得性，如 SW"); x.add_argument("--strict", action="store_true",
                   help="仍有待采字段时退出码 1（T0 验收用）"); x.set_defaults(fn=cmd_gaps)
    x = s.add_parser("stale"); x.add_argument("card"); x.add_argument("--brief", action="store_true"); x.set_defaults(fn=cmd_stale)
    x = s.add_parser("seal"); x.add_argument("card"); x.add_argument("keys", nargs="+"); x.add_argument("--text"); x.set_defaults(fn=cmd_seal)
    a = p.parse_args()
    card = getattr(a, "card", None)
    if card and os.path.exists(card):          # 同一张卡串行写：多个采集进程并发 set/src 会互相覆盖
        import fcntl
        with open(card + ".lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                a.fn(a)
            finally:
                try:
                    os.remove(card + ".lock")
                except OSError:
                    pass
        return
    a.fn(a)


if __name__ == "__main__":
    main()
