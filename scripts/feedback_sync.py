#!/usr/bin/env python3
"""Lightsail 上反馈服务的周期同步：下载 S3 的 fetch 文件、git pull、必要时标记重启。

由 dnews-feedback-sync.timer 每 10 分钟触发。需要重启时写 .restart-needed 标记，
由 service 的 ExecStartPost=+ 以 root 身份重启 dnews-feedback.service。
preferences/ 变化不需要重启（反馈服务每条消息都会重新读取）。
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

RESTART_PATHS = ("src/", "prompts/", "pyproject.toml", "requirements.txt", "uv.lock")
DEP_FILES = ("pyproject.toml", "requirements.txt", "uv.lock")
RESTART_FLAG = ".restart-needed"


def needs_restart(changed) -> bool:
    return any(path.startswith(RESTART_PATHS) for path in changed)


def needs_dep_sync(changed) -> bool:
    return any(path in DEP_FILES for path in changed)


def _git(runner, project_dir, *args):
    return runner(["git", *args], cwd=str(project_dir), capture_output=True, text=True)


def sync_git(project_dir, runner=subprocess.run) -> int:
    project_dir = Path(project_dir)
    before = _git(runner, project_dir, "rev-parse", "HEAD")
    if before.returncode != 0:
        print(f"❌ git rev-parse 失败: {before.stderr}")
        return 1
    pull = _git(runner, project_dir, "pull", "--ff-only")
    if pull.returncode != 0:
        print(f"❌ git pull 失败: {pull.stderr}")
        return 1
    after = _git(runner, project_dir, "rev-parse", "HEAD")
    if after.returncode != 0:
        print(f"❌ git rev-parse 失败(pull 之后): {after.stderr}")
        return 1
    old, new = before.stdout.strip(), after.stdout.strip()
    if old == new:
        print("ℹ️ 代码无更新")
        return 0
    diff = _git(runner, project_dir, "diff", "--name-only", old, new)
    if diff.returncode != 0:
        print(f"❌ git diff 失败: {diff.stderr}")
        return 1
    changed = diff.stdout.split()
    print(f"⬇️ 代码已更新 {old[:7]} → {new[:7]}，变更 {len(changed)} 个文件")
    if needs_dep_sync(changed):
        uv_bin = os.environ.get("UV_BIN") or shutil.which("uv") or "uv"
        result = runner([uv_bin, "sync"], cwd=str(project_dir), capture_output=True, text=True)
        if result.returncode != 0:
            print(f"❌ uv sync 失败: {result.stderr}")
            return 1
    if needs_restart(changed):
        (project_dir / RESTART_FLAG).write_text("", encoding="utf-8")
        print("🔁 已标记重启 dnews-feedback.service")
    return 0


def sync_fetch_files(project_dir) -> int:
    from src.state_sync import NEWS_PREFIX, is_fetch_file, pull, state_bucket

    bucket = state_bucket()
    if not bucket:
        print("ℹ️ 未设置 STATE_BUCKET，跳过 fetch 文件同步")
        return 0
    try:
        count = pull(bucket, NEWS_PREFIX, Path(project_dir) / "news-data", only=is_fetch_file)
    except Exception as exc:
        print(f"❌ 同步 fetch 文件失败: {exc}")
        return 1
    print(f"⬇️ 已同步 {count} 个 fetch 文件")
    return 0


def main() -> int:
    project_dir = Path(os.environ.get("PROJECT_DIR") or REPO_ROOT)
    fetch_status = sync_fetch_files(project_dir)
    git_status = sync_git(project_dir)
    return 1 if (fetch_status or git_status) else 0


if __name__ == "__main__":
    sys.exit(main())
