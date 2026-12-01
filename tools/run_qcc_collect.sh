#!/usr/bin/env bash
# 企查查采集（CLI 主路径）批量执行器，可直接接 cron。
#
# 用法
#   ./tools/run_qcc_collect.sh                      # 友商清单里的全部企业
#   ./tools/run_qcc_collect.sh "北京容联易通信息技术有限公司" [更多全称…]
#   ./tools/run_qcc_collect.sh -- --fields 企业全称,成立时间
#
# 说明
#   - 凭证只从 config/.env 读，本脚本不打印、不导出。
#   - 退出码：0 全部成功；1 有企业采集失败（明细见日志）。
#   - 日志：process/qcc/_logs/YYYYMMDD-HHMMSS.log
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

# cron 的 PATH 通常很短，补上 npm 全局 bin
export PATH="$HOME/.npm-global/bin:$PATH"

EXTRA=()
COMPANIES=()
while [ $# -gt 0 ]; do
  case "$1" in
    --) shift; EXTRA=("$@"); break ;;
    *) COMPANIES+=("$1"); shift ;;
  esac
done

if [ ! -f config/.env ]; then
  echo "缺少 config/.env：cp config/.env.example config/.env 并填入 QCC_API_KEY" >&2
  exit 1
fi

if [ ${#COMPANIES[@]} -eq 0 ]; then
  while IFS= read -r name; do
    [ -n "$name" ] && COMPANIES+=("$name")
  done < <(python3 - <<'PY'
import io, yaml
doc = yaml.safe_load(io.open("config/友商清单.yaml", encoding="utf-8").read()) or {}
for row in doc.get("companies") or []:
    if row.get("full"):
        print(row["full"])
PY
)
fi

if [ ${#COMPANIES[@]} -eq 0 ]; then
  echo "没有待采集企业（config/友商清单.yaml 为空）" >&2
  exit 1
fi

mkdir -p process/qcc/_logs
LOG="process/qcc/_logs/$(date +%Y%m%d-%H%M%S).log"
fail=0

{
  echo "== 企查查采集 $(date '+%Y-%m-%d %H:%M:%S') =="
  echo "企业数：${#COMPANIES[@]}；附加参数：${EXTRA[*]:-无}"
} | tee "$LOG"

for company in "${COMPANIES[@]}"; do
  echo "--- $company" | tee -a "$LOG"
  if python3 tools/qcc.py collect --company "$company" "${EXTRA[@]}" 2>&1 | tee -a "$LOG"; then
    :
  else
    fail=$((fail + 1))
    echo "!! 采集失败：$company" | tee -a "$LOG"
  fi
done

echo "== 完成：成功 $(( ${#COMPANIES[@]} - fail ))/${#COMPANIES[@]}；日志 $LOG" | tee -a "$LOG"
[ "$fail" -eq 0 ] || exit 1
