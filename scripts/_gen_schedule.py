#!/usr/bin/env python3
"""根据 config.json 的 schedule 渲染 CloudFormation 模板里的 EventBridge Scheduler 调度。

与 _gen_units.py 同一思路：config.json 是调度的唯一来源。push 靠 push_cron 判断早/晚报，
调度时间与它错位会让早晚报互换。被 .github/workflows/deploy-fargate.yml 调用。
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _gen_units import fetch_trigger, timezone_name  # noqa: E402

SCHEDULES_MARKER = "  # {{SCHEDULES}}"

_BLOCK = """\
  {logical_id}:
    Type: AWS::Scheduler::Schedule
    Properties:
      Name: {name}
      Description: {description}
      State: !If [SchedulesOn, ENABLED, DISABLED]
      FlexibleTimeWindow:
        Mode: "OFF"
      ScheduleExpression: "{expression}"
{timezone_line}      Target:
        Arn: !Sub arn:aws:ecs:${{AWS::Region}}:${{AWS::AccountId}}:cluster/${{ClusterName}}
        RoleArn: !GetAtt SchedulerRole.Arn
        Input: '{input_json}'
        EcsParameters:
          TaskDefinitionArn: !Ref TaskDefinition
          TaskCount: 1
          LaunchType: FARGATE
          PlatformVersion: LATEST
          NetworkConfiguration:
            AwsvpcConfiguration:
              AssignPublicIp: ENABLED
              Subnets: !Ref SubnetIds
              SecurityGroups:
                - !Ref TaskSecurityGroupId
"""


def fetch_rate(minutes) -> str:
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        raise ValueError(f"fetch_interval_minutes 必须是正整数: {minutes!r}")
    unit = "minute" if minutes == 1 else "minutes"
    return f"rate({minutes} {unit})"


def push_cron_expression(expr: str) -> str:
    """5 段 cron → Scheduler 的 6 段 cron；只支持 minute/hour，其余位必须为 *。"""
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"无效 cron 表达式（必须 5 段）: {expr}")
    minute, hour, dom, mon, dow = parts
    for label, value in [("day-of-month", dom), ("month", mon), ("day-of-week", dow)]:
        if value != "*":
            raise ValueError(f"暂不支持非 * 的 {label} 字段: {expr}")
    try:
        m, h = int(minute), int(hour)
    except ValueError as exc:
        raise ValueError(f"minute/hour 必须是整数: {expr}") from exc
    if not (0 <= m <= 59 and 0 <= h <= 23):
        raise ValueError(f"minute/hour 越界: {expr}")
    return f"cron({m} {h} * * ? *)"


def schedule_timezone(hours) -> str:
    """timezone_hours 省略时按 UTC（容器系统时区即 UTC，应用同样按 UTC 解释 push_cron）。"""
    if hours is None:
        return "UTC"
    return timezone_name(hours)


def _block(logical_id, name, description, expression, command, timezone=None) -> str:
    timezone_line = (
        f'      ScheduleExpressionTimezone: "{timezone}"\n' if timezone else ""
    )
    override = {"containerOverrides": [{"name": "app", "command": [command]}]}
    return _BLOCK.format(
        logical_id=logical_id,
        name=name,
        description=description,
        expression=expression,
        timezone_line=timezone_line,
        input_json=json.dumps(override, separators=(",", ":")),
    )


def render_schedules(schedule: dict) -> str:
    push_crons = schedule.get("push_cron") or []
    if not push_crons:
        raise ValueError("config.schedule.push_cron 不能为空")
    timezone = schedule_timezone(schedule.get("timezone_hours"))
    blocks = []
    mode, trigger = fetch_trigger(schedule)
    if mode == "cron":
        for index, expr in enumerate(trigger, 1):
            blocks.append(
                _block(
                    f"FetchSchedule{index}",
                    f"ai-daily-fetch-{index}",
                    f"ai-daily fetch {expr}",
                    push_cron_expression(expr),
                    "fetch",
                    timezone,
                )
            )
    else:
        blocks.append(
            _block(
                "FetchSchedule",
                "ai-daily-fetch",
                "ai-daily fetch",
                fetch_rate(trigger),
                "fetch",
            )
        )
    for index, expr in enumerate(push_crons, 1):
        blocks.append(
            _block(
                f"PushSchedule{index}",
                f"ai-daily-push-{index}",
                f"ai-daily push {expr}",
                push_cron_expression(expr),
                "push",
                timezone,
            )
        )
    return "".join(blocks)


def render_template(template_text: str, schedule: dict) -> str:
    if template_text.count(SCHEDULES_MARKER + "\n") != 1 or template_text.count(SCHEDULES_MARKER) != 1:
        raise ValueError(f"模板里必须恰有一行调度标记: {SCHEDULES_MARKER!r}")
    return template_text.replace(SCHEDULES_MARKER + "\n", render_schedules(schedule))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--template", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)

    config = json.loads(Path(args.config).read_text(encoding="utf-8"))
    schedule = config["schedule"]
    rendered = render_template(Path(args.template).read_text(encoding="utf-8"), schedule)
    Path(args.output).write_text(rendered, encoding="utf-8")

    timezone = schedule_timezone(schedule.get("timezone_hours"))
    mode, trigger = fetch_trigger(schedule)
    if mode == "cron":
        for expr in trigger:
            print(f"fetch '{expr}' → {push_cron_expression(expr)} ({timezone})")
    else:
        print(f"fetch → {fetch_rate(trigger)}")
    for expr in schedule["push_cron"]:
        print(f"push '{expr}' → {push_cron_expression(expr)} ({timezone})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
