#!/usr/bin/env bash
# Lightsail 上部署反馈服务：只安装 dnews-feedback 与同步定时器，幂等，重跑即重建。
# 前提：已把 IAM 用户 aidaily 的访问密钥放到 /home/aidaily/.aws/credentials（权限 600，属主 aidaily）。
# 用法：sudo bash scripts/bootstrap-feedback.sh [--dry-run]
#   --dry-run  只打印将要执行的步骤，不做任何改动
# 环境变量（均有默认值）：APP_USER APP_DIR REPO_URL CONFIG_SECRET ENV_SECRET AWS_DEFAULT_REGION
# 全新机器上还没有仓库时，先单独下载本脚本再运行：
#   curl -fsSL https://raw.githubusercontent.com/CurryXuXiaoGang/ai-daily/main/scripts/bootstrap-feedback.sh -o bootstrap-feedback.sh
set -euo pipefail

APP_USER="${APP_USER:-aidaily}"
APP_DIR="${APP_DIR:-/opt/ai-daily}"
REPO_URL="${REPO_URL:-https://github.com/CurryXuXiaoGang/ai-daily.git}"
CONFIG_SECRET="${CONFIG_SECRET:-ai-daily/config}"
ENV_SECRET="${ENV_SECRET:-ai-daily/env}"
REGION="${AWS_DEFAULT_REGION:-ap-southeast-1}"

DRY_RUN=0
if [[ "${1:-}" == "--dry-run" ]]; then
    DRY_RUN=1
fi

APP_HOME="/home/$APP_USER"
UV_BIN="$APP_HOME/.local/bin/uv"
STAGE="${TMPDIR:-/tmp}/aidaily-units.$$"

run() {
    if [[ "$DRY_RUN" -eq 1 ]]; then
        echo "[dry-run] $*"
    else
        "$@"
    fi
}
run_as() { run sudo -u "$APP_USER" -H "$@"; }
step() { echo; echo "▶ $*"; }

if [[ "$DRY_RUN" -eq 0 && "$(id -u)" -ne 0 ]]; then
    echo "❌ 需要 root 权限，请用 sudo 运行" >&2
    exit 1
fi

step "[1/8] 安装基础依赖（git curl ca-certificates）"
run apt-get update -y
run apt-get install -y git curl ca-certificates

step "[2/8] 创建用户 $APP_USER"
if id "$APP_USER" >/dev/null 2>&1; then
    echo "  用户已存在，跳过"
else
    run useradd --create-home --shell /bin/bash "$APP_USER"
fi

step "[3/8] 检查 AWS 凭证"
CRED="$APP_HOME/.aws/credentials"
if [[ "$DRY_RUN" -eq 1 ]]; then
    echo "[dry-run] 检查 $CRED 是否存在"
elif [[ ! -f "$CRED" ]]; then
    echo "❌ 缺少 $CRED：请先放入 IAM 用户 aidaily 的访问密钥（权限 600，属主 $APP_USER）" >&2
    exit 1
fi

step "[4/8] 安装 uv"
run_as sh -c 'command -v "$HOME/.local/bin/uv" >/dev/null 2>&1 || curl -LsSf https://astral.sh/uv/install.sh | sh'

step "[5/8] 获取代码到 $APP_DIR"
run mkdir -p "$APP_DIR"
run chown "$APP_USER:$APP_USER" "$APP_DIR"
if [[ -d "$APP_DIR/.git" ]]; then
    run_as git -C "$APP_DIR" pull --ff-only
else
    run_as git clone "$REPO_URL" "$APP_DIR"
fi

step "[6/8] 安装依赖并从 Secrets Manager 拉取配置"
run_as env "AWS_DEFAULT_REGION=$REGION" "$UV_BIN" sync --project "$APP_DIR"
run_as env "AWS_DEFAULT_REGION=$REGION" "$UV_BIN" run --project "$APP_DIR" \
    python "$APP_DIR/scripts/pull_config.py" \
    --config-secret "$CONFIG_SECRET" --env-secret "$ENV_SECRET" \
    --project-dir "$APP_DIR" --region "$REGION"

step "[7/8] 渲染并安装 systemd 单元（只含反馈服务与同步定时器）"
run mkdir -p "$STAGE"
run chown "$APP_USER:$APP_USER" "$STAGE"
run_as "$UV_BIN" run --project "$APP_DIR" python "$APP_DIR/scripts/_gen_units.py" --only-feedback \
    --project-dir "$APP_DIR" --user "$APP_USER" --group "$APP_USER" \
    --uv-bin "$UV_BIN" --output-dir "$STAGE"
run install -m 644 "$STAGE/dnews-feedback.service" /etc/systemd/system/
run install -m 644 "$STAGE/dnews-feedback-sync.service" /etc/systemd/system/
run install -m 644 "$STAGE/dnews-feedback-sync.timer" /etc/systemd/system/
run mkdir -p /etc/systemd/journald@dnews.conf.d
run install -m 644 "$STAGE/journald-dnews.conf" /etc/systemd/journald@dnews.conf.d/retention.conf
run rm -r "$STAGE"
run systemctl daemon-reload
run systemctl restart systemd-journald@dnews.service || true

step "[8/8] 启用并启动"
run systemctl enable dnews-feedback.service dnews-feedback-sync.timer
run systemctl restart dnews-feedback.service
run systemctl restart dnews-feedback-sync.timer

echo
echo "✅ 完成。查看状态：systemctl status dnews-feedback.service dnews-feedback-sync.timer"
echo "   查看日志：journalctl --namespace=dnews -u dnews-feedback.service -f"
