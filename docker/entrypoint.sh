#!/usr/bin/env bash
# Fargate 任务入口：写配置 → 拉取状态 → 跑任务 → 回传状态，保留任务退出码。
# 用法：entrypoint.sh <fetch|push|...>（参数原样交给 python -m src.main）
set -uo pipefail

PYTHON="${PYTHON:-python}"
APP_DIR="${APP_DIR:-/app}"
cd "$APP_DIR" || exit 1

if [[ -n "${APP_CONFIG_JSON:-}" ]]; then
    ( umask 077; printf '%s' "$APP_CONFIG_JSON" > "$APP_DIR/config.json" )
fi

if ! "$PYTHON" -m src.state_sync pull; then
    echo "❌ 拉取状态失败，终止本次任务（避免在缺少历史数据时重复推送）" >&2
    exit 1
fi

"$PYTHON" -m src.main "$@"
status=$?

if ! "$PYTHON" -m src.state_sync push; then
    echo "❌ 回传状态失败" >&2
    if [[ "$status" -eq 0 ]]; then
        status=1
    fi
fi

exit "$status"
