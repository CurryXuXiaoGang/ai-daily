#!/usr/bin/env python3
"""根据 config.json 渲染 systemd 单元模板。

被 scripts/install.sh 调用。本身不直接读环境，需要的运行时参数（user/group/uv 路径）
通过 CLI 注入，便于 install.sh 处理 sudo 场景。
"""
import argparse
import json
import sys
from pathlib import Path


def timezone_name(hours) -> str:
    """timezone_hours（整数小时偏移）→ systemd 可识别的时区名。

    应用按 timezone_hours 解释 push_cron，OnCalendar 必须带同一时区，否则
    systemd 会按服务器系统时区（AWS 默认 UTC）触发，早/晚报会错位。
    """
    if isinstance(hours, bool) or not isinstance(hours, int) or not -12 <= hours <= 14:
        raise ValueError(
            f"schedule.timezone_hours 必须是 -12~14 的整数小时偏移: {hours!r}"
        )
    if hours == 0:
        return "UTC"
    # IANA 的 Etc/GMT 符号与常规相反：UTC+8 写作 Etc/GMT-8
    return f"Etc/GMT{-hours:+d}"


def fetch_trigger(schedule: dict):
    """抓取任务的触发方式：("cron", [表达式…]) 或 ("interval", 分钟)。二者必须且只能配一个。"""
    cron = schedule.get("fetch_cron")
    interval = schedule.get("fetch_interval_minutes")
    if (cron is None) == (interval is None):
        raise ValueError(
            "schedule.fetch_cron 与 schedule.fetch_interval_minutes 必须且只能配一个"
        )
    if cron is not None:
        if not cron:
            raise ValueError(
                "schedule.fetch_cron 不能为空（要按间隔抓取请改配 fetch_interval_minutes）"
            )
        return "cron", cron
    return "interval", interval


def cron_to_oncalendar(expr: str, timezone_hours=None) -> str:
    """5 段 cron 表达式 → systemd OnCalendar 字符串。

    本项目 push_cron 只用到 minute/hour，其他位必须为 `*`。
    遇到不支持的语法直接报错，避免静默生成错误的 timer。
    timezone_hours 为 None 时不加时区后缀，按系统时区触发（应用此时同样自动检测系统时区）。
    """
    parts = expr.split()
    if len(parts) != 5:
        raise ValueError(f"无效 cron 表达式（必须 5 段）: {expr}")
    minute, hour, dom, mon, dow = parts
    for label, val in [("day-of-month", dom), ("month", mon), ("day-of-week", dow)]:
        if val != "*":
            raise ValueError(f"暂不支持非 * 的 {label} 字段: {expr}")
    try:
        m, h = int(minute), int(hour)
    except ValueError as e:
        raise ValueError(f"minute/hour 必须是整数: {expr}") from e
    if not (0 <= m <= 59 and 0 <= h <= 23):
        raise ValueError(f"minute/hour 越界: {expr}")
    calendar = f"*-*-* {h:02d}:{m:02d}:00"
    if timezone_hours is None:
        return calendar
    return f"{calendar} {timezone_name(timezone_hours)}"


