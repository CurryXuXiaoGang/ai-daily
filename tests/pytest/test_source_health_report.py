"""沉默订阅源报告测试：build_report 是纯函数，直接喂健康记录、看返回的文本。
命令层（读文件、接 CLI）的用例在 test_main_cmd_silent_sources.py，这里补命令层够不到的边界。"""

import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.source_health_report import build_report

TODAY = date(2026, 12, 18)
HEADER_3_DAYS = "🔇 沉默订阅源报告：最近 3 天（2026-12-16 ~ 2026-12-18）"


def ok(title, entries):
    return {"title": title, "ok": True, "entries": entries}


def failed(title, error="http_500"):
    return {"title": title, "ok": False, "error": error}


def fetch_round(*feeds):
    return {"fetched_at": "2026-12-18T10:00:00+08:00", "feeds": list(feeds)}


def days_ago(n):
    return TODAY - timedelta(days=n)


def report(rounds_by_day, days=3):
    return build_report(rounds_by_day, TODAY, days).splitlines()


@pytest.mark.parametrize(
    "rounds_by_day",
    [
        pytest.param({}, id="没有任何记录"),
        pytest.param({days_ago(3): [fetch_round(ok("Blog", 1))]}, id="记录都在窗口之前"),
        pytest.param({days_ago(0): []}, id="窗口里的那天一轮都没有"),
    ],
)
def test_says_it_cannot_judge_when_the_window_has_no_records(rounds_by_day):
    assert report(rounds_by_day) == [
        HEADER_3_DAYS,
        "⚠️ 这个时间范围内没有任何健康记录，无法判断",
    ]


def test_window_includes_its_first_day_and_excludes_the_day_before_it():
    # 窗口是 12-16 ~ 12-18：12-16 当天的产出算窗口内，12-15 的不算
    on_first_day = {
        days_ago(2): [fetch_round(ok("Blog", 1))],
        days_ago(1): [fetch_round(ok("Blog", 0))],
        days_ago(0): [fetch_round(ok("Blog", 0))],
    }
    day_before = {
        days_ago(3): [fetch_round(ok("Blog", 1))],
        days_ago(2): [fetch_round(ok("Blog", 0))],
        days_ago(1): [fetch_round(ok("Blog", 0))],
        days_ago(0): [fetch_round(ok("Blog", 0))],
    }

    assert report(on_first_day)[1] == "✅ 没有沉默订阅源：记录覆盖的 3 天里所有订阅源都有过产出"
    assert report(day_before) == [
        HEADER_3_DAYS,
        "⚠️ 成功但没产出（1）",
        "  - Blog：最后一次产出 2026-12-15",
    ]


def test_source_that_failed_in_one_round_and_was_empty_in_another_is_not_always_failing():
    rounds_by_day = {
        days_ago(2): [fetch_round(failed("Mixed Blog"))],
        days_ago(1): [fetch_round(ok("Mixed Blog", 0))],
        days_ago(0): [fetch_round(failed("Mixed Blog"))],
    }

    assert report(rounds_by_day) == [
        HEADER_3_DAYS,
        "⚠️ 成功但没产出（1）",
        "  - Mixed Blog：记录范围内没有产出过",
    ]


def test_source_that_produced_in_only_one_round_of_a_day_is_not_silent():
    rounds_by_day = {
        days_ago(2): [fetch_round(ok("Blog", 0))],
        days_ago(1): [
            fetch_round(ok("Blog", 0)),
            fetch_round(ok("Blog", 2)),
            fetch_round(failed("Blog")),
        ],
        days_ago(0): [fetch_round(ok("Blog", 0))],
    }

    assert report(rounds_by_day)[1:] == [
        "✅ 没有沉默订阅源：记录覆盖的 3 天里所有订阅源都有过产出"
    ]


def test_each_group_is_counted_and_sorted_by_title():
    rounds_by_day = {
        days_ago(0): [
            fetch_round(
                failed("b-down"),
                ok("z-quiet", 0),
                failed("a-down"),
                ok("m-quiet", 0),
                ok("Healthy", 3),
            )
        ],
        days_ago(1): [fetch_round(failed("b-down"), failed("a-down"))],
        days_ago(2): [fetch_round(failed("a-down"))],
    }

    assert report(rounds_by_day)[1:] == [
        "❌ 每轮都失败（2）",
        "  - a-down：记录范围内没有产出过",
        "  - b-down：记录范围内没有产出过",
        "⚠️ 成功但没产出（2）",
        "  - m-quiet：记录范围内没有产出过",
        "  - z-quiet：记录范围内没有产出过",
    ]


def test_last_produced_is_the_latest_day_regardless_of_record_order():
    # 字典里把最新的一天放在最前面，"最后一次产出"仍然取日期最大的那天
    rounds_by_day = {
        days_ago(5): [fetch_round(ok("Blog", 1))],
        days_ago(0): [fetch_round(ok("Blog", 0))],
        days_ago(1): [fetch_round(ok("Blog", 0))],
        days_ago(2): [fetch_round(ok("Blog", 0))],
        days_ago(9): [fetch_round(ok("Blog", 4))],
        days_ago(7): [fetch_round(ok("Blog", 2))],
    }

    assert report(rounds_by_day)[-1] == "  - Blog：最后一次产出 2026-12-13"


def test_source_that_only_appears_before_the_window_is_not_reported():
    # 订阅源后来从配置里去掉了：窗口里没有它的记录，不该被报成沉默
    rounds_by_day = {
        days_ago(6): [fetch_round(ok("Removed Blog", 0), ok("Blog", 1))],
        days_ago(2): [fetch_round(ok("Blog", 1))],
        days_ago(1): [fetch_round(ok("Blog", 1))],
        days_ago(0): [fetch_round(ok("Blog", 1))],
    }

    assert "Removed Blog" not in "\n".join(report(rounds_by_day))


def test_day_without_any_round_does_not_count_as_covered():
    rounds_by_day = {
        days_ago(2): [],
        days_ago(1): [],
        days_ago(0): [fetch_round(ok("Quiet Blog", 0))],
    }

    assert report(rounds_by_day) == [
        HEADER_3_DAYS,
        "⚠️ 记录只有 1 天，不足 3 天，下面只覆盖这 1 天",
        "⚠️ 成功但没产出（1）",
        "  - Quiet Blog：记录范围内没有产出过",
    ]
