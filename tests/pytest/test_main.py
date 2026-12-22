"""主程序逻辑测试"""

import pytest
import sys
from datetime import datetime, timezone, timedelta, date
from pathlib import Path
from unittest.mock import patch, MagicMock, AsyncMock

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from main import (
    now_local,
    calculate_push_times,
    cmd_loop,
)


class TestNowLocal:
    """测试获取本地时间"""

    def test_now_local_with_config(self, sample_config):
        result = now_local(sample_config)
        assert isinstance(result, datetime)
        assert result.tzinfo is not None

    def test_now_local_without_config(self):
        result = now_local()
        assert isinstance(result, datetime)


class TestCalculatePushTimes:
    """测试推送时间计算"""

    def test_calculate_single_cron(self, sample_config):
        times = calculate_push_times(["30 8 * * *"], config=sample_config)
        assert len(times) == 1
        assert times[0].hour == 8
        assert times[0].minute == 30

    def test_calculate_multiple_crons(self, sample_config):
        times = calculate_push_times(["0 8 * * *", "0 17 * * *"], config=sample_config)
        assert len(times) == 2
        hours = [t.hour for t in times]
        assert 8 in hours
        assert 17 in hours

    def test_calculate_with_offset(self, sample_config):
        times = calculate_push_times(["0 8 * * *"], offset_days=1, config=sample_config)
        assert len(times) == 1
        local_tz = timezone(timedelta(hours=sample_config["schedule"]["timezone_hours"]))
        expected_date = (datetime.now(local_tz) + timedelta(days=1)).date()
        assert times[0].date() == expected_date

    def test_calculate_invalid_cron(self, sample_config):
        times = calculate_push_times(["invalid cron"], config=sample_config)
        assert times == []


class TestLoopStartup:
    """测试 loop 子命令的启动流程"""

    @pytest.mark.asyncio
    async def test_loop_checks_llm_before_starting_loops(self, sample_config):
        with patch(
            "main.check_llm_available", new_callable=AsyncMock
        ) as mock_check, patch(
            "main.fetch_loop", new_callable=AsyncMock
        ) as mock_fetch_loop, patch(
            "main.push_loop", new_callable=AsyncMock
        ) as mock_push_loop:
            exit_code = await cmd_loop(sample_config)

        assert exit_code == 0
        mock_check.assert_awaited_once_with(sample_config["llm"])
        mock_fetch_loop.assert_awaited_once_with(sample_config)
        mock_push_loop.assert_awaited_once_with(sample_config)

    @pytest.mark.asyncio
    async def test_loop_exits_when_llm_health_check_fails(self, sample_config):
        with patch(
            "main.check_llm_available", new_callable=AsyncMock
        ) as mock_check, patch(
            "main.fetch_loop", new_callable=AsyncMock
        ) as mock_fetch_loop, patch(
            "main.push_loop", new_callable=AsyncMock
        ) as mock_push_loop:
            mock_check.side_effect = RuntimeError("health failed")

            exit_code = await cmd_loop(sample_config)

        assert exit_code == 1
        mock_check.assert_awaited_once_with(sample_config["llm"])
        mock_fetch_loop.assert_not_called()
        mock_push_loop.assert_not_called()

    @pytest.mark.asyncio
    async def test_loop_refuses_a_fetch_cron_config_before_doing_anything(
        self, sample_config, capsys
    ):
        schedule = sample_config["schedule"]
        del schedule["fetch_interval_minutes"]
        schedule["fetch_cron"] = ["30 7 * * *"]
        with patch(
            "main.check_llm_available", new_callable=AsyncMock
        ) as mock_check, patch(
            "main.fetch_loop", new_callable=AsyncMock
        ) as mock_fetch_loop, patch(
            "main.push_loop", new_callable=AsyncMock
        ) as mock_push_loop:
            exit_code = await cmd_loop(sample_config)

        assert exit_code == 1
        out = capsys.readouterr().out
        assert "fetch_cron" in out and "fetch_interval_minutes" in out
        mock_check.assert_not_called()
        mock_fetch_loop.assert_not_called()
        mock_push_loop.assert_not_called()
