"""_gen_schedule 测试：调度必须来自 config.json（push 靠 push_cron 判早晚报）"""

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_schedule  # noqa: E402
from tests.pytest.cfn_helpers import load_template  # noqa: E402

CFG = {
    "fetch_interval_minutes": 60,
    "push_cron": ["0 8 * * *", "0 17 * * *"],
    "timezone_hours": 8,
}


class TestFetchRate:
    def test_plural(self):
        assert _gen_schedule.fetch_rate(60) == "rate(60 minutes)"

    def test_singular_for_one_minute(self):
        assert _gen_schedule.fetch_rate(1) == "rate(1 minute)"

    @pytest.mark.parametrize("value", [0, -5, "60", True, 5.5, None])
    def test_invalid_values_rejected(self, value):
        with pytest.raises(ValueError, match="fetch_interval_minutes"):
            _gen_schedule.fetch_rate(value)


class TestPushCronExpression:
    def test_converts_to_scheduler_cron(self):
        assert _gen_schedule.push_cron_expression("0 8 * * *") == "cron(0 8 * * ? *)"
        assert _gen_schedule.push_cron_expression("30 17 * * *") == "cron(30 17 * * ? *)"

    @pytest.mark.parametrize(
        "expr", ["0 8 * *", "0 8 1 * *", "0 8 * 1 *", "0 8 * * 1", "x 8 * * *", "60 8 * * *", "0 24 * * *"]
    )
    def test_unsupported_expressions_rejected(self, expr):
        with pytest.raises(ValueError):
            _gen_schedule.push_cron_expression(expr)


class TestScheduleTimezone:
    @pytest.mark.parametrize(
        "hours, expected", [(8, "Etc/GMT-8"), (0, "UTC"), (-5, "Etc/GMT+5"), (None, "UTC")]
    )
    def test_mapping(self, hours, expected):
        assert _gen_schedule.schedule_timezone(hours) == expected

    def test_invalid_hours_rejected(self):
        with pytest.raises(ValueError, match="timezone_hours"):
            _gen_schedule.schedule_timezone(5.5)


class TestRenderSchedules:
    def _resources(self, schedule=CFG):
        text = "Resources:\n" + _gen_schedule.render_schedules(schedule)
        return load_template(text)["Resources"]

    def test_one_fetch_and_one_push_per_cron_entry(self):
        assert list(self._resources()) == ["FetchSchedule", "PushSchedule1", "PushSchedule2"]

    def test_fetch_schedule(self):
        props = self._resources()["FetchSchedule"]["Properties"]
        assert props["ScheduleExpression"] == "rate(60 minutes)"
        assert "ScheduleExpressionTimezone" not in props
        assert props["State"] == {"Fn::If": ["SchedulesOn", "ENABLED", "DISABLED"]}
        assert props["FlexibleTimeWindow"] == {"Mode": "OFF"}
        override = json.loads(props["Target"]["Input"])
        assert override == {"containerOverrides": [{"name": "app", "command": ["fetch"]}]}

    def test_push_schedules_carry_cron_and_timezone(self):
        resources = self._resources()
        first = resources["PushSchedule1"]["Properties"]
        second = resources["PushSchedule2"]["Properties"]
        assert first["ScheduleExpression"] == "cron(0 8 * * ? *)"
        assert second["ScheduleExpression"] == "cron(0 17 * * ? *)"
        assert first["ScheduleExpressionTimezone"] == "Etc/GMT-8"
        assert json.loads(first["Target"]["Input"])["containerOverrides"][0]["command"] == ["push"]

    def test_target_wiring(self):
        target = self._resources()["FetchSchedule"]["Properties"]["Target"]
        assert target["RoleArn"] == {"Fn::GetAtt": ["SchedulerRole", "Arn"]}
        ecs = target["EcsParameters"]
        assert ecs["TaskDefinitionArn"] == {"Ref": "TaskDefinition"}
        assert ecs["LaunchType"] == "FARGATE"
        vpc = ecs["NetworkConfiguration"]["AwsvpcConfiguration"]
        assert vpc["AssignPublicIp"] == "ENABLED"
        assert vpc["Subnets"] == {"Ref": "SubnetIds"}
        assert vpc["SecurityGroups"] == [{"Ref": "TaskSecurityGroupId"}]

    def test_missing_timezone_means_utc(self):
        schedule = {"fetch_interval_minutes": 30, "push_cron": ["0 8 * * *"]}
        push = self._resources(schedule)["PushSchedule1"]["Properties"]
        assert push["ScheduleExpressionTimezone"] == "UTC"

    def test_empty_push_cron_rejected(self):
        with pytest.raises(ValueError, match="push_cron"):
            _gen_schedule.render_schedules({"fetch_interval_minutes": 60, "push_cron": []})


class TestRenderTemplate:
    TEMPLATE = "Resources:\n  Foo:\n    Type: AWS::SNS::Topic\n" + _gen_schedule.SCHEDULES_MARKER + "\nOutputs: {}\n"

    def test_marker_is_replaced(self):
        rendered = _gen_schedule.render_template(self.TEMPLATE, CFG)
        assert _gen_schedule.SCHEDULES_MARKER not in rendered
        resources = load_template(rendered)["Resources"]
        assert set(resources) == {"Foo", "FetchSchedule", "PushSchedule1", "PushSchedule2"}

    def test_missing_marker_is_an_error(self):
        with pytest.raises(ValueError, match="标记"):
            _gen_schedule.render_template("Resources: {}\n", CFG)

    def test_duplicate_marker_is_an_error(self):
        text = self.TEMPLATE + _gen_schedule.SCHEDULES_MARKER + "\n"
        with pytest.raises(ValueError, match="标记"):
            _gen_schedule.render_template(text, CFG)


def test_main_writes_rendered_template(tmp_path, capsys):
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"schedule": CFG}))
    template = tmp_path / "template.yaml"
    template.write_text(TestRenderTemplate.TEMPLATE)
    output = tmp_path / "out.yaml"
    code = _gen_schedule.main(
        ["--config", str(config), "--template", str(template), "--output", str(output)]
    )
    assert code == 0
    assert "PushSchedule2" in output.read_text()
    assert "Etc/GMT-8" in capsys.readouterr().out
