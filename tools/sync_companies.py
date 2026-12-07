#!/usr/bin/env python3
"""把 config/友商清单.yaml 增量同步到飞书在线表格《友商企业清单》。

同步语义（只增不删）：
  - 本地有、云端无  -> 追加新行
  - 两边都有、字段有变化 -> 整行覆盖写回该行
  - 两边都有、字段一致 -> 跳过
  - 云端有、本地无  -> 只告警（企业从清单移除需人工确认，脚本不删行）

用法：
  python3 tools/sync_companies.py --check     # 只看差异，不写飞书
  python3 tools/sync_companies.py             # 执行同步并回读校验
  python3 tools/sync_companies.py --json      # 机器可读输出

依赖：lark-cli（@larksuite/cli），且已完成 user 身份授权。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "config" / "友商清单.yaml"
DEFAULT_URL = "https://weikezhijia.feishu.cn/wiki/Z8mVwK0QMiaKBjkJuTgcg9k2njf"
DEFAULT_SHEET = "Sheet1"

# 列顺序即飞书表 A..K 的物理列序，不可随意调整
COLUMNS = [
    ("简称", lambda c: c.get("short") or ""),
    ("全称", lambda c: c.get("full") or ""),
    ("曾用名/关联主体", lambda c: "、".join(c.get("aliases") or [])),
    ("品牌", lambda c: c.get("brand") or ""),
    ("是否A股上市", lambda c: "是" if c.get("listed") else "否"),
    ("股票代码", lambda c: c.get("stock") or ""),
    ("集团上市主体说明", lambda c: c.get("group_listing") or ""),
    ("集团口径(美/港)", lambda c: "是" if c.get("group_scope") else ""),
    ("跳过巨潮cid", lambda c: "是" if c.get("skip_cid") else ""),
    ("主体口径标注", lambda c: c.get("scope_tag") or ""),
    ("主体口径说明", lambda c: c.get("entity_note") or ""),
]
HEADER = [name for name, _ in COLUMNS]
NCOLS = len(COLUMNS)
LAST_COL = chr(ord("A") + NCOLS - 1)  # K


class SyncError(RuntimeError):
    pass


def find_lark_cli() -> str:
    exe = shutil.which("lark-cli")
    if exe:
        return exe
    fallback = Path.home() / ".npm-global" / "bin" / "lark-cli"
    if fallback.exists():
        return str(fallback)
    raise SyncError("未找到 lark-cli，请先 npm i -g @larksuite/cli")


def lark(args: list[str], stdin_text: str | None = None) -> dict:
    proc = subprocess.run(
        [find_lark_cli(), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
    )
    out = (proc.stdout or "").strip()
    if not out:
        raise SyncError(f"lark-cli 无输出（exit={proc.returncode}）：{(proc.stderr or '')[:300]}")
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        raise SyncError(f"lark-cli 输出非 JSON（exit={proc.returncode}）：{out[:300]}")
    if not payload.get("ok"):
        raise SyncError(f"lark-cli 调用失败：{json.dumps(payload.get('error', payload), ensure_ascii=False)[:400]}")
    return payload["data"]


def load_local(config_path: Path) -> list[dict]:
    if not config_path.exists():
        raise SyncError(f"配置文件不存在：{config_path}")
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    companies = data.get("companies") or []
    if not companies:
        raise SyncError(f"{config_path} 中没有 companies 条目")
    seen, dup = set(), []
    for c in companies:
        short = (c.get("short") or "").strip()
        if not short:
            raise SyncError("存在缺少 short 的企业条目")
        if short in seen:
            dup.append(short)
        seen.add(short)
    if dup:
        raise SyncError(f"友商清单 short 重复：{dup}（简称是同步主键，必须唯一）")
    return companies


def local_rows(companies: list[dict]) -> list[list[str]]:
    return [[str(getter(c) or "").strip() for _, getter in COLUMNS] for c in companies]


def fetch_cloud(url: str, sheet: str, max_row: int = 500) -> list[list[str]]:
    data = lark([
        "sheets", "+csv-get", "--url", url, "--sheet-name", sheet,
        "--range", f"A1:{LAST_COL}{max_row}",
    ])
    text = data.get("annotated_csv") or ""
    # annotated_csv 每个逻辑行带 "[row=N] " 前缀，先剥掉再整体按 CSV 解析
    stripped = "\n".join(re.sub(r"^\[row=\d+\]\s?", "", ln) for ln in text.split("\n"))
    rows = list(csv.reader(io.StringIO(stripped)))
    # 去掉尾部与中间的空行
    return [r for r in rows if any((x or "").strip() for x in r)]


def normalize(rows: list[list[str]]) -> list[list[str]]:
    out = []
    for r in rows:
        r = [str(x or "").strip() for x in r]
        r = (r + [""] * NCOLS)[:NCOLS]
        out.append(r)
    return out


def diff(local: list[list[str]], cloud: list[list[str]]):
    header_ok = bool(cloud) and [x.strip() for x in cloud[0][:NCOLS]] == HEADER
    body = normalize(cloud[1:]) if cloud else []
    cloud_by_short = {r[0]: r for r in body if r[0]}
    local_by_short = {r[0]: r for r in local}

    added = [r for r in local if r[0] not in cloud_by_short]
    updated = []
    for r in local:
        cur = cloud_by_short.get(r[0])
        if cur is None:
            continue
        changed = [(COLUMNS[i][0], cur[i], r[i]) for i in range(NCOLS) if cur[i] != r[i]]
        if changed:
            updated.append({"row": r, "cells": changed})
    updated_shorts = {u["row"][0] for u in updated}
    unchanged = [r[0] for r in local if r[0] in cloud_by_short and r[0] not in updated_shorts]
    unchanged = [s for s in unchanged if s in {r[0] for r in local}]
    extra = [r[0] for r in body if r[0] and r[0] not in local_by_short]
    return header_ok, body, added, updated, unchanged, extra


def blank_rows_in_body(body: list[list[str]]) -> int:
    """云端数据块中有多少行是空的（用于定位追加位置）。"""
    for i in range(len(body) - 1, -1, -1):
        if any(body[i]):
            return i + 1
    return 0


def apply(url: str, sheet: str, body: list[list[str]], added, updated) -> list[dict]:
    writes = []
    # 变化行：整行覆盖（11 列，空串即清空该格）
    first_data_row = 2
    for item in updated:
        short = item["row"][0]
        idx = next(i for i, r in enumerate(body) if r[0] == short)
        r = first_data_row + idx
        writes.append({
            "sheet_name": sheet,
            "range": f"A{r}:{LAST_COL}{r}",
            "cells": [[{"value": v} for v in item["row"]]],
        })
    # 新增行：接在最后一条非空记录之后
    if added:
        start = first_data_row + blank_rows_in_body(body)
        for offset, row in enumerate(added):
            r = start + offset
            writes.append({
                "sheet_name": sheet,
                "range": f"A{r}:{LAST_COL}{r}",
                "cells": [[{"value": v} for v in row]],
            })
    if not writes:
        return []
    if len(writes) > 100:
        raise SyncError(f"单批写入项 {len(writes)} 超过 100，请分批执行")
    data = lark(
        ["sheets", "+cells-set", "--url", url, "--writes", "-"],
        stdin_text=json.dumps(writes, ensure_ascii=False),
    )
    return writes


def main() -> int:
    ap = argparse.ArgumentParser(description="友商清单 -> 飞书在线表格 增量同步")
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="本地友商清单 YAML 路径")
    ap.add_argument("--url", default=DEFAULT_URL, help="飞书表格 URL（wiki 或 sheets）")
    ap.add_argument("--sheet", default=DEFAULT_SHEET, help="子表名")
    ap.add_argument("--check", action="store_true", help="只看差异，不写飞书")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    try:
        companies = load_local(Path(args.config))
        local = local_rows(companies)
        cloud = fetch_cloud(args.url, args.sheet)
        header_ok, body, added, updated, unchanged, extra = diff(local, cloud)
        if not header_ok:
            raise SyncError(
                f"飞书表头与预期不一致（预期 {HEADER}），请先人工核对，脚本不覆盖表头")
        writes = []
        if not args.check and (added or updated):
            writes = apply(args.url, args.sheet, body, added, updated)
            # 回读校验
            header_ok2, body2, added2, updated2, _, extra2 = diff(
                local, fetch_cloud(args.url, args.sheet))
            if not header_ok2 or added2 or updated2:
                raise SyncError(
                    f"写入后回读仍有差异：新增 {len(added2)} 行、待更新 {len(updated2)} 行，请人工检查")
            extra = extra2
        result = {
            "ok": True,
            "mode": "check" if args.check else "apply",
            "config": str(args.config),
            "url": args.url,
            "sheet": args.sheet,
            "local_companies": len(local),
            "cloud_companies": len(body),
            "added": [r[0] for r in added],
            "updated": [{"company": u["row"][0],
                         "fields": [f for f, _, _ in u["cells"]],
                         "changes": [{"field": f, "before": b, "after": a} for f, b, a in u["cells"]]}
                        for u in updated],
            "unchanged": unchanged,
            "cloud_only": extra,
            "written_rows": len(writes),
        }
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(f"模式：{'仅检查（未写入）' if args.check else '已同步'}")
            print(f"本地 {len(local)} 家 / 云端 {len(body)} 家")
            print(f"新增：{len(added)} {[r[0] for r in added]}")
            print(f"变化：{len(updated)} {[u['row'][0] for u in updated]}")
            for u in updated:
                print(f"  - {u['row'][0]}: " + "；".join(
                    f"{f}: {b[:30]!r} -> {a[:30]!r}" for f, b, a in u["cells"]))
            print(f"未变：{len(unchanged)} {unchanged}")
            if extra:
                print(f"⚠️ 云端多出（本地已无，未删除）：{extra}")
            if writes:
                print(f"已写入 {len(writes)} 行，回读校验通过")
            elif args.check:
                print("无差异，无需写入")
        return 0
    except SyncError as e:
        msg = str(e)
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"ERROR: {msg}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
