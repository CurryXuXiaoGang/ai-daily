"""管理员栈模板测试：部署角色只能构建、部署与传递服务角色，不含 IAM 管理权限"""

import json
from pathlib import Path

from tests.pytest.cfn_helpers import load_template

REPO_ROOT = Path(__file__).parent.parent.parent
CI_PATH = REPO_ROOT / "deploy" / "fargate" / "ci.yaml"


def _resources():
    return load_template(CI_PATH.read_text(encoding="utf-8"))["Resources"]


def _statements(role):
    for policy in role["Properties"]["Policies"]:
        yield from policy["PolicyDocument"]["Statement"]


def _as_list(value):
    return value if isinstance(value, list) else [value]


def _actions(statements):
    return {a for s in statements for a in _as_list(s["Action"])}


def _wildcard_actions(statements):
    return {a for s in statements if "*" in _as_list(s["Resource"]) for a in _as_list(s["Action"])}


def test_parameters():
    params = load_template(CI_PATH.read_text(encoding="utf-8"))["Parameters"]
    assert set(params) == {"GitHubRepo", "AppStackName", "LlmSecretName"}
    assert params["LlmSecretName"]["Default"] == "common_secret"


def test_resources():
    assert set(_resources()) == {"Repository", "CfnServiceRole", "DeployRole"}


def test_repository_scans_on_push():
    props = _resources()["Repository"]["Properties"]
    assert props["RepositoryName"] == "ai-daily"
    assert props["ImageScanningConfiguration"]["ScanOnPush"] is True
    assert "expire" in props["LifecyclePolicy"]["LifecyclePolicyText"]


def test_deploy_role_trusts_only_main_of_this_repo():
    role = _resources()["DeployRole"]
    assert role["Properties"]["RoleName"] == "ai-daily-github-deploy"
    (trust,) = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Action"] == "sts:AssumeRoleWithWebIdentity"
    assert "oidc-provider/token.actions.githubusercontent.com" in json.dumps(trust["Principal"])
    condition = trust["Condition"]["StringEquals"]
    assert condition["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    assert condition["token.actions.githubusercontent.com:sub"] == {
        "Fn::Sub": "repo:${GitHubRepo}:ref:refs/heads/main"
    }


def test_deploy_role_has_no_iam_management_beyond_passing_the_service_role():
    statements = list(_statements(_resources()["DeployRole"]))
    iam_actions = {a for a in _actions(statements) if a.startswith("iam:")}
    assert iam_actions == {"iam:PassRole"}
    (passing,) = [s for s in statements if s["Action"] == "iam:PassRole"]
    assert passing["Resource"] == {"Fn::GetAtt": ["CfnServiceRole", "Arn"]}
    assert passing["Condition"]["StringEquals"]["iam:PassedToService"] == "cloudformation.amazonaws.com"


def test_deploy_role_wildcard_resources_are_limited_to_unscopable_actions():
    statements = list(_statements(_resources()["DeployRole"]))
    assert _wildcard_actions(statements) == {
        "ecr:GetAuthorizationToken",
        "cloudformation:ValidateTemplate",
        "cloudformation:GetTemplateSummary",
    }


def test_deploy_role_reads_only_the_config_secret_value():
    statements = list(_statements(_resources()["DeployRole"]))
    (reading,) = [s for s in statements if s["Action"] == "secretsmanager:GetSecretValue"]
    assert "secret:ai-daily/config-*" in json.dumps(reading["Resource"])
    # deploy role must NOT be able to read common_secret value (GetSecretValue only for ai-daily/config-*)
    assert "common_secret" not in json.dumps(reading["Resource"])
    (describing,) = [s for s in statements if s["Action"] == "secretsmanager:DescribeSecret"]
    resources = describing["Resource"]
    assert isinstance(resources, list) and len(resources) == 2
    resources_text = json.dumps(resources)
    assert "secret:ai-daily/*" in resources_text
    assert "LlmSecretName" in resources_text


def test_deploy_role_can_only_touch_the_app_stack():
    statements = list(_statements(_resources()["DeployRole"]))
    stack = [s for s in statements if any(a.startswith("cloudformation:Create") for a in _as_list(s["Action"]))]
    assert stack and all("stack/${AppStackName}/*" in json.dumps(s["Resource"]) for s in stack)


def test_service_role_trusts_cloudformation():
    role = _resources()["CfnServiceRole"]
    assert role["Properties"]["RoleName"] == "ai-daily-cfn-service"
    (trust,) = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Principal"]["Service"] == "cloudformation.amazonaws.com"


def test_service_role_iam_permissions_are_scoped_to_this_app():
    statements = list(_statements(_resources()["CfnServiceRole"]))
    iam = [s for s in statements if any(a.startswith("iam:") for a in _as_list(s["Action"]))]
    assert iam
    for statement in iam:
        assert "*" not in _as_list(statement["Resource"])
        text = json.dumps(statement["Resource"])
        assert "${AppStackName}-*" in text or "user/aidaily" in text
    (attaching,) = [s for s in statements if "iam:AttachRolePolicy" in _as_list(s["Action"])]
    assert attaching["Condition"]["ArnEquals"]["iam:PolicyARN"] == (
        "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
    )
    (passing,) = [s for s in statements if s["Action"] == "iam:PassRole"]
    assert set(passing["Condition"]["StringEquals"]["iam:PassedToService"]) == {
        "ecs-tasks.amazonaws.com", "scheduler.amazonaws.com",
    }


def test_service_role_wildcard_resources_are_limited_to_unscopable_actions():
    statements = list(_statements(_resources()["CfnServiceRole"]))
    assert _wildcard_actions(statements) == {
        "ecs:RegisterTaskDefinition",
        "ecs:DeregisterTaskDefinition",
        "ecs:DescribeTaskDefinition",
        "logs:DescribeLogGroups",
    }


def test_outputs():
    outputs = load_template(CI_PATH.read_text(encoding="utf-8"))["Outputs"]
    assert set(outputs) == {"RepositoryUri", "DeployRoleArn", "CfnServiceRoleArn"}
