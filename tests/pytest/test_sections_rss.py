"""RSS 板块:run_rss_section 与 collect_entries_for_push"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch, AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.sections.rss.section import collect_entries_for_push, count_events, run_rss_section


@pytest.mark.asyncio
async def test_returns_markdown_when_entries_present(sample_config, tmp_path):
    digest_raw = (
        "---\n"
        'title: "🌙 AI Daily 晚报 | 测试"\n'
        'lead: "今日测试导读"\n'
        "highlights:\n  - 重点1\n"
        "---\n\n"
        "### 1️⃣ digest body"
    )
    with patch(
        "src.sections.rss.section.collect_entries_for_push",
        return_value=([{"link": "x", "title": "t", "score": 80}], []),
    ), patch(
        "src.sections.rss.section.compose_digest",
        new=AsyncMock(return_value=digest_raw),
    ), patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch(
        "src.sections.rss.section.get_last_push_file", return_value=None
    ):
        md, meta, err = await run_rss_section(sample_config, now=None)

    assert md == "### 1️⃣ digest body"
    assert err is None
    assert meta["title"] == "🌙 AI Daily 晚报 | 测试"
    assert meta["lead"] == "今日测试导读"
    assert meta["highlights"] == ["重点1"]
    assert meta["profile"] == "default"


@pytest.mark.asyncio
async def test_returns_empty_when_no_entries(sample_config):
    with patch(
        "src.sections.rss.section.collect_entries_for_push", return_value=([], [])
    ), patch(
        "src.sections.rss.section.get_last_push_file", return_value=None
    ):
        md, meta, err = await run_rss_section(sample_config, now=None)

    assert md == ""
    assert meta is None
    assert err is None


@pytest.mark.asyncio
async def test_returns_error_on_compose_failure(sample_config):
    with patch(
        "src.sections.rss.section.collect_entries_for_push",
        return_value=([{"link": "x"}], []),
    ), patch(
        "src.sections.rss.section.compose_digest",
        new=AsyncMock(side_effect=RuntimeError("LLM down")),
    ), patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch(
        "src.sections.rss.section.get_last_push_file", return_value=None
    ):
        md, meta, err = await run_rss_section(sample_config, now=None)

    assert md == ""
    assert meta is None
    assert "LLM down" in err


class TestCollectEntriesForPush:
    """测试收集推送条目"""

    def test_collect_no_files(self, temp_dir):
        to_push, context = collect_entries_for_push(
            last_push_time=None, context_days=2, min_score=60, data_dir=str(temp_dir)
        )
        assert to_push == []
        assert context == []

    def test_collect_with_low_score(self, temp_dir):
        now = datetime.now(timezone.utc)

        data = {
            "meta": {"date": now.date().isoformat()},
            "entries": [
                {
                    "title": "Low Score",
                    "link": "https://example.com/1",
                    "score": 30,
                    "fetched_at": now.isoformat(),
                }
            ],
        }

        fetch_file = temp_dir / f"fetch-{now.date().isoformat()}.json"
        with open(fetch_file, "w") as f:
            json.dump(data, f)

        to_push, context = collect_entries_for_push(
            last_push_time=None, context_days=2, min_score=60, data_dir=str(temp_dir)
        )

        assert len(to_push) == 0

    def test_collect_with_high_score(self, temp_dir):
        now = datetime.now(timezone.utc)

        data = {
            "meta": {"date": now.date().isoformat()},
            "entries": [
                {
                    "title": "High Score",
                    "link": "https://example.com/1",
                    "score": 85,
                    "fetched_at": now.isoformat(),
                }
            ],
        }

        fetch_file = temp_dir / f"fetch-{now.date().isoformat()}.json"
        with open(fetch_file, "w") as f:
            json.dump(data, f)

        to_push, context = collect_entries_for_push(
            last_push_time=None, context_days=2, min_score=60, data_dir=str(temp_dir)
        )

        assert len(to_push) == 1
        assert to_push[0]["score"] == 85

    def test_collect_with_last_push_time(self, temp_dir):
        now = datetime.now(timezone.utc)
        last_push = now - timedelta(hours=2)

        data = {
            "meta": {"date": now.date().isoformat()},
            "entries": [
                {
                    "title": "New Entry",
                    "link": "https://example.com/1",
                    "score": 80,
                    "fetched_at": now.isoformat(),
                },
                {
                    "title": "Old Entry",
                    "link": "https://example.com/2",
                    "score": 80,
                    "fetched_at": last_push.isoformat(),
                },
            ],
        }

        fetch_file = temp_dir / f"fetch-{now.date().isoformat()}.json"
        with open(fetch_file, "w") as f:
            json.dump(data, f)

        to_push, context = collect_entries_for_push(
            last_push_time=last_push,
            context_days=2,
            min_score=60,
            data_dir=str(temp_dir),
        )

        assert len(to_push) == 1
        assert to_push[0]["title"] == "New Entry"

    def test_collect_context_limit(self, temp_dir):
        now = datetime.now(timezone.utc)

        entries = [
            {
                "title": f"Entry{i}",
                "link": f"https://example.com/{i}",
                "score": 50 + i,
                "fetched_at": now.isoformat(),
            }
            for i in range(60)
        ]

        data = {"meta": {"date": now.date().isoformat()}, "entries": entries}

        fetch_file = temp_dir / f"fetch-{now.date().isoformat()}.json"
        with open(fetch_file, "w") as f:
            json.dump(data, f)

        to_push, context = collect_entries_for_push(
            last_push_time=None, context_days=2, min_score=60, data_dir=str(temp_dir)
        )

        assert len(context) <= 50

    def test_collect_multi_day(self, temp_dir):
        from src.config import get_timezone

        tz = get_timezone()
        today = datetime.now(tz)
        yesterday = today - timedelta(days=1)

        today_data = {
            "meta": {"date": today.date().isoformat()},
            "entries": [
                {
                    "title": "Today Entry",
                    "link": "https://example.com/1",
                    "score": 80,
                    "fetched_at": today.isoformat(),
                }
            ],
        }

        yesterday_data = {
            "meta": {"date": yesterday.date().isoformat()},
            "entries": [
                {
                    "title": "Yesterday Entry",
                    "link": "https://example.com/2",
                    "score": 75,
                    "fetched_at": yesterday.isoformat(),
                }
            ],
        }

        (temp_dir / f"fetch-{today.date().isoformat()}.json").write_text(
            json.dumps(today_data)
        )
        (temp_dir / f"fetch-{yesterday.date().isoformat()}.json").write_text(
            json.dumps(yesterday_data)
        )

        to_push, context = collect_entries_for_push(
            last_push_time=None, context_days=2, min_score=60, data_dir=str(temp_dir)
        )

        assert len(to_push) >= 1


class TestCountEvents:
    """事件数 = 详写的 ### 事件 + "其他值得看"下一行一个的事件"""

    DIGEST = (
        "### 1. A\n* 要点\n🔗 [a](https://a.com)\n\n"
        "### 2. B\n* 要点\n\n"
        "### 3. C\n* 要点\n\n"
        "**其他值得看**\n\n"
        "- **D**：d。🔗 [d](https://d.com)\n"
        "- **E**：e。🔗 [e](https://e.com)\n"
    )

    def test_counts_detailed_and_one_liners(self):
        assert count_events(self.DIGEST) == 5

    def test_all_detailed_when_no_other_section(self):
        assert count_events("### 1. A\n* x\n\n### 2. B\n* y\n") == 2

    def test_other_section_heading_is_not_an_event(self):
        assert count_events("### 1. A\n* x\n\n### 其他值得看\n- **B**：b\n") == 2

    def test_bullets_before_the_other_section_are_not_one_liners(self):
        assert count_events("### 1. A\n- 要点一\n- 要点二\n- 要点三\n") == 1

    def test_empty(self):
        assert count_events("") == 0
