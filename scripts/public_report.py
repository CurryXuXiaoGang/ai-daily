#!/usr/bin/env python3
"""撤下或重新公开某一天的公开版早报（本机用管理员身份运行）。

    uv run --frozen python scripts/public_report.py takedown 2027-01-02 --bucket <状态桶>
    uv run --frozen python scripts/public_report.py republish 2027-01-02 --bucket <状态桶>

`--bucket` 缺省取环境变量 STATE_BUCKET；区域取 AWS_DEFAULT_REGION。两条命令都可重复执行。
"""
import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src import public_report, state_sync  # noqa: E402

COMMANDS = {
    "takedown": (public_report.takedown, "已撤下"),
    "republish": (public_report.republish, "已解除撤下"),
}


def _date(text: str) -> str:
    return date.fromisoformat(text).isoformat()


def main(argv=None, client=None) -> int:
    parser = argparse.ArgumentParser(description="撤下 / 重新公开公开版早报")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("date", type=_date, help="YYYY-MM-DD（北京时间）")
    parser.add_argument("--bucket", default=state_sync.state_bucket())
    args = parser.parse_args(argv)
    if not args.bucket:
        parser.error("没有桶名：传 --bucket 或设置 STATE_BUCKET")

    action, done = COMMANDS[args.command]
    action(client or state_sync._client(), args.bucket, args.date)
    print(f"{done}: {args.date}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
