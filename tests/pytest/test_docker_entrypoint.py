"""Fargate 入口脚本与镜像文件测试：用假 python 记录调用顺序，不依赖 docker 与 AWS"""

import os
import stat
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
ENTRYPOINT = REPO_ROOT / "docker" / "entrypoint.sh"


def _run(tmp_path, *, args=("fetch",), config_json='{"k": 1}', pull=0, main=0, push=0, existing=None):
    app = tmp_path / "app"
    app.mkdir()
    if existing is not None:
        (app / "config.json").write_text(existing)
    log = tmp_path / "calls.log"
    fake = tmp_path / "fakepython"
    fake.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> "{log}"\n'
        'case "$2 $3" in\n'
        f'  "src.state_sync pull") exit {pull};;\n'
        f'  "src.state_sync push") exit {push};;\n'
        "esac\n"
        'case "$2" in\n'
        f"  src.main) exit {main};;\n"
        "esac\n"
        "exit 0\n"
    )
    fake.chmod(0o755)
    env = {"PATH": os.environ["PATH"], "PYTHON": str(fake), "APP_DIR": str(app)}
    if config_json is not None:
        env["APP_CONFIG_JSON"] = config_json
    result = subprocess.run(
        ["bash", str(ENTRYPOINT), *args], env=env, capture_output=True, text=True, timeout=20
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls, app


def test_pull_then_job_then_push(tmp_path):
    result, calls, _ = _run(tmp_path)
    assert result.returncode == 0
    assert calls == [
        "-m src.state_sync pull",
        "-m src.main fetch",
        "-m src.state_sync push",
    ]


def test_arguments_are_forwarded_to_main(tmp_path):
    _, calls, _ = _run(tmp_path, args=("push",))
    assert "-m src.main push" in calls


def test_config_json_is_written_with_private_mode(tmp_path):
    _, _, app = _run(tmp_path, config_json='{"k": 1}')
    config = app / "config.json"
    assert config.read_text() == '{"k": 1}'
    assert stat.S_IMODE(config.stat().st_mode) == 0o600


def test_existing_config_is_kept_when_env_is_absent(tmp_path):
    _, _, app = _run(tmp_path, config_json=None, existing='{"local": true}')
    assert (app / "config.json").read_text() == '{"local": true}'


def test_job_failure_still_pushes_and_keeps_exit_code(tmp_path):
    result, calls, _ = _run(tmp_path, main=3)
    assert result.returncode == 3
    assert calls[-1] == "-m src.state_sync push"


def test_pull_failure_aborts_before_the_job(tmp_path):
    result, calls, _ = _run(tmp_path, pull=1)
    assert result.returncode == 1
    assert calls == ["-m src.state_sync pull"]


def test_push_failure_fails_a_successful_job(tmp_path):
    result, _, _ = _run(tmp_path, push=1)
    assert result.returncode == 1


def test_push_failure_does_not_mask_job_failure(tmp_path):
    result, _, _ = _run(tmp_path, main=3, push=1)
    assert result.returncode == 3


def test_entrypoint_has_valid_bash_syntax():
    assert subprocess.run(["bash", "-n", str(ENTRYPOINT)]).returncode == 0


def test_dockerfile_shape():
    text = (REPO_ROOT / "Dockerfile").read_text()
    assert text.startswith("FROM python:3.12-slim")
    assert 'ENTRYPOINT ["/app/docker/entrypoint.sh"]' in text
    assert 'CMD ["fetch"]' in text
    assert "USER app" in text
    assert "COPY preferences ./preferences" in text
    for forbidden in ("config.json", ".env"):
        assert f"COPY {forbidden}" not in text


def test_dockerignore_keeps_secrets_and_state_out_of_the_image():
    lines = (REPO_ROOT / ".dockerignore").read_text().splitlines()
    for required in ("config.json", ".env", "news-data", ".git"):
        assert required in lines


def test_gitignore_covers_deployment_secrets_files():
    lines = (REPO_ROOT / ".gitignore").read_text().splitlines()
    for required in ("config.aws.json", "env.aws.json", ".restart-needed"):
        assert required in lines
