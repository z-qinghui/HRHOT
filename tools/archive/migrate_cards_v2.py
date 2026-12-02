#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""一次性迁移（2026-12-02）：把 213 字段旧卡迁到 165 字段新模板。已执行，留档备查，勿重跑。

做法：以新模板为骨架重建卡片，保留 front matter 的 card_id/created/created_seal、来源登记表、更新记录；
字段值按「旧字段名 → 新字段名」（字段表 aliases）搬运；多个旧字段并入同一新字段时拼成
「【旧字段名】值；…」（相同值去重）、来源取并集、置信度取最低、核验日期取最新。
被移到分析项的旧字段若有值，打印出来由人工写进分组总结。
用法：python3 tools/archive/migrate_cards_v2.py <旧卡路径> <简称>
"""
import os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import card as C
import fieldmap

old_path, short = sys.argv[1], sys.argv[2]
old = C.load(old_path)
tm = C.load(C.TEMPLATE)
alias = fieldmap.alias_map()
moved = fieldmap.moved_to_analysis()
meta = C.company_meta(short)
listed = bool(meta.get("listed"))
today = C.today()

t = tm
for k, v in {"card_id": C.fm_get(old, "card_id"), "company": meta.get("full") or C.fm_get(old, "company"),
             "created": C.fm_get(old, "created"), "updated": today,
             "entity": meta.get("full") or "", "listed": "是" if listed else "否",
             "scope_tag": meta.get("scope_tag") or "", "entity_line": C.entity_line(meta)}.items():
    t = t.replace("{{" + k + "}}", v)
t = C.fm_set(t, "created_seal", C.fm_get(old, "created_seal"))

# 来源登记表、更新记录原样搬
def section(text, end):
    lines = text.split("\n")
    j = lines.index(end)
    i = j
    while i > 0 and lines[i - 1].startswith("|") and not lines[i - 1].startswith("| ---"):
        i -= 1
    return "\n".join(lines[i:j])
src_rows = section(old, "<!-- sources:end -->")
log_rows = section(old, "<!-- log:end -->")

old_fields = C.fields(old)
new_index = {f["name"]: f["id"] for f in C.fields(t)}
id_map, groups = {}, {}
for f in old_fields:
    if f["name"] in moved:
        if C.filled(f):
            print("⚠ 已移到分析项、需人工写进分组总结：%s %s = %s" % (f["id"], f["name"], f["value"][:80]))
        continue
    new = alias.get(f["name"], f["name"])
    fid = new_index.get(new)
    if not fid:
        print("⚠ 新模板无对应字段：", f["name"]); continue
    id_map[f["id"]] = fid
    if C.filled(f) or f["status"].startswith("➖"):
        groups.setdefault(fid, []).append(f)

reg_src = {c[0].strip("[]"): c[2] for c in C.src_rows(old) if len(c) >= 6}
tag = meta.get("scope_tag") or ""
moved_n = 0
def fix(m):
    global moved_n
    fid, body = m.group(1), m.group(2)
    fs = [f for f in groups.get(fid, []) if C.filled(f)]
    if not fs:
        return m.group(0)
    seen, parts = set(), []
    for f in fs:
        if f["value"] and f["value"] not in seen:
            seen.add(f["value"]); parts.append((f["name"], f["value"]))
    val = parts[0][1] if len(parts) == 1 else "；".join("【%s】%s" % p for p in parts)
    srcs = list(dict.fromkeys(s for f in fs for s in re.findall(r"S\d+", f["src"])))
    confs = [int(f["conf"]) for f in fs if f["conf"].isdigit()]
    conf = str(min(confs)) if confs else ""
    if tag and "〔%s〕" % tag not in val and any(reg_src.get(s) in C.ENTITY_SRC for s in srcs):
        val += "〔%s〕" % tag
    if conf in ("1", "2") and not val.startswith(C.LOW):
        val = C.LOW + val
    st = "✅ 已验证" if all(f["status"].startswith("✅") for f in fs) and srcs else "🟨 已采未验"
    date = max(f["date"] for f in fs if f["date"]) if any(f["date"] for f in fs) else today
    row = "| %s | %s | %s | %s | %s |" % (val, "".join("[%s]" % s for s in srcs), conf, st, date)
    body = re.sub(r"(\| --- \|[^\n]*\n)\|[^\n]*", lambda _: _.group(1) + row, body, count=1)
    moved_n += 1
    return "<!-- field:%s -->%s<!-- /field -->" % (fid, body)
t = C.FIELD_RE.sub(fix, t)
t, n_na = C.preset_na(t, listed, today)

# 总结：非占位的原样搬（旧卡目前均为占位）
old_sums = {(m.group(1), m.group(2)): m for m in C.SUM_RE.finditer(old)}
def fix_sum(m):
    o = old_sums.get((m.group(1), m.group(2)))
    if o and "{{" not in o.group(4):
        print("搬运已写总结（依据已变，需复核重封）：%s:%s" % (m.group(1), m.group(2)))
        return "<!-- summary:%s:%s -->\n%s<!-- /summary -->" % (m.group(1), m.group(2), C.MARK_RE.sub("", o.group(4)))
    return m.group(0)
t = C.SUM_RE.sub(fix_sum, t)

log_rows = re.sub(r"\| (C\d-G\d-F\d+) \|", lambda m: "| %s |" % id_map.get(m.group(1), m.group(1) + "（旧）"), log_rows)
log_rows += ("\n" if log_rows else "") + "| %s | — | 字段表 213→165 合并迁移（旧字段 ID 已换算成新 ID） | agent |" % today
t = t.replace("<!-- sources:end -->", (src_rows + "\n" if src_rows else "") + "<!-- sources:end -->")
t = t.replace("<!-- log:end -->", log_rows + "\n<!-- log:end -->")
C.save(old_path, C.sync(t))
print("迁移完成 %s：搬运 %d 个字段（旧已填 %d）、预置不适用 %d" % (
    short, moved_n, sum(1 for f in old_fields if C.filled(f)), n_na))
