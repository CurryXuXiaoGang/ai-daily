"""systemd 单元渲染测试:push 定时器的时区必须跟随 config.json"""

import json
import shutil
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_units  # noqa: E402


class TestCronToOnCalendar:
    def test_no_timezone_keeps_local_time(self):
        assert _gen_units.cron_to_oncalendar("0 8 * * *") == "*-*-* 08:00:00"

    def test_positive_offset_maps_to_etc_gmt_minus(self):
        assert (
            _gen_units.cron_to_oncalendar("0 8 * * *", 8)
            == "*-*-* 08:00:00 Etc/GMT-8"
        )

    def test_negative_offset_maps_to_etc_gmt_plus(self):
        assert (
            _gen_units.cron_to_oncalendar("30 17 * * *", -5)
            == "*-*-* 17:30:00 Etc/GMT+5"
        )

    def test_zero_offset_is_utc(self):
        assert _gen_units.cron_to_oncalendar("0 8 * * *", 0) == "*-*-* 08:00:00 UTC"

    @pytest.mark.parametrize("hours", [5.5, 15, -13, "8", True])
    def test_unsupported_timezone_hours_rejected(self, hours):
        with pytest.raises(ValueError, match="timezone_hours"):
            _gen_units.cron_to_oncalendar("0 8 * * *", hours)


def _render_push_timer(tmp_path, monkeypatch, schedule):
    return _render_unit(tmp_path, monkeypatch, schedule, "dnews-push.timer")


def _render_unit(tmp_path, monkeypatch, schedule, unit):
    project = tmp_path / "proj"
    shutil.copytree(REPO_ROOT / "systemd", project / "systemd")
    (project / "config.json").write_text(json.dumps({"schedule": schedule}))
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "_gen_units",
            "--project-dir", str(project),
            "--user", "u",
            "--group", "g",
            "--uv-bin", "/usr/bin/uv",
            "--output-dir", str(out),
        ],
    )
    assert _gen_units.main() == 0
    return (out / unit).read_text()


class TestRenderedFetchTimer:
    PUSH = ["0 8 * * *"]

    def test_fetch_cron_becomes_a_timezoned_calendar_trigger(self, tmp_path, monkeypatch):
        text = _render_unit(
            tmp_path,
            monkeypatch,
            {"fetch_cron": ["30 7 * * *"], "push_cron": self.PUSH, "timezone_hours": 8},
            "dnews-fetch.timer",
        )

        assert "OnCalendar=*-*-* 07:30:00 Etc/GMT-8\n" in text
        assert "OnActiveSec" not in text and "OnUnitActiveSec" not in text

    def test_interval_keeps_the_interval_trigger(self, tmp_path, monkeypatch):
        text = _render_unit(
            tmp_path,
            monkeypatch,
            {"fetch_interval_minutes": 60, "push_cron": self.PUSH, "timezone_hours": 8},
            "dnews-fetch.timer",
        )

        assert "OnActiveSec=1s\nOnUnitActiveSec=60min\n" in text
        assert "OnCalendar" not in text

    def test_both_or_neither_aborts_render(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="fetch_cron.*fetch_interval_minutes"):
            _render_unit(
                tmp_path,
                monkeypatch,
                {"fetch_cron": ["30 7 * * *"], "fetch_interval_minutes": 60, "push_cron": self.PUSH},
                "dnews-fetch.timer",
            )


class TestRenderedPushTimer:
    def test_timer_carries_configured_timezone(self, tmp_path, monkeypatch):
        text = _render_push_timer(
            tmp_path,
            monkeypatch,
            {
                "fetch_interval_minutes": 60,
                "push_cron": ["0 8 * * *", "0 17 * * *"],
                "timezone_hours": 8,
            },
        )
        assert "OnCalendar=*-*-* 08:00:00 Etc/GMT-8\n" in text
        assert "OnCalendar=*-*-* 17:00:00 Etc/GMT-8\n" in text

    def test_timer_without_timezone_hours_follows_system(self, tmp_path, monkeypatch):
        text = _render_push_timer(
            tmp_path,
            monkeypatch,
            {"fetch_interval_minutes": 60, "push_cron": ["0 8 * * *"]},
        )
        assert "OnCalendar=*-*-* 08:00:00\n" in text
        assert "Etc/GMT" not in text

    def test_invalid_timezone_hours_aborts_render(self, tmp_path, monkeypatch):
        with pytest.raises(ValueError, match="timezone_hours"):
            _render_push_timer(
                tmp_path,
                monkeypatch,
                {
                    "fetch_interval_minutes": 60,
                    "push_cron": ["0 8 * * *"],
                    "timezone_hours": 5.5,
                },
            )
