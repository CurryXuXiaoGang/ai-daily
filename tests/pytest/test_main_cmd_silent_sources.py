"""沉默订阅源报告命令：读健康记录，打印最近 N 天每轮都没产出条目的订阅源"""

import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import cmd_silent_sources
from src.storage import append_source_health, get_health_file

TZ = timezone(timedelta(hours=8))
TODAY = date(2026, 12, 18)
NOW = datetime(2026, 12, 18, 12, 0, tzinfo=TZ)


def ok(title, entries):
    return {"title": title, "ok": True, "entries": entries}


def failed(title, error="http_500"):
    return {"title": title, "ok": False, "error": error}


@pytest.fixture
def record(tmp_path, monkeypatch):
    """往 news-data 里写一轮健康记录（用真实的写入函数，格式不会和生产端漂移）"""
    monkeypatch.chdir(tmp_path)

    def _record(day: date, feeds, hour=10):
        fetched_at = datetime(day.year, day.month, day.day, hour, 0, tzinfo=TZ)
        append_source_health(get_health_file(day), fetched_at, feeds)

    return _record


def days_ago(n):
    return TODAY - timedelta(days=n)


@pytest.mark.asyncio
async def test_always_failing_and_succeeded_but_empty_sources_are_listed_in_separate_groups(
    sample_config, record, capsys
):
    # 窗口外（4 天前）Broken Blog 还产出过条目；Quiet Blog 在记录里从没产出过
    record(days_ago(4), [ok("Broken Blog", 2), ok("Quiet Blog", 0), ok("Healthy Blog", 1)])
    for n in (2, 1, 0):
        record(
            days_ago(n),
            [failed("Broken Blog"), ok("Quiet Blog", 0), ok("Healthy Blog", 1)],
        )

    rc = await cmd_silent_sources(sample_config, now=NOW)

    out = capsys.readouterr().out
    assert rc == 0
    assert "Healthy Blog" not in out
    failing_at = out.index("每轮都失败")
    quiet_at = out.index("成功但没产出")
    assert failing_at < out.index("Broken Blog") < quiet_at
    assert quiet_at < out.index("Quiet Blog")
    assert "2026-12-14" in out[failing_at:quiet_at]
    assert "没有产出过" in out[quiet_at:]


@pytest.mark.asyncio
async def test_says_there_are_no_silent_sources_when_everything_produced(
    sample_config, record, capsys
):
    for n in (2, 1, 0):
        record(days_ago(n), [ok("Healthy Blog", 1), ok("Other Blog", 3)])

    rc = await cmd_silent_sources(sample_config, now=NOW)

    out = capsys.readouterr().out
    assert rc == 0
    assert "没有沉默订阅源" in out
    assert "每轮都失败" not in out
    assert "成功但没产出" not in out


@pytest.mark.asyncio
async def test_warns_when_records_cover_fewer_days_than_requested(
    sample_config, record, capsys
):
    record(days_ago(0), [ok("Healthy Blog", 1), ok("Quiet Blog", 0)])

    rc = await cmd_silent_sources(sample_config, now=NOW)

    out = capsys.readouterr().out
    assert rc == 0
    assert out.index("记录只有 1 天") < out.index("Quiet Blog")
    assert "没有沉默订阅源" not in out


@pytest.mark.asyncio
async def test_days_argument_changes_how_far_back_the_report_looks(
    sample_config, record, capsys
):
    # Blog 只在 4 天前产出过：默认看 3 天它是沉默的，看 5 天就不是
    record(days_ago(4), [ok("Blog", 2)])
    for n in (3, 2, 1, 0):
        record(days_ago(n), [ok("Blog", 0)])

    await cmd_silent_sources(sample_config, now=NOW)
    assert "Blog：最后一次产出 2026-12-14" in capsys.readouterr().out

    await cmd_silent_sources(sample_config, days=5, now=NOW)
    out = capsys.readouterr().out
    assert "没有沉默订阅源" in out
    assert "Blog：" not in out


@pytest.mark.asyncio
async def test_source_that_only_sometimes_fails_is_not_silent(
    sample_config, record, capsys
):
    record(days_ago(2), [failed("Flaky Blog", "timeout")])
    record(days_ago(1), [ok("Flaky Blog", 2)])
    record(days_ago(0), [failed("Flaky Blog", "timeout")])

    await cmd_silent_sources(sample_config, now=NOW)

    out = capsys.readouterr().out
    assert "Flaky Blog" not in out
    assert "没有沉默订阅源" in out


@pytest.mark.asyncio
async def test_report_still_prints_when_the_last_record_was_cut_off_mid_character(
    sample_config, record, tmp_path, capsys
):
    for n in (2, 1, 0):
        record(days_ago(n), [failed("Broken Blog"), ok("Quiet Blog", 0)])
    # 同步被打断：当天最后一轮只写了一半，停在"机"这个汉字的第一个字节后面
    scratch = tmp_path / "scratch.jsonl"
    append_source_health(str(scratch), NOW, [ok("机器之心", 1)])
    full = scratch.read_bytes().rstrip(b"\n")
    with open(get_health_file(TODAY), "ab") as f:
        f.write(full[: full.index("机".encode()) + 1])

    rc = await cmd_silent_sources(sample_config, now=NOW)

    out = capsys.readouterr().out
    assert rc == 0
    assert out.index("每轮都失败") < out.index("Broken Blog") < out.index("成功但没产出")
    assert out.index("成功但没产出") < out.index("Quiet Blog")
    assert "机器之心" not in out


@pytest.mark.asyncio
async def test_command_is_read_only_and_sends_nothing(
    sample_config, record, tmp_path, monkeypatch, capsys
):
    import aiohttp
    import requests

    record(days_ago(1), [failed("Broken Blog"), ok("Quiet Blog", 0)])
    record(days_ago(0), [failed("Broken Blog"), ok("Quiet Blog", 0)])
    network_calls = []

    def spy(*args, **kwargs):
        network_calls.append(args)
        raise AssertionError("命令不该发任何网络请求")

    monkeypatch.setattr(aiohttp.ClientSession, "_request", spy)
    monkeypatch.setattr(requests.Session, "request", spy)
    snapshot = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}

    rc = await cmd_silent_sources(sample_config, now=NOW)

    assert rc == 0
    assert "Broken Blog" in capsys.readouterr().out
    assert network_calls == []
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == snapshot
