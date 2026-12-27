"""管理员栈模板测试：部署角色只能构建、部署与传递服务角色，不含 IAM 管理权限"""

import json
import re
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
    assert set(params) == {
        "GitHubSubjectPrefix", "AppStackName", "CommonSecretName",
        "PublicReaderDistributionId",
    }
    assert params["PublicReaderDistributionId"]["Default"] == ""
    assert params["CommonSecretName"]["Default"] == "common_secret"


def test_subject_prefix_default_uses_the_immutable_id_format():
    # 该仓库启用了 immutable subject：令牌 sub 形如 repo:<owner>@<owner_id>/<repo>@<repo_id>:...
    # 只写名字的旧格式匹配不上，AssumeRoleWithWebIdentity 会被拒绝
    params = load_template(CI_PATH.read_text(encoding="utf-8"))["Parameters"]
    prefix = params["GitHubSubjectPrefix"]["Default"]
    assert re.fullmatch(r"repo:CurryXuXiaoGang@[0-9]+/ai-daily@[0-9]+", prefix), prefix


def test_resources():
    assert set(_resources()) == {
        "Repository", "StateBucket", "PublicReaderPolicy", "CfnServiceRole", "DeployRole",
    }


def test_state_bucket_is_private_retained_and_expires_news_data():
    bucket = _resources()["StateBucket"]
    assert bucket["DeletionPolicy"] == "Retain"
    assert bucket["UpdateReplacePolicy"] == "Retain"
    props = bucket["Properties"]
    assert all(props["PublicAccessBlockConfiguration"].values())
    (rule,) = props["LifecycleConfiguration"]["Rules"]
    assert rule["Prefix"] == "news-data/"
    assert rule["ExpirationInDays"] == 8 and rule["Status"] == "Enabled"


def test_outputs():
    outputs = load_template(CI_PATH.read_text(encoding="utf-8"))["Outputs"]
    assert set(outputs) == {"RepositoryUri", "DeployRoleArn", "CfnServiceRoleArn", "StateBucketName"}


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
        "Fn::Sub": "${GitHubSubjectPrefix}:ref:refs/heads/main"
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


def test_deploy_role_reads_config_from_s3_not_secrets_manager():
    """部署角色只读 S3 里的 config 对象，不能读任何密钥的值。"""
    statements = list(_statements(_resources()["DeployRole"]))
    # No GetSecretValue in deploy role
    secret_reads = [s for s in statements if "secretsmanager:GetSecretValue" in _as_list(s["Action"])]
    assert secret_reads == [], "部署角色不得有 secretsmanager:GetSecretValue"
    # Has s3:GetObject for config/config.json only
    s3_reads = [s for s in statements if "s3:GetObject" in _as_list(s["Action"])]
    assert len(s3_reads) == 1
    resource_text = json.dumps(s3_reads[0]["Resource"])
    assert "config/config.json" in resource_text
    # Has DescribeSecret only for CommonSecretName (not ai-daily/*)
    (describing,) = [s for s in statements if s["Action"] == "secretsmanager:DescribeSecret"]
    resources = describing["Resource"]
    resources_text = json.dumps(resources)
    assert "CommonSecretName" in resources_text
    # Must NOT have ai-daily/* in DescribeSecret resources
    assert "ai-daily/" not in resources_text


def test_deploy_role_can_only_touch_the_app_stack():
    statements = list(_statements(_resources()["DeployRole"]))
    stack = [s for s in statements if any(a.startswith("cloudformation:Create") for a in _as_list(s["Action"]))]
    assert stack and all("stack/${AppStackName}/*" in json.dumps(s["Resource"]) for s in stack)


def test_service_role_trusts_cloudformation():
    role = _resources()["CfnServiceRole"]
    assert role["Properties"]["RoleName"] == "ai-daily-cfn-service"
    (trust,) = role["Properties"]["AssumeRolePolicyDocument"]["Statement"]
    assert trust["Principal"]["Service"] == "cloudformation.amazonaws.com"


def test_service_role_has_no_s3_actions():
    """服务角色不再直接管理状态桶（桶已移至本栈 Resources），不应有 s3:* 语句。"""
    statements = list(_statements(_resources()["CfnServiceRole"]))
    s3_actions = {a for s in statements for a in _as_list(s["Action"]) if a.startswith("s3:")}
    assert s3_actions == set(), f"服务角色不应有 S3 动作，但发现: {s3_actions}"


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


def test_public_reader_may_only_get_public_objects_through_one_distribution():
    template = load_template(CI_PATH.read_text(encoding="utf-8"))
    policy = template["Resources"]["PublicReaderPolicy"]
    # 没给分发 ID 时不建桶策略
    assert template["Conditions"][policy["Condition"]] == {
        "Fn::Not": [{"Fn::Equals": [{"Ref": "PublicReaderDistributionId"}, ""]}]
    }
    assert policy["Properties"]["Bucket"] == {"Ref": "StateBucket"}
    (statement,) = policy["Properties"]["PolicyDocument"]["Statement"]
    assert statement == {
        "Effect": "Allow",
        "Principal": {"Service": "cloudfront.amazonaws.com"},
        "Action": "s3:GetObject",
        "Resource": {"Fn::Sub": "${StateBucket.Arn}/public/*"},
        "Condition": {
            "StringEquals": {
                "AWS:SourceArn": {
                    "Fn::Sub": "arn:aws:cloudfront::${AWS::AccountId}:distribution/${PublicReaderDistributionId}"
                }
            }
        },
    }
