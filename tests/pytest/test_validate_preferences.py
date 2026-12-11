"""偏好校验脚本与 workflow 测试"""

import sys
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import validate_preferences  # noqa: E402

from tests.pytest.feedback_helpers import rule, write_preferences  # noqa: E402


def test_good_directory_passes(tmp_path, capsys):
    root = write_preferences(tmp_path, rules=[rule(["a"], 10)], prefs=[{"text": "p"}])
    assert validate_preferences.main([root]) == 0
    out = capsys.readouterr().out
    assert "✅" in out and "规则 1" in out and "偏好 1" in out


def test_bad_directory_fails_with_messages(tmp_path, capsys):
    root = write_preferences(tmp_path, rules=[rule(["a"], 7)])
    assert validate_preferences.main([root]) == 1
    out = capsys.readouterr().out
    assert "❌ rules/r-test-1.json" in out and "校验失败" in out


def test_repository_seed_directory_is_valid(capsys):
    assert validate_preferences.main([]) == 0
    assert "✅" in capsys.readouterr().out


def test_seed_directory_has_readme_and_placeholders():
    root = REPO_ROOT / "preferences"
    assert (root / "README.md").is_file()
    for rel in ("rules", "prefs", "sources/add", "sources/block"):
        assert (root / rel / ".gitkeep").is_file()


def _workflow():
    path = REPO_ROOT / ".github" / "workflows" / "validate-preferences.yml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def test_workflow_runs_on_every_pull_request():
    workflow = _workflow()
    triggers = workflow.get("on") or workflow.get(True)
    assert "pull_request" in triggers
    # 必选检查如果带 paths 过滤，不触及这些路径的 PR 会永远等待该检查而无法合并
    assert not (triggers["pull_request"] or {}).get("paths")


def test_workflow_job_is_named_for_branch_protection():
    workflow = _workflow()
    assert "validate-preferences" in workflow["jobs"]
    steps = workflow["jobs"]["validate-preferences"]["steps"]
    assert any("validate_preferences.py" in str(s.get("run", "")) for s in steps)


def test_workflow_has_least_privilege_permissions():
    assert _workflow()["permissions"] == {"contents": "read"}
