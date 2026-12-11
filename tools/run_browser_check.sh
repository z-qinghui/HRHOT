#!/usr/bin/env bash
# 浏览器复核入口（人工发起）。
#
# 默认 WA_ENGINE=auto：优先经 web-access 技能的 CDP Proxy（用户 Chrome，带登录态）；
# Proxy 拉不起来时自动回退 Playwright（独立 profile，无授权弹窗）。
#   WA_ENGINE=cdp         只走 CDP（拉不起来即报错）
#   WA_ENGINE=playwright  只走 Playwright
#
# 用法：
#   ./tools/run_browser_check.sh                                   # 默认 --sample 第四范式 --write
#   ./tools/run_browser_check.sh --ids aiqicha,boss-zhipin --write  # 登录后复测指定条目
#   ./tools/run_browser_check.sh --force --write                   # 全量重测
#   ./tools/run_browser_check.sh --headed                          # 有窗口（仅 Playwright，首次登录用）
set -euo pipefail

ENGINE="${WA_ENGINE:-auto}"
SKILL_DIR="${WA_SKILL_DIR:-$HOME/.agents/skills/web-access}"
PROXY="${CDP_PROXY_URL:-http://127.0.0.1:3456}"

healthy() { curl -sf -m 3 "$PROXY/health" 2>/dev/null | grep -q '"connected":true'; }

if [ "$ENGINE" != "playwright" ] && ! healthy; then
  if [ -f "$SKILL_DIR/scripts/check-deps.mjs" ]; then
    echo "[run] 经 web-access check-deps 拉起 CDP Proxy"
    CLAUDE_SKILL_DIR="$SKILL_DIR" node "$SKILL_DIR/scripts/check-deps.mjs" >/tmp/wa-check-deps.log 2>&1 || true
  fi
  if ! healthy; then
    if [ "$ENGINE" = "cdp" ]; then
      echo "[run] CDP Proxy 未就绪，详情见 /tmp/wa-check-deps.log" >&2
      exit 2
    fi
    echo "[run] CDP Proxy 未就绪，回退 Playwright（详情 /tmp/wa-check-deps.log）"
  fi
fi

ARGS=("$@")
if [ ${#ARGS[@]} -eq 0 ]; then ARGS=(--sample 第四范式 --write); fi
echo "[run] engine=$ENGINE browser_check.py ${ARGS[*]}"
python3 "$(dirname "$0")/browser_check.py" --engine "$ENGINE" "${ARGS[@]}"
