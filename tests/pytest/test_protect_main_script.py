"""main 保护脚本测试：只测 --dry-run 与语法，绝不调用 GitHub API"""

import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parent.parent.parent / "scripts" / "protect-main.sh"


def _dry_run(**env):
    return subprocess.run(
        ["bash", str(SCRIPT), "--dry-run"],
        capture_output=True,
        text=True,
        env={"PATH": os.environ["PATH"], **env},
        timeout=20,
    )


def test_script_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_dry_run_prints_a_valid_protection_payload():
    result = _dry_run()
    assert result.returncode == 0
    header, payload_text = result.stdout.split("\n", 1)
    assert "CurryXuXiaoGang/ai-daily" in header and "main" in header
    payload = json.loads(payload_text)
    assert payload["required_status_checks"]["contexts"] == ["validate-preferences"]
    assert payload["required_pull_request_reviews"]["required_approving_review_count"] == 0
    assert payload["enforce_admins"] is False
    assert payload["allow_force_pushes"] is False
    assert payload["allow_deletions"] is False
    assert payload["restrictions"] is None


def test_apply_path_exits_zero_with_stubbed_gh(tmp_path):
    # macOS 自带的 bash 3.2 会把紧跟变量名的全角括号字节并入变量名（set -u 下报 unbound variable）
    stub = tmp_path / "gh"
    stub.write_text('#!/bin/sh\ncat >/dev/null\necho \'{"stub": true}\'\n')
    stub.chmod(0o755)
    bash = "/bin/bash" if os.path.exists("/bin/bash") else "bash"
    result = subprocess.run(
        [bash, str(SCRIPT)],
        input="y\n",
        capture_output=True,
        text=True,
        env={"PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "LANG": "en_US.UTF-8"},
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "已开启 main 保护" in result.stdout


def test_dry_run_honours_overrides():
    result = _dry_run(REPO="me/other", BRANCH="release", CHECK="ci")
    assert "me/other" in result.stdout and "release" in result.stdout
    payload = json.loads(result.stdout.split("\n", 1)[1])
    assert payload["required_status_checks"]["contexts"] == ["ci"]
