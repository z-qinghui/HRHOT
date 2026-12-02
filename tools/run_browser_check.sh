#!/usr/bin/env bash
# 浏览器复核入口（人工发起）。
#
# 默认用 Playwright（系统 Chrome 经管道驱动），不触发 Chrome 的「要允许远程调试吗」弹窗；
# 需要更真实的浏览器环境（带登录态、绕过部分反爬）时切到 CDP：
#   WA_ENGINE=cdp ./tools/run_browser_check.sh --ids qcc --force --write
#
# 用法：
#   ./tools/run_browser_check.sh                                   # Playwright，默认 --sample 第四范式 --write
#   ./tools/run_browser_check.sh --ids aiqicha,boss-zhipin --write  # 登录后复测指定条目
#   ./tools/run_browser_check.sh --force --write                   # 全量重测
#   ./tools/run_browser_check.sh --headed                          # 有窗口（首次登录用）
#   WA_ENGINE=cdp ./tools/run_browser_check.sh --force --write      # 走本机 Chrome + cdp-proxy（需点一次授权）
#   WA_STOP=1 ./tools/run_browser_check.sh                         # 跑完停掉 proxy（仅 cdp）
set -euo pipefail

ENGINE="${WA_ENGINE:-playwright}"
PROFILE="${WA_PROFILE:-$HOME/.cache/wa-profile}"
PORT="${CDP_PORT:-9222}"
PROXY="${CDP_PROXY_URL:-http://127.0.0.1:3456}"
CHROME_BIN="${CHROME_BIN:-$(command -v google-chrome || command -v google-chrome-stable || command -v chromium)}"
PROXY_SCRIPT="${WA_PROXY_SCRIPT:-$HOME/.dsh/skills/web-access/scripts/cdp-proxy.mjs}"

healthy() { curl -sf -m 3 "$PROXY/health" 2>/dev/null | grep -q '"connected":true'; }
cdp_up()  { curl -sf -m 3 "http://localhost:$PORT/json/version" >/dev/null 2>&1; }

if [ "$ENGINE" = "cdp" ]; then
  if ! healthy; then
    if ! cdp_up; then
      mkdir -p "$PROFILE"
      FLAGS=(--remote-debugging-port="$PORT" --user-data-dir="$PROFILE"
             --no-first-run --no-default-browser-check --disable-gpu)
      if [ "${HEADLESS:-0}" = "1" ]; then FLAGS+=(--headless=new); fi
      echo "[run] 启动 Chrome（profile: $PROFILE, 端口: $PORT）"
      nohup "$CHROME_BIN" "${FLAGS[@]}" about:blank >/tmp/wa-chrome.log 2>&1 &
      for _ in $(seq 1 20); do cdp_up && break; sleep 0.5; done
    fi
    if ! healthy; then
      echo "[run] 启动 cdp-proxy"
      nohup node "$PROXY_SCRIPT" >/tmp/cdp-proxy.log 2>&1 &
      for _ in $(seq 1 30); do healthy && break; sleep 0.5; done
    fi
  fi
  if ! healthy; then
    echo "[run] proxy 未连上，重试一次"
    pkill -f "cdp[-]proxy.mjs" 2>/dev/null || true
    sleep 1
    nohup node "$PROXY_SCRIPT" >/tmp/cdp-proxy.log 2>&1 &
    for _ in $(seq 1 30); do healthy && break; sleep 0.5; done
  fi
  if ! healthy; then
    echo "[run] proxy 未就绪，查看 /tmp/cdp-proxy.log 与 /tmp/wa-chrome.log" >&2
    exit 2
  fi
fi

ARGS=("$@")
if [ ${#ARGS[@]} -eq 0 ]; then ARGS=(--sample 第四范式 --write); fi
echo "[run] engine=$ENGINE browser_check.py ${ARGS[*]}"
python3 "$(dirname "$0")/browser_check.py" --engine "$ENGINE" "${ARGS[@]}"
RC=$?

if [ "${WA_STOP:-0}" = "1" ] && [ "$ENGINE" = "cdp" ]; then
  pkill -f "cdp[-]proxy.mjs" 2>/dev/null || true
  echo "[run] 已停止 proxy"
fi
exit $RC
