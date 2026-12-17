"""整轮抓取任务的行为：窗口、入库、即时推送的新鲜度"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.sections.rss.section import collect_entries_for_push
from tests.pytest.fetch_job_helpers import FetchJobHarness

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
