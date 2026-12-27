"""公开版的写入、撤下与重新公开（docs/specs/005-public-morning-report.md）。"""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from scripts.public_report import main as cli
from src.main import _run_default_push, _run_morning_push
from tests.pytest.s3_fake import FakeS3

# 北京时间 2027-01-02 07:00
NOW = datetime(2027, 1, 1, 23, 0, tzinfo=timezone.utc)
DAY = "public/daily/2027-01-02.json"
INDEX = "public/daily/index.json"
MARKER = "takedown/daily/2027-01-02.json"
DAY_HEADERS = {
    "ContentType": "application/json; charset=utf-8",
    "CacheControl": "max-age=300",
}
INDEX_HEADERS = {
    "ContentType": "application/json; charset=utf-8",
    "CacheControl": "max-age=60",
}


class Run:
    """跑一次早报：四个板块和推送平台打桩，公开版写进假 S3。"""

    def __init__(self, config, s3, monkeypatch, tmp_path):
        self.config, self.s3 = config, s3
        self.sent, self.saved = [], []
        self.rss = "### 1.事件\n\n* 要点\n"
        config["public_report"] = {"enabled": True}
        config["feedback"] = {"preferences_dir": str(tmp_path / "preferences")}
        monkeypatch.setenv("STATE_BUCKET", "bucket")
        monkeypatch.setattr("src.state_sync._client", lambda **_: self.s3)

    async def morning(self, job=_run_morning_push):
        async def send(content, push_cfg, title=None, metadata=None):
            self.sent.append(content)

        def save(path, content, *args, **kwargs):
            self.saved.append(content)

        with patch("src.main.run_rss_section", new=AsyncMock(return_value=(self.rss, None, None))), \
             patch("src.main.run_github_section", new=AsyncMock(return_value=("", None))), \
             patch("src.main.run_hackernews_section", new=AsyncMock(return_value=("", None, []))), \
             patch("src.main.run_insights_section", new=AsyncMock(return_value=("## 今日洞察\n\n正文。", None, None))), \
             patch("src.main.send_to_platforms", new=AsyncMock(side_effect=send)), \
             patch("src.main.save_push_file", side_effect=save), \
             patch("src.main.now_local", return_value=NOW):
            await job(self.config)


@pytest.fixture
def run(sample_config, monkeypatch, tmp_path):
    return Run(sample_config, FakeS3(), monkeypatch, tmp_path)


def load(s3, key):
    return json.loads(s3.objects[key])


def cli_run(s3, *args):
    assert cli([*args, "--bucket", "bucket"], client=s3) == 0


# ---- 发布 ----


@pytest.mark.asyncio
async def test_morning_report_writes_day_file_then_index(run):
    await run.morning()

    day = load(run.s3, DAY)
    assert datetime.fromisoformat(day.pop("publishedAt")).utcoffset().total_seconds() == 8 * 3600
    assert day == {
        "version": 1,
        "date": "2027-01-02",
        "sections": {"rss": "### 1.事件\n\n* 要点", "insights": "正文。"},
    }
    assert load(run.s3, INDEX) == {"version": 1, "dates": ["2027-01-02"]}
    assert run.s3.put_calls == [DAY, INDEX]
    assert run.s3.headers == {DAY: DAY_HEADERS, INDEX: INDEX_HEADERS}
    assert len(run.sent) == 1


@pytest.mark.asyncio
async def test_index_lists_existing_day_files_newest_first(run):
    run.s3.objects.update(
        {
            "public/daily/2026-12-30.json": b"{}",
            "public/daily/2026-12-31.json": b"{}",
            "public/daily/2027-01-01.json": b"{}",
            "public/daily/notes.txt": b"x",
            INDEX: b'{"version":1,"dates":["1999-01-01"]}',
        }
    )
    await run.morning()
    assert load(run.s3, INDEX)["dates"] == [
        "2027-01-02", "2027-01-01", "2026-12-31", "2026-12-30",
    ]


@pytest.mark.parametrize("setting", [None, {}, {"enabled": False}, {"enabled": "false"}])
@pytest.mark.asyncio
async def test_switch_off_by_default_touches_nothing(run, setting):
    if setting is None:
        del run.config["public_report"]
    else:
        run.config["public_report"] = setting
    await run.morning()
    assert not run.s3.put_calls and not run.s3.list_calls and len(run.sent) == 1


@pytest.mark.asyncio
async def test_without_bucket_is_skipped_quietly(run, monkeypatch, capsys):
    monkeypatch.delenv("STATE_BUCKET")
    await run.morning()
    assert not run.s3.put_calls and len(run.sent) == 1
    assert "STATE_BUCKET" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_evening_report_is_never_published(run):
    with patch(
        "src.main.run_rss_section",
        new=AsyncMock(return_value=("R", None, None)),
    ), patch("src.main.send_to_platforms", new=AsyncMock()), patch(
        "src.main.save_push_file"
    ):
        await _run_default_push(run.config)
    assert not run.s3.put_calls and not run.s3.list_calls


