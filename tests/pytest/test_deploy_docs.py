"""文档一致性测试：项目规则要求代码与 docs/ 同步"""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent


def _read(rel):
    return (REPO_ROOT / rel).read_text(encoding="utf-8")


def test_runbook_covers_every_github_variable_the_workflow_uses():
    used = set(re.findall(r"vars\.([A-Z_]+)", _read(".github/workflows/deploy-fargate.yml")))
    runbook = _read("deploy/fargate/README.md")
    assert used
    assert [name for name in sorted(used) if name not in runbook] == []


def test_runbook_covers_stacks_secrets_and_commands():
    runbook = _read("deploy/fargate/README.md")
    for needle in [
        "ai-daily-ci", "ai-daily-app", "ai-daily/config", "ai-daily/env", "ai-daily/llm-key",
        "bootstrap-feedback.sh", "schedules_enabled", "create-access-key", "run-task",
    ]:
        assert needle in runbook, needle


def test_runbook_contains_no_real_identifiers():
    runbook = _read("deploy/fargate/README.md")
    assert not re.search(r"\b\d{12}\b", runbook)
    assert not re.search(r"\b(subnet|sg)-[0-9a-f]{8}", runbook)


def test_tech_spec_documents_the_cloud_deployment():
    spec = _read("docs/tech-spec.md")
    for needle in ["## 云端部署形态（Fargate + Lightsail）", "STATE_BUCKET", "AWS_DEFAULT_REGION", "state_sync", "_gen_schedule"]:
        assert needle in spec, needle


def test_no_stale_ec2_worker_wording():
    for rel in ["docs/tech-spec.md", "docs/agent-playbook.md", "README.md", "docs/plan.md"]:
        text = _read(rel)
        assert "EC2 上的 worker" not in text, rel
        assert "EC2 worker" not in text, rel


def test_plan_records_the_decisions():
    plan = _read("docs/plan.md")
    for needle in ["云端部署形态", "调度来源", "部署权限边界", "Lightsail 上的长期密钥"]:
        assert needle in plan, needle
