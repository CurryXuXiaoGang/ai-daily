#!/usr/bin/env python3
"""看最近一轮 fetch 跑完没有、结果如何：python scripts/last_fetch_round.py [--region R]

读 CloudWatch 日志组 /ecs/ai-daily，时间一律是 UTC。需要本机有读该日志组的 AWS 凭证。
"""
import argparse
import re
from datetime import datetime, timezone

LOG_GROUP = "/ecs/ai-daily"
SUMMARY_MARKERS = ("个订阅源", "抓取到", "新消息", "个批次评分")
FAILED_SOURCE = re.compile(r"获取失败 (.+?):")


def _clock(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%H:%M:%SZ")


def _read_stream(logs, group, stream):
    events, token = [], None
    while True:
        kwargs = {"logGroupName": group, "logStreamName": stream, "startFromHead": True}
        if token:
            kwargs["nextToken"] = token
        resp = logs.get_log_events(**kwargs)
        if not resp["events"]:
            return events
        events += [(e["timestamp"], e["message"]) for e in resp["events"]]
        token = resp["nextForwardToken"]


def _summarise(stream, events):
    messages = [m for _, m in events]
    lines = [f"最近一轮 fetch：{stream}（{_clock(events[0][0])} → {_clock(events[-1][0])}）"]
    errors = [m for m in messages if "❌" in m or "Traceback" in m]
    if errors:
        lines.append("状态：失败")
        lines += errors
    elif any("Fetch Job 完成" in m for m in messages):
        lines.append("状态：已完成")
    else:
        lines.append(
            f"状态：还没看到结束标志（最后一条日志 {_clock(events[-1][0])}）。"
            "容器输出按块缓冲，几分钟没有新行不代表结束，也不代表卡住"
        )
    lines += [m for m in messages if any(k in m for k in SUMMARY_MARKERS) or "Fetch Job 完成" in m]
    failed = [FAILED_SOURCE.search(m).group(1) for m in messages if "获取失败" in m and FAILED_SOURCE.search(m)]
    lines.append(f"获取失败 {len(failed)} 个" + (f": {', '.join(failed)}" if failed else ""))
    lines.append(f"评分警告 {sum('评分结果异常' in m for m in messages)} 条")
    return "\n".join(lines)


def run(logs, group=LOG_GROUP, scan=8):
    streams = logs.describe_log_streams(
        logGroupName=group, orderBy="LastEventTime", descending=True, limit=scan
    )["logStreams"]
    for stream in streams:
        name = stream["logStreamName"]
        events = _read_stream(logs, group, name)
        if any("Fetch Job |" in m for _, m in events):
            return _summarise(name, events)
    return f"最近 {len(streams)} 个日志流里没有找到 fetch 轮次（可以用 --scan 看更多）"


def main(argv=None):
    import boto3

    parser = argparse.ArgumentParser()
    parser.add_argument("--region")
    parser.add_argument("--scan", type=int, default=8, help="往回看多少个日志流")
    args = parser.parse_args(argv)
    print(run(boto3.client("logs", region_name=args.region), scan=args.scan))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