@pytest.mark.asyncio
async def test_pushed_report_is_the_same_with_switch_on_or_off(run):
    await run.morning()
    run.config["public_report"] = {"enabled": False}
    await run.morning()
    assert run.sent[0] == run.sent[1] and run.saved[0] == run.saved[1]


def assert_alerted(run, capsys):
    """早报照发，另有一条异常通知；不打会触发故障 issue 的字样，不抛异常。"""
    report, alert = run.sent
    assert "事件" in report
    assert alert.startswith("## 公开版异常")
    out = capsys.readouterr().out
    assert "⚠️" in out and "❌" not in out and "Traceback" not in out


def boom(*args, **kwargs):
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    "target",
    [
        "src.public_report.build_public_sections",
        "src.public_report.scan_preferences",
    ],
)
@pytest.mark.asyncio
async def test_failure_alerts_without_failing_the_job(run, capsys, target):
    with patch(target, side_effect=boom):
        await run.morning()
    assert_alerted(run, capsys)
    assert not run.s3.put_calls


@pytest.mark.parametrize("method", ["put_object", "list_objects_v2"])
@pytest.mark.asyncio
async def test_s3_failure_alerts_without_publishing(run, capsys, method):
    setattr(run.s3, method, boom)
    await run.morning()
    assert_alerted(run, capsys)
    assert DAY not in run.s3.objects


@pytest.mark.asyncio
async def test_broken_preference_file_blocks_publishing(run, capsys, tmp_path):
    prefs = tmp_path / "preferences" / "prefs"
    prefs.mkdir(parents=True)
    (prefs / "p-1.json").write_text("{", encoding="utf-8")
    await run.morning()
    assert_alerted(run, capsys)
    assert not run.s3.put_calls


@pytest.mark.asyncio
async def test_preference_text_is_kept_out(run, tmp_path):
    prefs = tmp_path / "preferences" / "prefs"
    prefs.mkdir(parents=True)
    (prefs / "p-1.json").write_text(
        json.dumps({"text": "少看融资新闻"}, ensure_ascii=False), encoding="utf-8"
    )
    run.rss = "- 保留\n- 按少看融资新闻略过"
    await run.morning()
    assert load(run.s3, DAY)["sections"]["rss"] == "- 保留"


@pytest.mark.asyncio
async def test_nothing_left_writes_nothing_and_alerts(run):
    with patch("src.public_report.build_public_sections", return_value=({}, {})):
        await run.morning()
    assert not run.s3.put_calls and len(run.sent) == 2


# ---- 撤下与重新公开 ----


@pytest.mark.asyncio
async def test_takedown_then_rerun_stays_down(run, capsys):
    await run.morning()
    original = run.s3.objects[DAY]

    cli_run(run.s3, "takedown", "2027-01-02")
    assert DAY not in run.s3.objects
    assert run.s3.objects[MARKER] == original
    assert load(run.s3, INDEX)["dates"] == []

    await run.morning()
    assert DAY not in run.s3.objects
    assert load(run.s3, INDEX)["dates"] == []
    assert len(run.sent) == 2  # 两次早报，没有异常通知
    assert "撤下" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_republish_restores_the_exact_file(run):
    await run.morning()
    original = run.s3.objects[DAY]
    cli_run(run.s3, "takedown", "2027-01-02")

    cli_run(run.s3, "republish", "2027-01-02")
    assert run.s3.objects[DAY] == original
    assert run.s3.headers[DAY] == DAY_HEADERS
    assert load(run.s3, INDEX)["dates"] == ["2027-01-02"]
    assert MARKER not in run.s3.objects


@pytest.mark.asyncio
async def test_takedown_before_publishing_leaves_an_empty_marker(run):
    cli_run(run.s3, "takedown", "2027-01-02")
    assert run.s3.objects[MARKER] == b""
    await run.morning()
    assert DAY not in run.s3.objects

    cli_run(run.s3, "republish", "2027-01-02")
    assert MARKER not in run.s3.objects and DAY not in run.s3.objects
    await run.morning()
    assert DAY in run.s3.objects


def test_commands_can_be_repeated_without_losing_the_original():
    s3 = FakeS3({DAY: b"original"})
    cli_run(s3, "takedown", "2027-01-02")
    cli_run(s3, "takedown", "2027-01-02")
    assert s3.objects[MARKER] == b"original"
    cli_run(s3, "republish", "2027-01-02")
    cli_run(s3, "republish", "2027-01-02")
    assert s3.objects[DAY] == b"original" and MARKER not in s3.objects


def test_cli_rejects_a_date_that_is_not_a_date():
    s3 = FakeS3()
    with pytest.raises(SystemExit):
        cli(["takedown", "../x", "--bucket", "bucket"], client=s3)
    assert not s3.put_calls


# ---- 配置 ----


def test_example_config_keeps_publishing_off():
    example = Path(__file__).parent.parent.parent / "config.json.example"
    assert json.loads(example.read_text(encoding="utf-8"))["public_report"] == {
        "enabled": False
    }
