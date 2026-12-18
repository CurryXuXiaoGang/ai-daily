"""last_fetch_round 测试：从 CloudWatch 日志里找出最近一轮 fetch，说明它跑完没有、结果如何"""

import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import last_fetch_round  # noqa: E402


def ms(hour, minute, second=0):
    return int(datetime(2026, 12, 18, hour, minute, second, tzinfo=timezone.utc).timestamp() * 1000)


class FakeLogs:
    """boto3 logs 客户端里这里用到的两个方法，返回形状照 boto3 文档：
    get_log_events 每页 2 条，读到末尾时返回空 events 和原样的 nextForwardToken。"""

    PAGE = 2

    def __init__(self, streams):
        self.streams = streams  # {名字: [(时间戳 ms, 消息), ...]}

    def describe_log_streams(self, logGroupName, orderBy, descending, limit):
        assert orderBy == "LastEventTime" and descending is True
        ordered = sorted(self.streams.items(), key=lambda kv: kv[1][-1][0], reverse=True)
        return {
            "logStreams": [
                {"logStreamName": name, "lastEventTimestamp": events[-1][0]}
                for name, events in ordered[:limit]
            ]
        }

    def get_log_events(self, logGroupName, logStreamName, startFromHead, nextToken=None, limit=10000):
        events = self.streams[logStreamName]
        start = int(nextToken.split("/")[1]) if nextToken else 0
        page = events[start : start + self.PAGE][:limit]
        token = f"f/{start + len(page)}" if page else nextToken
        return {
            "events": [{"timestamp": t, "message": m} for t, m in page],
            "nextForwardToken": token,
        }


FINISHED_ROUND = [
    (ms(2, 29, 39), "⬇️ 已从 s3://bucket/config/config.json 下载 config.json 到 config.json"),
    (ms(2, 29, 39), "🚀 AI每日资讯推送系统"),
    (ms(2, 29, 45), "🔄 Fetch Job | 2026-12-18 10:29:45"),
    (ms(2, 29, 45), "📂 共 370 个订阅源"),
    (ms(2, 30, 10), "⚠️ 获取失败 傅盛(@FuSheng_0306): "),
    (ms(2, 31, 0), "📥 抓取到 553 条原始消息"),
    (ms(2, 31, 1), "🆕 新消息 108 条 | 链接数：714"),
    (ms(2, 31, 2), "📦 分成 2 个批次评分 (共 108 条)"),
    (ms(2, 33, 0), "⚠️ 批次1 评分结果异常: 输入106, 返回106, 匹配104, 未评分链接(2): ['a', 'b']"),
    (ms(2, 34, 30), "✅ Fetch Job 完成 | 新消息: 108 条 | 热点: 0 条"),
    (ms(2, 34, 38), "⬆️ 向 s3://bucket/news-data/ 上传 2 个文件"),
]


def test_finished_round_is_summarised_with_failures_and_scoring_warnings():
    logs = FakeLogs({"app/app/aaa": FINISHED_ROUND})

    out = last_fetch_round.run(logs, "/ecs/ai-daily")

    assert "app/app/aaa" in out
    assert "02:29:39Z" in out and "02:34:38Z" in out
    assert "已完成" in out
    assert "共 370 个订阅源" in out
    assert "抓取到 553 条" in out
    assert "分成 2 个批次评分" in out
    assert "Fetch Job 完成 | 新消息: 108 条 | 热点: 0 条" in out
    assert "获取失败 1 个: 傅盛(@FuSheng_0306)" in out
    assert "评分警告 1 条" in out


PUSH_ROUND = [
    (ms(9, 0, 1), "🚀 AI每日资讯推送系统"),
    (ms(9, 0, 3), "📤 Push Job | 2026-12-18 17:00:03"),
    (ms(9, 2, 40), "✅ Push Job 完成 | 推送条目: 12"),
]


def test_push_run_newer_than_the_fetch_round_is_skipped():
    logs = FakeLogs({"app/app/fetch": FINISHED_ROUND, "app/app/push": PUSH_ROUND})

    out = last_fetch_round.run(logs, "/ecs/ai-daily")

    assert "app/app/fetch" in out
    assert "app/app/push" not in out


RUNNING_ROUND = FINISHED_ROUND[:4]  # 到「共 370 个订阅源」为止，后面的输出还在缓冲区里


def test_round_without_finish_marker_is_not_reported_as_done_or_failed():
    logs = FakeLogs({"app/app/running": RUNNING_ROUND})

    out = last_fetch_round.run(logs, "/ecs/ai-daily")

    assert "状态：已完成" not in out and "状态：失败" not in out
    assert "还没看到结束标志" in out
    assert "最后一条日志 02:29:45Z" in out
    assert "缓冲" in out


def test_round_with_error_marker_is_reported_failed_with_the_error_line():
    crashed = FINISHED_ROUND[:4] + [
        (ms(2, 31, 0), "❌ Fetch Job 失败: boom"),
        (ms(2, 31, 0), "Traceback (most recent call last):"),
    ]
    logs = FakeLogs({"app/app/crashed": crashed})

    out = last_fetch_round.run(logs, "/ecs/ai-daily")

    assert "状态：失败" in out
    assert "❌ Fetch Job 失败: boom" in out
    assert "还没看到结束标志" not in out


def test_no_fetch_round_in_recent_streams_says_so():
    logs = FakeLogs({"app/app/push": PUSH_ROUND})

    out = last_fetch_round.run(logs, "/ecs/ai-daily")

    assert "没有找到 fetch 轮次" in out
