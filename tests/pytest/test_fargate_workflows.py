"""工作流静态测试：只能用 OIDC、不得写死账号或资源 ID、参数名与应用栈模板一致"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import yaml

from tests.pytest.cfn_helpers import load_template

REPO_ROOT = Path(__file__).parent.parent.parent
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
DEPLOY = WORKFLOWS / "deploy-fargate.yml"
BUILD = WORKFLOWS / "docker-build.yml"


def _load(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _triggers(workflow):
    # PyYAML 会把裸写的 on 解析成 True
    return workflow.get("on") or workflow.get(True)


def test_deploy_runs_only_after_merge_to_main_or_manually():
    triggers = _triggers(_load(DEPLOY))
    assert triggers["push"]["branches"] == ["main"]
    assert "pull_request" not in triggers
    assert {"docs/**", "tests/**", "**/*.md"} <= set(triggers["push"]["paths-ignore"])
    assert triggers["workflow_dispatch"]["inputs"]["schedules_enabled"]["default"] == "keep"
    assert set(triggers["workflow_dispatch"]["inputs"]["schedules_enabled"]["options"]) == {"keep", "true", "false"}


def test_deploy_uses_oidc_and_never_stored_keys():
    workflow = _load(DEPLOY)
    assert workflow["permissions"]["id-token"] == "write"
    text = DEPLOY.read_text(encoding="utf-8")
    assert "AWS_ACCESS_KEY_ID" not in text and "AWS_SECRET_ACCESS_KEY" not in text
    assert "vars.AWS_DEPLOY_ROLE_ARN" in text and "vars.AWS_REGION" in text


def test_deploy_is_serialized_and_runs_on_an_arm_runner():
    workflow = _load(DEPLOY)
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["jobs"]["deploy"]["runs-on"] == "ubuntu-24.04-arm"


def test_deploy_hands_the_stack_to_the_service_role():
    text = DEPLOY.read_text(encoding="utf-8")
    assert '--role-arn "$CFN_SERVICE_ROLE_ARN"' in text
    assert "--capabilities CAPABILITY_NAMED_IAM" in text
    assert "--no-fail-on-empty-changeset" in text
    assert "--stack-name ai-daily-app" in text


def test_deploy_overrides_match_the_template_parameters():
    template = load_template((REPO_ROOT / "deploy" / "fargate" / "template.yaml").read_text(encoding="utf-8"))
    text = DEPLOY.read_text(encoding="utf-8")
    passed = set(re.findall(r'"([A-Za-z]+)=', text))
    assert {
        "ImageTag", "ClusterName", "TaskSecurityGroupId", "SubnetIds",
        "StateBucketName", "CommonSecretArn",
    } <= passed
    # Old params must not appear
    assert "ConfigSecretArn" not in passed
    assert "EnvSecretArn" not in passed
    assert "LlmSecretArn" not in passed
    assert passed <= set(template["Parameters"])


def test_deploy_schedule_switch_is_only_overridden_when_asked():
    text = DEPLOY.read_text(encoding="utf-8")
    assert '"$SCHEDULES_INPUT" != "keep"' in text
    assert 'OVERRIDES+=("SchedulesEnabled=$SCHEDULES_INPUT")' in text


def test_deploy_fetches_config_from_s3_and_cleans_up():
    """配置从 S3 读取（不再是 Secrets Manager），删除临时文件。"""
    text = DEPLOY.read_text(encoding="utf-8")
    assert "scripts/_gen_schedule.py" in text
    assert "aws s3 cp" in text
    assert "config/config.json" in text
    assert 'rm -f "$RUNNER_TEMP/config.json"' in text
    # Old secret-based config must not appear
    assert "--secret-id ai-daily/config" not in text
    assert "ai-daily/env" not in text


def test_deploy_hardcodes_no_account_or_network_identifiers():
    text = DEPLOY.read_text(encoding="utf-8")
    assert not re.search(r"\b\d{12}\b", text)
    assert not re.search(r"\bsubnet-[0-9a-f]{8}", text)
    assert not re.search(r"\bsg-[0-9a-f]{8}", text)


def test_llm_secret_comes_from_config_not_hardcoded():
    text = DEPLOY.read_text(encoding="utf-8")
    assert "ai-daily/llm-key" not in text
    assert 'CommonSecretArn=$(secret_arn "$LLM_SECRET_ID")' in text


def test_llm_secret_id_extracted_before_config_deleted():
    text = DEPLOY.read_text(encoding="utf-8")
    llm_id_pos = text.find("LLM_SECRET_ID")
    rm_pos = text.find('rm -f "$RUNNER_TEMP/config.json"')
    assert llm_id_pos != -1, "LLM_SECRET_ID not found in workflow"
    assert rm_pos != -1, "config.json cleanup not found in workflow"
    assert llm_id_pos < rm_pos
    # config.json still cleaned up
    assert 'rm -f "$RUNNER_TEMP/config.json"' in text


def test_docker_build_checks_pull_requests_without_publishing():
    workflow = _load(BUILD)
    paths = set(_triggers(workflow)["pull_request"]["paths"])
    assert {"Dockerfile", ".dockerignore", "docker/**", "requirements.txt", "src/**"} <= paths
    text = BUILD.read_text(encoding="utf-8")
    assert "docker push" not in text and "configure-aws-credentials" not in text
    assert workflow["permissions"] == {"contents": "read"}


def test_docker_build_smoke_tests_the_image():
    text = BUILD.read_text(encoding="utf-8")
    assert "docker build -t ai-daily:pr ." in text
    assert "import src.main, src.state_sync" in text
    assert "-m src.state_sync pull" in text


class TestRenderScheduleStepExecution:
    """Actually execute the render-schedule step's shell script to catch env-var issues.

    Static string-search tests cannot catch bugs like a shell variable assigned
    but not exported before a child process reads it.  These tests run the step
    under a stub PATH (fake ``aws``, real Python) with controlled env vars and
    assert on observable outputs: exit code, $GITHUB_ENV content, generated
    template, and cleanup.
    """

    _VALID_CONFIG = {
        "llm": {"secretId": "common_secret"},
        "schedule": {
            "fetch_interval_minutes": 60,
            "push_cron": ["0 8 * * *", "0 17 * * *"],
            "timezone_hours": 8,
        },
    }

    def _find_step_run(self) -> str:
        wf = yaml.safe_load(DEPLOY.read_text(encoding="utf-8"))
        for step in wf["jobs"]["deploy"]["steps"]:
            if step.get("name") == "按 config.json 渲染调度":
                return step["run"]
        raise ValueError("Step '按 config.json 渲染调度' not found in workflow")

    def _build_stubs(self, tmp_path: Path, fixture_config_path: Path, aws_log_path: Path) -> Path:
        """Return a dir whose ``aws``, ``python`` and ``python3`` replace the real ones."""
        stub_dir = tmp_path / "stubs"
        stub_dir.mkdir()

        aws_stub = stub_dir / "aws"
        aws_stub.write_text(
            f"""#!/bin/bash
