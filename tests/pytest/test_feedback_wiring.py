"""fetch/push 接入反馈状态的测试"""

from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest

from src.config import get_timezone
from src.feedback.state import State, save_state
from src.main import collect_entries_for_push
from src.sections.rss.section import run_rss_section
from src.storage import get_fetch_file, save_fetch_file


def _entry(title, score):
    now = datetime.now(get_timezone()).isoformat()
    return {
        "title": title,
        "link": f"https://e.com/{title}",
        "source": "S",
        "tags": [],
        "summary": "",
        "score": score,
        "fetched_at": now,
        "published": now,
    }


def test_collect_entries_applies_rules_before_min_score_filter(tmp_path):
    today = datetime.now(get_timezone()).date()
    save_fetch_file(
        get_fetch_file(today, str(tmp_path)),
        {"date": today.isoformat()},
        [_entry("具身智能新机器人", 50), _entry("融资新闻", 80), _entry("普通新闻", 65)],
    )
    rules = [
        {"id": "r1", "keywords": ["具身智能"], "delta": 20, "source": None, "note": ""},
        {"id": "r2", "keywords": ["融资"], "delta": "block", "source": None, "note": ""},
    ]
    to_push, _ = collect_entries_for_push(
        last_push_time=None,
        context_days=1,
        min_score=60,
        data_dir=str(tmp_path),
        rules=rules,
        hot_threshold=90,
    )
    by_title = {e["title"]: e for e in to_push}
    assert set(by_title) == {"具身智能新机器人", "普通新闻"}
    assert by_title["具身智能新机器人"]["score"] == 70
    assert by_title["具身智能新机器人"]["score_raw"] == 50


def test_collect_entries_without_rules_unchanged(tmp_path):
    today = datetime.now(get_timezone()).date()
    save_fetch_file(
        get_fetch_file(today, str(tmp_path)),
        {"date": today.isoformat()},
        [_entry("低分", 50), _entry("高分", 80)],
    )
    to_push, _ = collect_entries_for_push(
        last_push_time=None, context_days=1, min_score=60, data_dir=str(tmp_path)
    )
    assert [e["title"] for e in to_push] == ["高分"]


@pytest.mark.asyncio
async def test_rss_section_passes_rules_to_collect(sample_config, tmp_path):
    state = State()
    state.insert("score_rules", {"keywords": ["x"], "delta": 10, "source": None, "note": ""})
    path = str(tmp_path / "s.json")
    save_state(state, path)
    config = {**sample_config, "feedback": {"state_file": path}}
    captured = {}

    def fake_collect(**kwargs):
        captured.update(kwargs)
        return ([{"link": "x", "title": "t", "score": 80}], [])

    with patch("src.main.collect_entries_for_push", side_effect=fake_collect), patch(
        "src.sections.rss.section.compose_digest", new=AsyncMock(return_value="### body")
    ), patch("src.sections.rss.section.load_recent_push_content", return_value=""), patch(
        "src.sections.rss.section.get_last_push_file", return_value=None
    ):
        await run_rss_section(config, now=None)

    assert captured["rules"][0]["keywords"] == ["x"]
    assert captured["hot_threshold"] == 90
