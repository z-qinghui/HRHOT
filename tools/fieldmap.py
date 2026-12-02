#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""字段名 ↔ 卡片字段 ID 的统一解析（采集脚本共用）。

字段表经 config/字段口径.yaml 合并后，旧字段名成为别名（aliases）。采集脚本（qcc.py / cninfo.py 等）
仍可按旧名产出数据：这里把旧名解析到现字段，并把落到同一字段的多条数据合并成一个值，
避免「后写覆盖先写」。
"""
import io
import os
import re

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIELD_FILE = os.path.join(ROOT, "config", "竞对信息采集字段.yaml")
_HEAD_RE = re.compile(r"^####\s+`([\w-]+)`\s+(.*?)\s+·\s+`")


def load_fields():
    with io.open(FIELD_FILE, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def alias_map():
    """{旧字段名: 现字段名}。"""
    return dict(load_fields().get("aliases") or {})


def moved_to_analysis():
    return set(load_fields().get("moved_to_analysis") or [])


def field_records():
    """[(字段ID, 记录, 维度名, 分组名)]，顺序同字段表。"""
    out = []
    for c in load_fields().get("categories") or []:
        for g in c.get("groups") or []:
            for f in g.get("fields") or []:
                out.append((f["id"], f, c["name"], g["name"]))
    return out


def card_index(card_path):
    """卡片正文 {字段名: 字段ID}，并把别名（被合并的旧名）一并指向现字段 ID。"""
    index = {}
    if not os.path.exists(card_path):
        return index
    with io.open(card_path, encoding="utf-8") as fh:
        for line in fh:
            m = _HEAD_RE.match(line.strip())
            if m:
                index[m.group(2)] = m.group(1)
    for old, new in alias_map().items():
        if new in index:
            index.setdefault(old, index[new])
    return index


def merge_rows(rows, index):
    """rows: [dict(field, value, conf, …)] → 按字段 ID 合并。
    同一字段 ID 只有一条时原样返回；多条时值拼成「【原字段名】值；…」（相同值去重），
    置信度取最低，其余键取第一条。返回 ([合并后的 dict（带 fid、parts）], [无对应字段的字段名])。"""
    groups, order, missing = {}, [], []
    for r in rows:
        fid = index.get(r["field"])
        if not fid:
            missing.append(r["field"])
            continue
        if fid not in groups:
            groups[fid] = []
            order.append(fid)
        groups[fid].append(r)
    out = []
    for fid in order:
        rs = groups[fid]
        first = dict(rs[0])
        first["fid"] = fid
        first["parts"] = rs
        if len(rs) > 1:
            seen, parts = set(), []
            for r in rs:
                v = str(r["value"]).strip()
                if v and v not in seen:
                    seen.add(v)
                    parts.append((r["field"], v))
            first["value"] = parts[0][1] if len(parts) == 1 else "；".join("【%s】%s" % p for p in parts)
            confs = [int(r["conf"]) for r in rs if str(r.get("conf") or "").isdigit()]
            if confs:
                first["conf"] = min(confs)
        out.append(first)
    return out, missing


_FIELD_RE = re.compile(r"<!-- field:([\w-]+) -->(.*?)<!-- /field -->", re.S)


def may_write(card_text, fid, source_id, spec=None):
    """多个采集脚本可能落到同一字段（如 知识产权与专利：巨潮 + 企查查）。写入前判定，避免互相覆盖：
    字段为空/不适用 → 可写；现值只来自本信源 → 可写（刷新）；否则只有「字段口径第一主信源」可覆盖。
    返回 (可写?, 原因)。"""
    m = next((x for x in _FIELD_RE.finditer(card_text) if x.group(1) == fid), None)
    if not m:
        return False, "卡片无此字段"
    rows = [line for line in m.group(2).split("\n") if line.startswith("|")]
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", rows[2].strip().strip("|"))] if len(rows) >= 3 else []
    if len(cells) < 4 or cells[3].startswith("⬜") or cells[3].startswith("➖") or "{{" in cells[0]:
        return True, "空"
    reg = {}
    for line in card_text.split("\n"):
        mm = re.match(r"^\|\s*\[(S\d+)\]\s*\|[^|]*\|\s*([^|]+?)\s*\|", line)
        if mm:
            reg[mm.group(1)] = mm.group(2)
    owners = {reg.get(s) for s in re.findall(r"S\d+", cells[1])}
    if owners <= {source_id}:
        return True, "本信源刷新"
    if spec is None:
        spec = next((f for i, f, _, _ in field_records() if i == fid), {})
    first = ((spec.get("primary") or [""])[0]).split(":")[0]
    api_only = owners <= {"qcc", "cninfo-api"}
    if first == source_id and api_only:
        return True, "第一主信源覆盖"
    if not api_only:
        return False, "现值含情报/网页来源（%s），API 不自动覆盖，需人工合并" % "、".join(sorted(o for o in owners if o))
    return False, "已由 %s 填充（第一主信源是 %s）" % ("、".join(sorted(o for o in owners if o)), first or "—")
