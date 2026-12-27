"""应用栈模板测试：只做静态断言，不连 AWS"""

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_schedule  # noqa: E402
from tests.pytest.cfn_helpers import load_template  # noqa: E402

TEMPLATE_PATH = REPO_ROOT / "deploy" / "fargate" / "template.yaml"
SCHEDULE = {
    "fetch_interval_minutes": 60,
    "push_cron": ["0 8 * * *", "0 17 * * *"],
    "timezone_hours": 8,
}


def _text():
    return TEMPLATE_PATH.read_text(encoding="utf-8")


def _template():
    return load_template(_text())


def _statements(resource):
    props = resource["Properties"]
    for policy in props.get("Policies", []):
        yield from policy["PolicyDocument"]["Statement"]


def _as_list(value):
    return value if isinstance(value, list) else [value]


def test_parameters_are_the_contract_with_the_workflow():
    assert set(_template()["Parameters"]) == {
        "ImageTag", "SchedulesEnabled", "RepositoryName", "ClusterName",
        "TaskSecurityGroupId", "SubnetIds", "StateBucketName", "CommonSecretArn",
        "LambdaFunctionName",
    }
    params = _template()["Parameters"]
    assert params["SchedulesEnabled"]["Default"] == "false"
    assert params["SubnetIds"]["Type"] == "CommaDelimitedList"
    assert params["LambdaFunctionName"]["Default"] == "ai-daily-create-github-issue"


def test_state_bucket_is_not_in_app_template():
    """状态桶已移到管理员栈，应用栈不再创建它。"""
    resources = _template()["Resources"]
    assert "StateBucket" not in resources


def test_schedule_marker_appears_exactly_once():
    assert _text().count(_gen_schedule.SCHEDULES_MARKER) == 1


def test_log_group_is_dedicated_with_30_day_retention():
    props = _template()["Resources"]["LogGroup"]["Properties"]
    assert props["LogGroupName"] == "/ecs/ai-daily"
    assert props["RetentionInDays"] == 30


def test_task_definition_shape():
    props = _template()["Resources"]["TaskDefinition"]["Properties"]
    assert props["RuntimePlatform"]["CpuArchitecture"] == "ARM64"
    assert props["Cpu"] == "512" and props["Memory"] == "1024"
    assert props["NetworkMode"] == "awsvpc"
    assert props["RequiresCompatibilities"] == ["FARGATE"]
    (container,) = props["ContainerDefinitions"]
    assert container["Name"] == "app"
    assert container["LogConfiguration"]["Options"]["awslogs-group"] == {"Ref": "LogGroup"}


def test_only_the_secrets_fargate_needs_are_injected():
    (container,) = _template()["Resources"]["TaskDefinition"]["Properties"]["ContainerDefinitions"]
    # Only DISCORD_WEBHOOK_URL in secrets (from CommonSecretArn JSON key)
    assert {s["Name"] for s in container["Secrets"]} == {"DISCORD_WEBHOOK_URL"}
    # No APP_CONFIG_JSON and no DISCORD_BOT_TOKEN
    assert "APP_CONFIG_JSON" not in json.dumps(container)
    assert "DISCORD_BOT_TOKEN" not in json.dumps(container)
    # Environment has STATE_BUCKET and AWS_DEFAULT_REGION
    assert {e["Name"] for e in container["Environment"]} == {"STATE_BUCKET", "AWS_DEFAULT_REGION"}
    aws_default_region = next(e for e in container["Environment"] if e["Name"] == "AWS_DEFAULT_REGION")
    assert aws_default_region["Value"] == {"Ref": "AWS::Region"}
    # STATE_BUCKET value is the parameter
    state_bucket_env = next(e for e in container["Environment"] if e["Name"] == "STATE_BUCKET")
    assert state_bucket_env["Value"] == {"Ref": "StateBucketName"}


def test_roles_are_new_and_scoped():
    resources = _template()["Resources"]
    execution = json.dumps(list(_statements(resources["ExecutionRole"])))
    assert "CommonSecretArn" in execution
    # Old params must NOT appear
    assert "ConfigSecretArn" not in execution
    assert "EnvSecretArn" not in execution
    task = json.dumps(list(_statements(resources["TaskRole"])))
    assert "CommonSecretArn" in task and "news-data/*" in task
    assert "feedback/" not in task


def test_task_role_s3_permissions_are_exactly_these():
    statements = list(_statements(_template()["Resources"]["TaskRole"]))
    grants = {}
    listable = None
    for s in statements:
        for action in _as_list(s["Action"]):
            if action == "s3:ListBucket":
                listable = s["Condition"]["StringLike"]["s3:prefix"]
            elif action.startswith("s3:"):
                for resource in _as_list(s["Resource"]):
                    path = resource["Fn::Sub"].split("${StateBucketName}/")[1]
                    grants.setdefault(path, set()).add(action)
    assert grants == {
        "news-data/*": {"s3:GetObject", "s3:PutObject"},
        "config/config.json": {"s3:GetObject"},
        "public/daily/*": {"s3:GetObject", "s3:PutObject"},
    }
    assert listable == ["news-data/*", "public/daily/*", "takedown/daily/*"]


def test_no_inline_policy_uses_a_bare_wildcard_resource():
    for resource in _template()["Resources"].values():
        for statement in _statements(resource):
            assert "*" not in _as_list(statement["Resource"])


def test_scheduler_role_is_scoped_to_this_cluster_and_these_roles():
    role = _template()["Resources"]["SchedulerRole"]
    trust = role["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    assert trust["Principal"]["Service"] == "scheduler.amazonaws.com"
    text = json.dumps(list(_statements(role)))
    assert "ecs:RunTask" in text and "iam:PassRole" in text
    assert "ClusterName" in text and "task-definition/ai-daily" in text


def test_aidaily_user_has_exactly_the_documented_permissions():
    user = _template()["Resources"]["AidailyUser"]
    assert user["Properties"]["UserName"] == "aidaily"
    statements = list(_statements(user))
    actions = {a for s in statements for a in _as_list(s["Action"])}
    assert actions == {
        "lambda:InvokeFunction", "s3:GetObject", "s3:PutObject",
        "s3:ListBucket", "secretsmanager:GetSecretValue",
    }
    text = json.dumps(statements)
    assert "LambdaFunctionName" in text
    assert "feedback/*" in text and "news-data/*" in text
    # config/config.json GetObject
    assert "config/config.json" in text
    (listing,) = [s for s in statements if s["Action"] == "s3:ListBucket"]
    # GetObject 对不存在的 key 要返回 404 而不是 403，需要不带前缀条件的 ListBucket
    assert "Condition" not in listing
    # Only one secret resource (CommonSecretArn)
    secrets = [s for s in statements if s["Action"] == "secretsmanager:GetSecretValue"][0]
    assert secrets["Resource"] == {"Ref": "CommonSecretArn"}


def test_rendered_template_contains_the_schedules():
    rendered = _gen_schedule.render_template(_text(), SCHEDULE)
    resources = load_template(rendered)["Resources"]
    assert {"FetchSchedule", "PushSchedule1", "PushSchedule2"} <= set(resources)
    assert _gen_schedule.SCHEDULES_MARKER not in rendered
    for name in ("FetchSchedule", "PushSchedule1", "PushSchedule2"):
        assert resources[name]["Type"] == "AWS::Scheduler::Schedule"
    assert "SchedulesOn" in load_template(rendered)["Conditions"]


def test_outputs():
    assert set(_template()["Outputs"]) == {"TaskDefinitionArn"}