def render(template_path: Path, variables: dict) -> str:
    text = template_path.read_text(encoding="utf-8")
    for key, val in variables.items():
        text = text.replace(f"{{{{{key}}}}}", str(val))
    return text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-dir", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--group", required=True)
    parser.add_argument("--uv-bin", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--only-feedback",
        action="store_true",
        help="只渲染反馈服务与同步定时器（Lightsail 部署用，不要求 fetch/push 的调度配置）",
    )
    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    template_dir = project_dir / "systemd"

    config_path = project_dir / "config.json"
    with open(config_path, "r", encoding="utf-8") as f:
        config = json.load(f)

    feedback_enabled = config.get("feedback", {}).get("enabled", False)

    log_retention = config.get("log", {}).get("retention_days", 7)
    if not isinstance(log_retention, int) or log_retention <= 0:
        raise ValueError(f"log.retention_days 必须是正整数: {log_retention}")

    common = {
        "PROJECT_DIR": str(project_dir),
        "USER": args.user,
        "GROUP": args.group,
        "UV_BIN": args.uv_bin,
    }

    summary = []
    if args.only_feedback:
        if not feedback_enabled:
            print("❌ --only-feedback 需要 config.feedback.enabled 为 true", file=sys.stderr)
            return 2
        renderings = [
            ("dnews-feedback.service.tmpl", "dnews-feedback.service", {}),
            ("dnews-feedback-sync.service.tmpl", "dnews-feedback-sync.service", {}),
            ("dnews-feedback-sync.timer.tmpl", "dnews-feedback-sync.timer", {}),
            ("journald-dnews.conf.tmpl", "journald-dnews.conf",
             {"LOG_RETENTION_DAYS": log_retention}),
        ]
        summary.append("  反馈机器人  → 常驻服务 dnews-feedback.service（Restart=always）")
        summary.append("  同步定时器  → 每 10 分钟（S3 fetch 文件 + git pull）")
        summary.append(f"  日志保留    → {log_retention} 天")
    else:
        timezone_hours = config["schedule"].get("timezone_hours")
        fetch_mode, fetch_value = fetch_trigger(config["schedule"])
        if fetch_mode == "cron":
            fetch_lines = "\n".join(
                f"OnCalendar={cron_to_oncalendar(c, timezone_hours)}" for c in fetch_value
            )
            fetch_summary = [
                f"  fetch '{c}' → {line}"
                for c, line in zip(fetch_value, fetch_lines.split("\n"))
            ]
        else:
            if not isinstance(fetch_value, int) or fetch_value <= 0:
                raise ValueError(f"fetch_interval_minutes 必须是正整数: {fetch_value}")
            fetch_lines = f"OnActiveSec=1s\nOnUnitActiveSec={fetch_value}min"
            fetch_summary = [
                f"  fetch 间隔  → 每 {fetch_value} 分钟（间隔触发，从上次完成开始计时）"
            ]

        push_crons = config["schedule"]["push_cron"]
        if not push_crons:
            raise ValueError("config.schedule.push_cron 不能为空")
        push_lines = "\n".join(
            f"OnCalendar={cron_to_oncalendar(c, timezone_hours)}" for c in push_crons
        )

        renderings = [
            ("dnews-fetch.service.tmpl", "dnews-fetch.service", {}),
            ("dnews-fetch.timer.tmpl",   "dnews-fetch.timer",
             {"FETCH_TIMER_LINES": fetch_lines}),
            ("dnews-push.service.tmpl",  "dnews-push.service", {}),
            ("dnews-push.timer.tmpl",    "dnews-push.timer",
             {"PUSH_ONCALENDAR_LINES": push_lines}),
            ("journald-dnews.conf.tmpl", "journald-dnews.conf",
             {"LOG_RETENTION_DAYS": log_retention}),
        ]
        if feedback_enabled:
            renderings.append(
                ("dnews-feedback.service.tmpl", "dnews-feedback.service", {})
            )

        summary.extend(fetch_summary)
        for c, line in zip(push_crons, push_lines.split("\n")):
            summary.append(f"  push '{c}' → {line}")
        summary.append(f"  日志保留    → {log_retention} 天")
        if feedback_enabled:
            summary.append("  反馈机器人  → 常驻服务 dnews-feedback.service（Restart=always）")

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"📂 输出目录: {output_dir}")
    for tpl_name, out_name, extra in renderings:
        tpl_path = template_dir / tpl_name
        if not tpl_path.exists():
            print(f"❌ 模板不存在: {tpl_path}", file=sys.stderr)
            return 2
        rendered = render(tpl_path, {**common, **extra})
        (output_dir / out_name).write_text(rendered, encoding="utf-8")
        print(f"  ✓ {out_name}")

    print("\n生成参数:")
    for line in summary:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
