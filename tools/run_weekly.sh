#!/usr/bin/env bash
# 每周自动任务入口（cron 只调用本脚本）。
#
# 内容（均为无人值守、不依赖登录态、凭证长期有效的来源）
#   1. 企查查 T1 周更：python3 tools/qcc.py collect（友商清单全部企业，复用 run_qcc_collect.sh）
#   2. 官网页面指纹检测：python3 tools/site_watch.py（变了就作为「待复核」情报写入情报库）
#   3. 资讯采集（浏览器版）：python3 tools/news_watch.py（媒体搜索结果 → 过滤 → 情报库待复核）
#
# 刻意不包含
#   - 巨潮：令牌 2 小时过期且无法程序化续期，只做按需采集（见 AGENT.md §3.4）
#   - 天眼查 / BOSS / 脉脉等登录态来源：登录过期会静默产出空结果
#   - 卡片总结刷新：采集与总结解耦，人工复核后再做
#
# 用法
#   ./tools/run_weekly.sh              # 两步都跑
#   ./tools/run_weekly.sh qcc          # 只跑企查查
#   ./tools/run_weekly.sh site         # 只跑页面指纹
#   ./tools/run_weekly.sh news         # 只跑资讯采集
#
# 退出码：0 全部成功；1 任一步失败；日志 process/weekly/YYYYMMDD-HHMMSS.log
# 失败时写 process/weekly/LAST_FAILED（内容为失败步骤与日志路径），成功则删除——
# 人只需看这个文件是否存在，不用翻日志。
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

# cron 的 PATH 很短：补 npm 全局 bin（qcc）与常见位置
export PATH="$HOME/.npm-global/bin:/usr/local/bin:/usr/bin:/bin:$PATH"
export LANG="${LANG:-C.UTF-8}"

STEP="${1:-all}"
mkdir -p process/weekly
LOG="process/weekly/$(date +%Y%m%d-%H%M%S).log"
FLAG="process/weekly/LAST_FAILED"
failed=()

# 防重入：上一次还没跑完就不再启动（企查查按调用计费，重叠会重复扣费）
LOCK="process/weekly/.lock"
if [ -e "$LOCK" ] && kill -0 "$(cat "$LOCK" 2>/dev/null)" 2>/dev/null; then
  echo "上一次任务仍在运行（pid $(cat "$LOCK")），本次跳过" | tee -a "$LOG"
  exit 0
fi
echo $$ > "$LOCK"
trap 'rm -f "$LOCK"' EXIT

echo "== 每周任务 $(date '+%Y-%m-%d %H:%M:%S') · 步骤：$STEP ==" | tee "$LOG"

run_step() {
  local name="$1"; shift
  echo "" | tee -a "$LOG"
  echo "--- [$name] 开始 $(date '+%H:%M:%S')" | tee -a "$LOG"
  if "$@" >> "$LOG" 2>&1; then
    echo "--- [$name] 成功" | tee -a "$LOG"
  else
    local rc=$?
    echo "--- [$name] 失败（退出码 $rc）" | tee -a "$LOG"
    failed+=("$name")
  fi
}

case "$STEP" in
  all|qcc)
    # 凭证预检：QCC_API_KEY 缺失直接记失败，不空跑
    if ! grep -q '^QCC_API_KEY=.\+' config/.env 2>/dev/null; then
      echo "--- [企查查] 失败：config/.env 缺少 QCC_API_KEY" | tee -a "$LOG"
      failed+=("企查查凭证")
    else
      run_step "企查查T1周更" ./tools/run_qcc_collect.sh
    fi
    ;;
esac
case "$STEP" in
  all|site)
    run_step "官网页面指纹" python3 tools/site_watch.py
    ;;
esac
case "$STEP" in
  all|news)
    # 浏览器渲染较慢（10 页/家 × 4 家），单独成步骤；失败不影响前两步的结论
    run_step "资讯采集" python3 tools/news_watch.py
    ;;
esac

echo "" | tee -a "$LOG"
if [ ${#failed[@]} -eq 0 ]; then
  rm -f "$FLAG"
  echo "== 全部成功 · 日志 $LOG" | tee -a "$LOG"
  # 提醒人去复核：官网变化与资讯都在情报库「待复核」里
  n=$(python3 tools/intel.py list --status 待复核 2>/dev/null | grep -c '|' || true)
  if [ "${n:-0}" -gt 0 ]; then
    echo "!! 情报库有 ${n} 条待复核：python3 tools/intel.py list --status 待复核" | tee -a "$LOG"
  fi
  exit 0
fi

{
  echo "时间：$(date '+%Y-%m-%d %H:%M:%S')"
  echo "失败步骤：${failed[*]}"
  echo "日志：$ROOT/$LOG"
} > "$FLAG"
echo "== 有失败：${failed[*]} · 日志 $LOG（已写 $FLAG）" | tee -a "$LOG"
exit 1
