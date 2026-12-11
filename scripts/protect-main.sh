#!/usr/bin/env bash
# 为 main 开启分支保护：必须经 PR、必选检查 validate-preferences、禁止强推与删除。
# 这是修改共享的 GitHub 设置，只由仓库管理员手动运行。
# 用法：./scripts/protect-main.sh [--dry-run]
#   --dry-run  只打印将要应用的规则，不调用 API
# 环境变量：REPO（默认 CurryXuXiaoGang/ai-daily）、BRANCH（默认 main）、CHECK（默认 validate-preferences）

set -euo pipefail

REPO="${REPO:-CurryXuXiaoGang/ai-daily}"
BRANCH="${BRANCH:-main}"
CHECK="${CHECK:-validate-preferences}"

PAYLOAD=$(cat <<JSON
{
  "required_status_checks": {"strict": false, "contexts": ["$CHECK"]},
  "enforce_admins": false,
  "required_pull_request_reviews": {"required_approving_review_count": 0},
  "restrictions": null,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON
)

if [[ "${1:-}" == "--dry-run" ]]; then
    echo "将对 $REPO 的 $BRANCH 应用以下保护规则："
    echo "$PAYLOAD"
    exit 0
fi

read -r -p "确认对 $REPO 的 $BRANCH 开启分支保护？[y/N] " answer
if [[ "$answer" != "y" && "$answer" != "Y" ]]; then
    echo "已取消"
    exit 1
fi

echo "$PAYLOAD" | gh api -X PUT "repos/$REPO/branches/$BRANCH/protection" --input -
echo "✅ 已开启 $BRANCH 保护（必须走 PR，必选检查：${CHECK}）"
