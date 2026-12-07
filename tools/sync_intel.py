#!/usr/bin/env python3
"""把 output/情报库 的情报条目增量同步到飞书多维表格《HR友商情报库》。

同步语义（只增不删）：
  - 本地有、云端无            -> 新建记录
  - 两边都有、字段有变化      -> 只更新有差异的字段
  - 两边都有、字段一致        -> 跳过
  - 云端有、本地无            -> 只告警（删除需人工确认，脚本不删记录）

主键：情报编号（= 情报库 yaml 的 id）。状态口径默认「待复核 + 已引用」，可用 --status 改。

用法：
  python3 tools/sync_intel.py --check     # 只看差异，不写飞书
  python3 tools/sync_intel.py             # 执行同步并回读校验
  python3 tools/sync_intel.py --json      # 机器可读输出
  python3 tools/sync_intel.py --status 待复核          # 只同步待复核
  python3 tools/sync_intel.py --status 待复核,已入库,已引用

依赖：lark-cli（@larksuite/cli），且已完成 user 身份授权。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DIR = REPO_ROOT / "output" / "情报库"
DEFAULT_BASE = "LzzrbbnqPaP43TsW7TmcYRypnAb"
DEFAULT_TABLE = "tblAILv4xeTNMNa3"
DEFAULT_STATUS = "待复核,已引用"
ALL_STATUS = {"待复核", "已入库", "已引用", "已驳回"}
KEY_FIELD = "情报编号"
CST = timezone(timedelta(hours=8))

# 飞书表字段顺序（仅用于报告可读性，写入按字段名）
FIELDS = [
    "情报编号",
    "情报标题",
    "摘要",
    "原文链接",
    "发布日期",
    "采集时间",
    "来源",
    "提及企业",
    "提及字段",
    "主题",
    "标签",
    "状态",
    "复核意见",
]
DATETIME_FIELDS = {"发布日期", "采集时间"}


class SyncError(RuntimeError):
    pass


# ---------------------------------------------------------------- lark-cli
def find_lark_cli() -> str:
    exe = shutil.which("lark-cli")
    if exe:
        return exe
    fallback = Path.home() / ".npm-global" / "bin" / "lark-cli"
    if fallback.exists():
        return str(fallback)
    raise SyncError("未找到 lark-cli，请先 npm i -g @larksuite/cli")


def run_cli(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([find_lark_cli(), *args], capture_output=True, text=True)


def lark(args: list[str]) -> dict:
    proc = run_cli(args)
    out = (proc.stdout or "").strip()
    if not out:
        raise SyncError(f"lark-cli 无输出（exit={proc.returncode}）：{(proc.stderr or '')[:300]}")
    try:
        payload = json.loads(out)
    except json.JSONDecodeError:
        raise SyncError(f"lark-cli 输出非 JSON（exit={proc.returncode}）：{out[:300]}")
    if not payload.get("ok"):
        detail = payload.get("error", payload)
        if isinstance(detail, dict) and "record_file" in detail:
            detail = detail.get("error") or "record-list 返回 manifest 而非结果"
        raise SyncError(f"lark-cli 调用失败：{json.dumps(detail, ensure_ascii=False)[:400]}")
    return payload["data"]


# ---------------------------------------------------------------- 本地情报库
def join_list(value) -> str:
    if not value:
        return ""
    if isinstance(value, str):
        return value.strip()
    return ", ".join(str(v).strip() for v in value if str(v).strip())


def load_local(lib_dir: Path, statuses: set[str]) -> tuple[dict[str, dict], dict[str, dict]]:
    """返回 (要同步的条目, 被状态过滤掉的条目)，键为情报编号。"""
    if not lib_dir.exists():
        raise SyncError(f"情报库目录不存在：{lib_dir}")
    selected: dict[str, dict] = {}
    filtered: dict[str, dict] = {}
    for path in sorted(lib_dir.glob("*/*/*.yaml")):
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        except yaml.YAMLError as exc:
            raise SyncError(f"YAML 解析失败：{path}：{exc}") from exc
        intel_id = str(data.get("id") or "").strip()
        if not intel_id:
            raise SyncError(f"条目缺少 id：{path}")
        title = str(data.get("title") or "").strip()
        if not title:
            raise SyncError(f"条目缺少 title：{path}")
        status = str(data.get("status") or "").strip()
        if status not in ALL_STATUS:
            raise SyncError(f"未知状态「{status}」：{path}")
        if intel_id in selected or intel_id in filtered:
            raise SyncError(f"情报编号重复：{intel_id}（{path}）")
        record = {
            "情报编号": intel_id,
            "情报标题": title,
            "摘要": str(data.get("summary") or "").strip(),
            "原文链接": str(data.get("url") or "").strip(),
            "发布日期": str(data.get("published") or "").strip(),
            "采集时间": str(data.get("collected") or "").strip(),
            "来源": str(data.get("source") or "").strip(),
            "提及企业": join_list(data.get("companies")),
            "提及字段": join_list(data.get("fields")),
            "主题": join_list(data.get("topics")),
            "标签": join_list(data.get("tags")),
            "状态": status,
            "复核意见": str(data.get("review_note") or "").strip(),
            "_path": str(path),
        }
        if not record["原文链接"]:
            raise SyncError(f"条目缺少 url：{path}")
        if not record["采集时间"]:
            raise SyncError(f"条目缺少 collected：{path}")
        if status in statuses:
            selected[intel_id] = record
        else:
            filtered[intel_id] = record
    if not selected and not filtered:
        raise SyncError(f"情报库为空：{lib_dir}")
    return selected, filtered


# ---------------------------------------------------------------- 值归一化
_URL_MD = re.compile(r"^\[(.*?)\]\((.*?)\)$")
_OFFSET = re.compile(r"[+-]\d{2}:\d{2}$")


def norm_url(value) -> str:
    text = str(value or "").strip()
    match = _URL_MD.match(text)
    return (match.group(2) if match else text).strip()


def parse_dt(value) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise SyncError("日期为空")
    text = _OFFSET.sub("", text.replace("Z", "")).replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise SyncError(f"无法解析日期：{value}")


def read_dt(value) -> str:
    """record-list 返回的 ISO 串即本地时间（带 +08:00），按「年月日 时分」比较。"""
    return parse_dt(value).strftime("%Y-%m-%d %H:%M")


def write_dt(value) -> str:
    return parse_dt(value).strftime("%Y-%m-%d %H:%M:%S")


def write_value(field: str, value):
    if field in DATETIME_FIELDS:
        return write_dt(value) if str(value or "").strip() else None
    if field == "状态":
        return [value] if value else None
    return str(value or "").strip() or None


def same_value(field: str, desired, actual) -> bool:
    if field in DATETIME_FIELDS:
        if not str(desired or "").strip():
            return not str(actual or "").strip()
        if not str(actual or "").strip():
            return False
        return read_dt(actual) == parse_dt(desired).strftime("%Y-%m-%d %H:%M")
    if field == "原文链接":
        # url 样式的文本字段由平台存成 [url](url)，比较时先剥成裸 URL
        return norm_url(actual) == norm_url(desired)
    if field == "状态":
        got = actual if isinstance(actual, list) else ([actual] if actual else [])
        return [desired] == got
    return str(actual or "").strip() == str(desired or "").strip()


# ---------------------------------------------------------------- 云端
def fetch_cloud(base_token: str, table_id: str, tmpdir: Path) -> dict[str, dict]:
    """回读全表，返回 {情报编号: record}；无编号的记录单独忽略。"""
    records: dict[str, dict] = {}
    offset = 0
    limit = 500
    while True:
        out_path = tmpdir / f"rec_{offset}.ndjson"
        proc = run_cli(
            [
                "base",
                "+record-list",
                "--base-token",
                base_token,
                "--table-id",
                table_id,
                "--limit",
                str(limit),
                "--offset",
                str(offset),
                "--format",
                "ndjson",
                "--output",
                str(out_path),
                "--overwrite",
                "--as",
                "user",
            ]
        )
        if proc.returncode != 0:
            raise SyncError(f"record-list 失败（exit={proc.returncode}）：{(proc.stderr or proc.stdout)[:300]}")
        if not out_path.exists():
            raise SyncError("record-list 未产出 ndjson 文件")
        rows = [json.loads(line) for line in out_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        for row in rows:
            key = str(row.get(KEY_FIELD) or "").strip()
            if key:
                if key in records:
                    raise SyncError(f"云端情报编号重复：{key}")
                records[key] = row
        if len(rows) < limit:
            break
        offset += limit
    return records


def diff(local: dict[str, dict], cloud: dict[str, dict]):
    added, updated, unchanged = [], [], []
    for intel_id, want in local.items():
        have = cloud.get(intel_id)
        if have is None:
            added.append(intel_id)
            continue
        changed = {
            field: write_value(field, want[field])
            for field in FIELDS
            if not same_value(field, want[field], have.get(field))
        }
        if changed:
            updated.append((intel_id, have["record_id"], changed))
        else:
            unchanged.append(intel_id)
    extra = sorted(set(cloud) - set(local))
    return added, updated, unchanged, extra


def apply(base_token: str, table_id: str, local: dict[str, dict], added, updated) -> None:
    if added:
        payload = {"create_records": [{field: write_value(field, local[i][field]) for field in FIELDS} for i in added]}
        for start in range(0, len(payload["create_records"]), 100):
            chunk = {"create_records": payload["create_records"][start : start + 100]}
            lark(
                [
                    "base",
                    "+record-batch-create",
                    "--base-token",
                    base_token,
                    "--table-id",
                    table_id,
                    "--json",
                    json.dumps(chunk, ensure_ascii=False),
                    "--as",
                    "user",
                ]
            )
    if updated:
        mapping = {record_id: changes for _intel_id, record_id, changes in updated}
        lark(
            [
                "base",
                "+record-batch-update",
                "--base-token",
                base_token,
                "--table-id",
                table_id,
                "--json",
                json.dumps({"update_records": mapping}, ensure_ascii=False),
                "--as",
                "user",
            ]
        )


def verify(base_token: str, table_id: str, local: dict[str, dict], added, updated, tmpdir: Path) -> None:
    cloud = fetch_cloud(base_token, table_id, tmpdir)
    problems: list[str] = []
    for intel_id in added:
        if intel_id not in cloud:
            problems.append(f"{intel_id} 未创建成功")
    for intel_id in [i for i in local if i in set(added)]:
        row = cloud.get(intel_id)
        if row is None:
            continue
        for field in FIELDS:
            if not same_value(field, local[intel_id][field], row.get(field)):
                problems.append(f"{intel_id} 字段「{field}」回读不一致")
    for intel_id, _record_id, _changes in updated:
        row = cloud.get(intel_id)
        if row is None:
            problems.append(f"{intel_id} 更新后记录消失")
            continue
        for field in FIELDS:
            if not same_value(field, local[intel_id][field], row.get(field)):
                problems.append(f"{intel_id} 字段「{field}」回读不一致")
    if problems:
        raise SyncError("写入后回读仍有差异：" + "；".join(problems[:10]))


# ---------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser(description="情报库 yaml -> 飞书多维表格增量同步")
    ap.add_argument("--dir", default=str(DEFAULT_DIR), help="情报库根目录（默认 output/情报库）")
    ap.add_argument("--base-token", default=DEFAULT_BASE, help="多维表格 base token")
    ap.add_argument("--table-id", default=DEFAULT_TABLE, help="数据表 table id")
    ap.add_argument("--status", default=DEFAULT_STATUS, help="要同步的状态，逗号分隔（默认 待复核,已引用）")
    ap.add_argument("--check", action="store_true", help="只报告差异，不写飞书")
    ap.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    args = ap.parse_args()

    statuses = {s.strip() for s in args.status.split(",") if s.strip()}
    unknown = statuses - ALL_STATUS
    if unknown:
        raise SyncError(f"未知状态：{sorted(unknown)}；可选 {sorted(ALL_STATUS)}")

    local, filtered = load_local(Path(args.dir), statuses)
    tmpdir = Path(tempfile.mkdtemp(prefix="sync_intel_"))
    try:
        cloud = fetch_cloud(args.base_token, args.table_id, tmpdir)
        added, updated, unchanged, extra = diff(local, cloud)

        result = {
            "base_token": args.base_token,
            "table_id": args.table_id,
            "statuses": sorted(statuses),
            "local": len(local),
            "cloud": len(cloud),
            "added": added,
            "updated": [{"id": i, "record_id": r, "fields": sorted(c)} for i, r, c in updated],
            "unchanged": len(unchanged),
            "cloud_only": extra,
            "filtered_by_status": sorted(filtered),
            "written": False,
        }

        if args.check:
            if args.json:
                print(json.dumps(result, ensure_ascii=False, indent=2))
            else:
                print(f"本地（状态 {'/'.join(sorted(statuses))}）：{len(local)} 条；云端：{len(cloud)} 条")
                print(f"计划：新增 {len(added)}，更新 {len(updated)}，未变 {len(unchanged)}")
                for i in added:
                    print(f"  + {i}  {local[i]['情报标题'][:40]}")
                for i, _r, changes in updated:
                    print(f"  ~ {i}  字段 {', '.join(sorted(changes))}")
                if extra:
                    print(f"⚠️ 云端多出（本地已无，未删除）：{extra}")
                if filtered:
                    print(f"ℹ️ 状态不符已跳过（云端有记录也不动）：{len(filtered)} 条 → {sorted(filtered)[:5]}")
                print("（--check 模式，未写入飞书）")
            return 0

        writes = bool(added or updated)
        if writes:
            apply(args.base_token, args.table_id, local, added, updated)
            verify(args.base_token, args.table_id, local, added, updated, tmpdir)
        result["written"] = writes

        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            if writes:
                print(f"已写入：新增 {len(added)} 条，更新 {len(updated)} 条，回读校验通过")
            else:
                print(f"无差异，无需写入（本地 {len(local)} 条 / 云端 {len(cloud)} 条）")
            if extra:
                print(f"⚠️ 云端多出（本地已无，未删除）：{extra}")
        return 0
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
        for leftover in list(Path.cwd().glob("tbl*_*.ndjson")) + list(Path.cwd().glob("tbl*_*.manifest.json")):
            leftover.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SyncError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        sys.exit(1)
