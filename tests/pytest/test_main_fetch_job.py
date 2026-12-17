"""整轮抓取任务的行为：窗口、入库、即时推送的新鲜度"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from tests.pytest.fetch_job_helpers import FetchJobHarness


def _config(sample_config, lookback_minutes=1440):
    sample_config["schedule"]["fetch_interval_minutes"] = 60
    sample_config["schedule"]["fetch_lookback_minutes"] = lookback_minutes
    return sample_config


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
