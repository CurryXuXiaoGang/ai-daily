"""check_config 测试：上传线上配置之前，用与任务启动同一套规则校验一遍"""

import copy
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import check_config  # noqa: E402

OPML = """<?xml version="1.0"?>
<opml version="2.0"><body>
  <outline type="rss" title="A" xmlUrl="https://a.example/feed"/>
  <outline type="rss" title="B" xmlUrl="https://b.example/feed"/>
  <outline type="rss" title="C" xmlUrl="https://c.example/feed"/>
</body></opml>
"""

VALID = {
    "schedule": {
        "fetch_interval_minutes": 60,
        "fetch_lookback_minutes": 1440,
        "push_cron": ["0 8 * * *", "0 17 * * *"],
        "timezone_hours": 8,
    },
    "fetch": {"timeout": 20},
    "sources": {
        "add": [{"title": "D", "xmlUrl": "https://d.example/feed"}],
        "block": [{"title": "B", "xmlUrl": "https://b.example/feed"}],
    },
}


def write_config(tmp_path, mutate=None):
    (tmp_path / "rss.opml").write_text(OPML, encoding="utf-8")
    config = copy.deepcopy(VALID)
    config["sources"]["base_opml"] = str(tmp_path / "rss.opml")
    if mutate:
        mutate(config)
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return str(path)


def test_valid_config_passes_and_reports_merged_source_count(tmp_path, capsys):
    path = write_config(tmp_path)

    assert check_config.main([path]) == 0

    # OPML 3 个，加 1 个，屏蔽 1 个
    assert "3 个订阅源" in capsys.readouterr().out


def test_lookback_over_cap_is_rejected(tmp_path, capsys):
    path = write_config(
        tmp_path, lambda c: c["schedule"].update(fetch_lookback_minutes=1441)
    )

    assert check_config.main([path]) == 1

    out = capsys.readouterr().out
    assert "fetch_lookback_minutes" in out and "1440" in out


def test_schedule_that_deploy_cannot_render_is_rejected(tmp_path, capsys):
    path = write_config(
        tmp_path, lambda c: c["schedule"].update(push_cron=["0 8 1 * *"])
    )

    assert check_config.main([path]) == 1

    assert "0 8 1 * *" in capsys.readouterr().out


def _daily_fetch(config):
    schedule = config["schedule"]
    del schedule["fetch_interval_minutes"]
    schedule.update(fetch_cron=["30 7 * * *"], push_cron=["0 8 * * *"])


def test_daily_fetch_cron_config_passes(tmp_path, capsys):
    path = write_config(tmp_path, _daily_fetch)

    assert check_config.main([path]) == 0

    assert "3 个订阅源" in capsys.readouterr().out


def test_fetch_cron_together_with_interval_is_rejected(tmp_path, capsys):
    path = write_config(
        tmp_path, lambda c: c["schedule"].update(fetch_cron=["30 7 * * *"])
    )

    assert check_config.main([path]) == 1

    out = capsys.readouterr().out
    assert "fetch_cron" in out and "fetch_interval_minutes" in out


def test_missing_or_malformed_file_is_reported_not_raised(tmp_path, capsys):
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")

    assert check_config.main([str(broken)]) == 1
    assert check_config.main([str(tmp_path / "absent.json")]) == 1

    out = capsys.readouterr().out
    assert out.count("❌") == 2


def test_missing_base_opml_is_rejected_instead_of_silently_empty(tmp_path, capsys):
    path = write_config(
        tmp_path, lambda c: c["sources"].update(base_opml=str(tmp_path / "nope.opml"))
    )

    assert check_config.main([path]) == 1

    assert "base_opml" in capsys.readouterr().out


def test_shipped_example_config_passes(monkeypatch):
    monkeypatch.chdir(REPO_ROOT)

    assert check_config.main([str(REPO_ROOT / "config.json.example")]) == 0


def test_config_missing_a_top_level_section_names_the_section(tmp_path, capsys):
    path = write_config(tmp_path, lambda c: c.pop("schedule"))

    assert check_config.main([path]) == 1

    out = capsys.readouterr().out
    assert "❌" in out and "schedule" in out
