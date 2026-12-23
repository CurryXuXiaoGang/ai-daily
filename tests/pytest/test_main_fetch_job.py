"""整轮抓取任务的行为：窗口、入库、即时推送的新鲜度"""

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.fetcher import FeedHTTPError
from src.sections.rss.section import collect_entries_for_push
from src.storage import read_entries, read_fetch_data
from tests.pytest.fetch_job_helpers import FetchJobHarness, rss_xml

DATE_ONLY_PUBDATE = "Thu, 17 Dec 2026 00:00:00 +0000"


def _config(sample_config, lookback_minutes=1440):
    sample_config["schedule"]["fetch_interval_minutes"] = 60
    sample_config["schedule"]["fetch_lookback_minutes"] = lookback_minutes
    return sample_config


class TestLookbackWindow:
    @pytest.mark.asyncio
    async def test_an_expired_entry_does_not_hide_the_newer_ones_after_it(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed(
            "Blog",
            [
                ("expired", "https://a.test/0", now - timedelta(days=3)),
                ("new 1", "https://a.test/1", now - timedelta(hours=2)),
                ("new 2", "https://a.test/2", now - timedelta(hours=5)),
            ],
        )

        await h.run(now=now)

        assert set(h.saved_titles()) == {"new 1", "new 2"}

    @pytest.mark.asyncio
    async def test_window_beyond_the_dedup_limit_fails_the_job_at_start(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(
            tmp_path, monkeypatch, _config(sample_config, lookback_minutes=1441)
        )
        now = datetime.now(timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])

        with pytest.raises(ValueError, match="1440.*去重"):
            await h.run(now=now)

        assert h.saved_titles() == []

    @pytest.mark.asyncio
    async def test_date_only_timestamps_are_ingested_while_the_window_still_covers_them(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        h.feed("Anthropic News", [(t, f"https://a.test/{t}", DATE_ONLY_PUBDATE) for t in "abc"])

        await h.run(now=datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc))

        assert sorted(h.saved_titles()) == ["a", "b", "c"]

    @pytest.mark.asyncio
    async def test_date_only_timestamps_are_lost_once_a_two_hour_window_has_passed_them(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(
            tmp_path, monkeypatch, _config(sample_config, lookback_minutes=120)
        )
        h.feed("Anthropic News", [(t, f"https://a.test/{t}", DATE_ONLY_PUBDATE) for t in "abc"])

        await h.run(now=datetime(2026, 12, 17, 3, 0, tzinfo=timezone.utc))

        assert h.saved_titles() == []

    @pytest.mark.asyncio
    async def test_the_same_response_fetched_twice_is_stored_once(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=3))])

        await h.run(now=now)
        await h.run(now=now + timedelta(hours=1))

        assert h.saved_titles() == ["news"]

    @pytest.mark.asyncio
    async def test_the_same_response_is_not_stored_again_by_the_round_after_midnight(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _config(sample_config)
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        tz = timezone(timedelta(hours=config["schedule"]["timezone_hours"]))
        midnight = datetime.now(tz).replace(hour=0, minute=0, second=0, microsecond=0)
        h.feed("Blog", [("news", "https://a.test/1", midnight - timedelta(hours=12))])
        before_midnight = midnight - timedelta(minutes=30)

        await h.run(now=before_midnight)
        await h.run(now=midnight + timedelta(minutes=30))

        assert h.saved_by_day() == {before_midnight.date().isoformat(): ["news"]}

    @pytest.mark.asyncio
    async def test_a_late_ingested_entry_goes_into_the_next_digest_by_fetch_time(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _config(sample_config)
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        tz = timezone(timedelta(hours=config["schedule"]["timezone_hours"]))
        now = datetime.now(tz)
        h.feed("WeChat", [("late article", "https://a.test/1", now - timedelta(hours=20))])
        h.scores = {"late article": 70}

        await h.run(now=now)

        to_push, _ = collect_entries_for_push(
            last_push_time=now - timedelta(hours=2),
            min_score=config["filter"]["min_score"],
            now=now,
        )
        assert [e["title"] for e in to_push] == ["late article"]


def _daily_config(sample_config, lookback_minutes=120):
    schedule = sample_config["schedule"]
    del schedule["fetch_interval_minutes"]
    schedule["fetch_cron"] = ["30 7 * * *"]
    schedule["fetch_lookback_minutes"] = lookback_minutes
    return sample_config


class TestDailyCronFetch:
    @pytest.mark.asyncio
    async def test_window_is_a_full_day_whatever_the_configured_lookback(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _daily_config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed(
            "Blog",
            [
                ("last evening", "https://a.test/1", now - timedelta(hours=20)),
                ("day before", "https://a.test/2", now - timedelta(hours=30)),
            ],
        )

        await h.run(now=now)

        assert h.saved_titles() == ["last evening"]

    @pytest.mark.asyncio
    async def test_an_entry_stored_by_yesterdays_run_is_not_stored_again_when_todays_run_starts_earlier(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _daily_config(sample_config)
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        tz = timezone(timedelta(hours=config["schedule"]["timezone_hours"]))
        today_run = datetime.now(tz).replace(hour=7, minute=29, second=0, microsecond=0)
        yesterday_run = today_run - timedelta(days=1) + timedelta(minutes=1)
        h.feed(
            "Blog",
            [("news", "https://a.test/1", yesterday_run - timedelta(seconds=30))],
        )

        await h.run(now=yesterday_run)
        await h.run(now=today_run)

        assert h.saved_by_day() == {yesterday_run.date().isoformat(): ["news"]}

    @pytest.mark.asyncio
    async def test_saved_file_records_the_day_of_the_run_in_the_configured_timezone(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _daily_config(sample_config))
        # 配置时区 UTC+8 的 07:30，在 UTC 的容器里是前一天 23:30
        run = datetime(2026, 12, 15, 23, 30, tzinfo=timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", run - timedelta(hours=2))])

        await h.run(now=run)

        assert list(h.saved_by_day()) == ["2026-12-16"]
        saved = read_fetch_data(str(h.data_dir / "fetch-2026-12-16.json"))
        assert saved["meta"]["date"] == "2026-12-16"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("keep", ["both", "neither"])
    async def test_exactly_one_of_fetch_cron_and_interval_must_be_configured(
        self, tmp_path, monkeypatch, sample_config, keep
    ):
        config = _daily_config(sample_config)
        if keep == "both":
            config["schedule"]["fetch_interval_minutes"] = 60
        else:
            del config["schedule"]["fetch_cron"]
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        now = datetime.now(timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])

        with pytest.raises(ValueError, match="fetch_cron.*fetch_interval_minutes"):
            await h.run(now=now)

        assert h.saved_titles() == []


class TestImmediatePushFreshness:
    @pytest.mark.asyncio
    async def test_only_fresh_hot_entries_trigger_immediate_push(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed(
            "Anthropic",
            [
                ("fresh news", "https://a.test/1", now - timedelta(minutes=30)),
                ("stale news", "https://a.test/2", now - timedelta(hours=5)),
            ],
        )
        h.scores = {"fresh news": 90, "stale news": 90}

        await h.run(now=now)

        assert h.immediate_push_inputs == [["fresh news"]]
        assert set(h.saved_titles()) == {"fresh news", "stale news"}

    @pytest.mark.asyncio
    async def test_no_immediate_push_when_every_hot_entry_is_stale(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed("Anthropic", [("stale news", "https://a.test/2", now - timedelta(hours=5))])
        h.scores = {"stale news": 95}

        await h.run(now=now)

        assert h.immediate_push_inputs == []
        assert h.platform_sends == []
        assert h.saved_titles() == ["stale news"]

    @pytest.mark.asyncio
    async def test_max_age_follows_the_configured_value(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _config(sample_config)
        config["schedule"]["immediate_push_max_age_minutes"] = 360
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        now = datetime.now(timezone.utc)
        h.feed("Anthropic", [("five hours old", "https://a.test/2", now - timedelta(hours=5))])
        h.scores = {"five hours old": 90}

        await h.run(now=now)

        assert h.immediate_push_inputs == [["five hours old"]]

    @pytest.mark.asyncio
    async def test_date_only_timestamp_never_counts_as_fresh(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
        h.feed(
            "Anthropic News",
            [("date only news", "https://a.test/4", "Wed, 17 Dec 2026 00:00:00 +0000")],
        )
        h.scores = {"date only news": 90}

        await h.run(now=now)

        assert h.immediate_push_inputs == []
        assert h.saved_titles() == ["date only news"]

    @pytest.mark.asyncio
    async def test_hot_entry_without_a_publish_time_still_triggers(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        h.feed("Blog", [("undated news", "https://a.test/3", None)])
        h.scores = {"undated news": 90}

        await h.run()

        assert h.immediate_push_inputs == [["undated news"]]


class TestSameLinkInTwoFeeds:
    """同一篇文章被两个订阅源同时带出（如 devblogs 总览源和它的子博客源）"""

    @pytest.mark.asyncio
    async def test_it_is_scored_once_and_the_first_feed_wins(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        posted = now - timedelta(hours=1)
        h.feed("Microsoft for Developers", [("from the overview", "https://a.test/1", posted)])
        h.feed("Visual Studio Blog", [("from the sub blog", "https://a.test/1", posted)])

        await h.run(now=now)

        assert h.scored_titles == ["from the overview"]
        assert h.saved_titles() == ["from the overview"]

    @pytest.mark.asyncio
    async def test_a_hot_one_goes_into_the_immediate_push_once(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        posted = now - timedelta(minutes=30)
        h.feed("Microsoft for Developers", [("hot news", "https://a.test/1", posted)])
        h.feed("Visual Studio Blog", [("hot news", "https://a.test/1", posted)])
        h.scores = {"hot news": 95}

        await h.run(now=now)

        assert h.immediate_push_inputs == [["hot news"]]


class TestEmptyFetchFile:
    """抓取文件保存被打断，留下一个 0 字节的当天文件"""

    @pytest.mark.asyncio
    async def test_the_round_still_saves_new_entries(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime(2026, 12, 23, 6, 0, tzinfo=timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])
        h.data_dir.mkdir()
        (h.data_dir / "fetch-2026-12-23.json").touch()

        await h.run(now=now)

        assert h.saved_titles() == ["news"]


class TestImmediatePushSwitch:
    @pytest.mark.asyncio
    async def test_disabled_immediate_push_keeps_the_hot_entry_for_the_next_digest(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _config(sample_config)
        config["schedule"]["immediate_push_enabled"] = False
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        tz = timezone(timedelta(hours=config["schedule"]["timezone_hours"]))
        now = datetime.now(tz)
        h.feed("Anthropic", [("fresh news", "https://a.test/1", now - timedelta(minutes=30))])
        h.scores = {"fresh news": 95}

        await h.run(now=now)

        assert h.immediate_push_inputs == []
        assert h.platform_sends == []
        assert list(h.data_dir.glob("notify-*")) == []
        to_push, _ = collect_entries_for_push(
            last_push_time=now - timedelta(hours=2),
            min_score=config["filter"]["min_score"],
            now=now,
        )
        assert [e["title"] for e in to_push] == ["fresh news"]

    @pytest.mark.asyncio
    async def test_enabled_by_default(self, tmp_path, monkeypatch, sample_config):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed("Anthropic", [("fresh news", "https://a.test/1", now - timedelta(minutes=30))])
        h.scores = {"fresh news": 95}

        await h.run(now=now)

        assert h.immediate_push_inputs == [["fresh news"]]


class TestMalformedLinkInEntry:
    @pytest.mark.asyncio
    async def test_one_entry_with_an_unparsable_link_does_not_stop_the_round(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed(
            "Blog",
            [
                ("good", "https://a.test/1", now - timedelta(hours=1), '<a href="/more">更多</a>'),
                ("bad link", "https://[SITE]/post", now - timedelta(hours=2), '<a href="/more">更多</a>'),
            ],
        )

        await h.run(now=now)

        assert set(h.saved_titles()) == {"good", "bad link"}
        saved = {
            e["title"]: e["content"]
            for e in read_entries(next(h.data_dir.glob("fetch-*.json")).as_posix())
        }
        assert saved["good"] == "[更多](https://a.test/more)"
        assert saved["bad link"] == "[更多](/more)"


class TestSourceHealthRecord:
    @pytest.mark.asyncio
    async def test_a_feed_with_nothing_in_the_window_is_recorded_as_success_with_zero_entries(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed(
            "Busy Blog",
            [
                ("new 1", "https://a.test/1", now - timedelta(hours=1)),
                ("new 2", "https://a.test/2", now - timedelta(hours=2)),
                ("expired", "https://a.test/3", now - timedelta(days=3)),
            ],
        )
        h.feed("Quiet Blog", [("expired", "https://b.test/1", now - timedelta(days=3))])

        await h.run(now=now)

        [round_] = h.health_rounds()
        assert round_["Busy Blog"] == {"title": "Busy Blog", "ok": True, "entries": 2}
        assert round_["Quiet Blog"] == {"title": "Quiet Blog", "ok": True, "entries": 0}

    @pytest.mark.asyncio
    async def test_failures_are_recorded_by_category_and_do_not_affect_other_feeds(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.failing_feed("Slow Blog", asyncio.TimeoutError())
        h.failing_feed("Broken Blog", FeedHTTPError(500))
        h.feed("Good Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])

        await h.run(now=now)

        [round_] = h.health_rounds()
        assert round_["Slow Blog"] == {"title": "Slow Blog", "ok": False, "error": "timeout"}
        assert round_["Broken Blog"] == {"title": "Broken Blog", "ok": False, "error": "http_500"}
        assert round_["Good Blog"] == {"title": "Good Blog", "ok": True, "entries": 1}
        assert h.saved_titles() == ["news"]

    @pytest.mark.asyncio
    async def test_neither_error_text_nor_feed_address_reaches_the_record(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        h.failing_feed(
            "Gateway Blog",
            RuntimeError("denied: https://sso.internal.example/login?token=SECRET123"),
        )

        await h.run(now=datetime.now(timezone.utc))

        raw = "".join(f.read_text() for f in h.data_dir.glob("source-health-*"))
        assert "Gateway Blog" in raw
        for leaked in ("SECRET123", "sso.internal.example", "denied", "feeds.test"):
            assert leaked not in raw
        assert h.health_rounds()[0]["Gateway Blog"]["error"] == "other"

    @pytest.mark.asyncio
    async def test_every_round_of_the_day_is_kept_even_when_a_round_finds_nothing(
        self, tmp_path, monkeypatch, sample_config
    ):
        h = FetchJobHarness(tmp_path, monkeypatch, _config(sample_config))
        now = datetime.now(timezone.utc)
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])
        flaky = FeedHTTPError(503)

        await h.run(now=now)
        h.responses[next(iter(h.responses))] = flaky
        await h.run(now=now + timedelta(minutes=1))
        h.responses[next(iter(h.responses))] = rss_xml([])
        await h.run(now=now + timedelta(minutes=2))

        assert [r["Blog"].get("error") or r["Blog"]["entries"] for r in h.health_rounds()] == [
            1,
            "http_503",
            0,
        ]

    @pytest.mark.asyncio
    async def test_health_files_past_the_retention_period_are_cleaned_up(
        self, tmp_path, monkeypatch, sample_config
    ):
        config = _config(sample_config)
        h = FetchJobHarness(tmp_path, monkeypatch, config)
        now = datetime.now(timezone.utc)
        keep_days = config["filter"]["keep_days"]
        h.data_dir.mkdir()
        old_day = (now - timedelta(days=keep_days + 2)).date().isoformat()
        recent_day = (now - timedelta(days=keep_days - 2)).date().isoformat()
        (h.data_dir / f"source-health-{old_day}.jsonl").write_text("{}\n")
        (h.data_dir / f"source-health-{recent_day}.jsonl").write_text("{}\n")
        h.feed("Blog", [("news", "https://a.test/1", now - timedelta(hours=1))])

        await h.run(now=now)

        kept = sorted(f.name for f in h.data_dir.glob("source-health-*"))
        assert f"source-health-{old_day}.jsonl" not in kept
        assert f"source-health-{recent_day}.jsonl" in kept
        assert len(kept) == 2