set -e
if [[ "$1" == "sts" && "$2" == "get-caller-identity" ]]; then
    printf '000000000000\\n'
elif [[ "$1" == "s3" && "$2" == "cp" ]]; then
    echo "$@" >> {str(aws_log_path)}
    cp {str(fixture_config_path)} "$4"
else
    echo "aws stub: unsupported command: $*" >&2
    exit 1
fi
""",
            encoding="utf-8",
        )
        aws_stub.chmod(0o755)

        # Use the real Python interpreter so _gen_schedule.py works.
        (stub_dir / "python3").symlink_to(sys.executable)
        (stub_dir / "python").symlink_to(sys.executable)
        return stub_dir

    def _execute(self, tmp_path: Path, fixture_config: dict):
        runner_temp = tmp_path / "runner_temp"
        runner_temp.mkdir()
        github_env_file = tmp_path / "github_env"
        github_env_file.write_text("", encoding="utf-8")
        aws_log_file = tmp_path / "aws.log"
        aws_log_file.write_text("", encoding="utf-8")
        fixture_path = tmp_path / "s3_config.json"
        fixture_path.write_text(json.dumps(fixture_config), encoding="utf-8")

        stub_dir = self._build_stubs(tmp_path, fixture_path, aws_log_file)

        env = {
            **os.environ,
            "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}",
            "RUNNER_TEMP": str(runner_temp),
            "GITHUB_ENV": str(github_env_file),
            "AWS_REGION": "ap-southeast-1",
        }
        # Strip any real AWS credentials so the stub is the only ``aws``.
        for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"):
            env.pop(k, None)

        result = subprocess.run(
            ["bash", "-e", "-c", self._find_step_run()],
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
        )
        return result, runner_temp, github_env_file, aws_log_file

    # ------------------------------------------------------------------
    # Happy path
    # ------------------------------------------------------------------

    def test_happy_path_writes_env_vars_generates_template_and_cleans_up(self, tmp_path):
        result, runner_temp, github_env_file, aws_log_file = self._execute(
            tmp_path, self._VALID_CONFIG
        )
        assert result.returncode == 0, (
            f"Step exited {result.returncode}:\n"
            f"STDOUT={result.stdout}\nSTDERR={result.stderr}"
        )

        env_lines = set(github_env_file.read_text(encoding="utf-8").splitlines())
        assert "LLM_SECRET_ID=common_secret" in env_lines
        assert "STATE_BUCKET_NAME=ai-daily-000000000000-ap-southeast-1" in env_lines

        log_text = aws_log_file.read_text(encoding="utf-8")
        assert "s3://ai-daily-000000000000-ap-southeast-1/config/config.json" in log_text

        rendered = runner_temp / "template.yaml"
        assert rendered.exists(), "template.yaml was not generated"
        assert "PushSchedule1" in rendered.read_text(encoding="utf-8")

        assert not (runner_temp / "config.json").exists(), "config.json was not cleaned up"

    # ------------------------------------------------------------------
    # Failure paths
    # ------------------------------------------------------------------

    def test_missing_llm_secret_id_aborts_before_template(self, tmp_path):
        config = {
            "schedule": {
                "fetch_interval_minutes": 60,
                "push_cron": ["0 8 * * *"],
                "timezone_hours": 8,
            },
        }
        result, runner_temp, _github_env, _ = self._execute(tmp_path, config)
        assert result.returncode != 0
        assert not (runner_temp / "template.yaml").exists()

    def test_illegal_char_in_secret_id_aborts_and_nothing_appended_to_github_env(self, tmp_path):
        config = {
            "llm": {"secretId": "bad secret with space"},
            "schedule": {
                "fetch_interval_minutes": 60,
                "push_cron": ["0 8 * * *"],
                "timezone_hours": 8,
            },
        }
        result, _runner_temp, github_env_file, _ = self._execute(tmp_path, config)
        assert result.returncode != 0
        assert github_env_file.read_text(encoding="utf-8") == ""
