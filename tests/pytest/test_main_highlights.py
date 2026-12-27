"""汇总推送正文顶部的今日要点：只加在发出去的正文里，不写进保存的 push 文件"""

import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import _run_default_push, _run_morning_push, with_highlights

BLOCK = "**今日要点**\n- 要点一\n- 要点二\n\n"


class TestWithHighlights:
    def test_prepends_block_under_the_title(self):
        out = with_highlights("正文", {"highlights": ["要点一", "要点二"]})
        assert out == BLOCK + "正文"

    def test_single_highlight(self):
        assert with_highlights("正文", {"highlights": ["只有一条"]}) == (
            "**今日要点**\n- 只有一条\n\n正文"
        )

    @pytest.mark.parametrize(
        "metadata", [None, {}, {"highlights": []}, {"highlights": ["", "  "]}]
    )
    def test_no_block_without_highlights(self, metadata):
        assert with_highlights("正文", metadata) == "正文"

    def test_at_most_three_lines(self):
        out = with_highlights("正文", {"highlights": ["a", "b", "c", "d"]})
        assert out.count("\n- ") == 3
        assert "- d" not in out

    def test_lead_is_never_shown(self):
        out = with_highlights("正文", {"lead": "导读不展示", "highlights": ["a"]})
        assert "导读不展示" not in out


def _meta(highlights):
    return {
        "title": "标题",
        "lead": "导读",
        "highlights": highlights,
        "profile": "morning",
        "date": "2026-12-15",
    }


async def _run_default(sample_config, digest_meta):
    sent, saved = {}, {}

    async def fake_send(content, push_cfg, title=None, metadata=None):
        sent["content"] = content

    def fake_save(filepath, content, *args, **kwargs):
        saved["content"] = content

    with patch(
        "src.main.run_rss_section",
        new=AsyncMock(return_value=("### 1. 事件", digest_meta, None)),
    ), patch("src.main.send_to_platforms", new=AsyncMock(side_effect=fake_send)), patch(
        "src.main.save_push_file", side_effect=fake_save
    ):
        await _run_default_push(sample_config)
    return sent, saved


@pytest.mark.asyncio
async def test_evening_push_sends_digest_highlights_but_saves_plain_body(sample_config):
    sent, saved = await _run_default(sample_config, _meta(["要点一", "要点二"]))

    assert sent["content"] == BLOCK + "### 1. 事件"
    assert saved["content"] == "### 1. 事件"
    assert "导读" not in sent["content"]


@pytest.mark.asyncio
async def test_evening_push_without_highlights_sends_plain_body(sample_config):
    sent, saved = await _run_default(sample_config, _meta([]))

    assert sent["content"] == saved["content"] == "### 1. 事件"


async def _run_morning(sample_config, insights_result, digest_meta):
    sample_config["filter"]["push_context_days"] = 5
    sent, saved = {}, {}

    async def fake_send(content, push_cfg, title=None, metadata=None):
        sent["content"] = content

    def fake_save(filepath, content, *args, **kwargs):
        saved["content"] = content

    with patch(
        "src.main.run_rss_section",
        new=AsyncMock(return_value=("R", digest_meta, None)),
    ), patch(
        "src.main.run_github_section", new=AsyncMock(return_value=("G", None))
    ), patch(
        "src.main.run_hackernews_section", new=AsyncMock(return_value=("H", None, []))
    ), patch(
        "src.main.run_insights_section", new=AsyncMock(return_value=insights_result)
    ), patch(
        "src.main.notify_llm_errors", new=AsyncMock()
    ), patch(
        "src.main.send_to_platforms", new=AsyncMock(side_effect=fake_send)
    ), patch(
        "src.main.save_push_file", side_effect=fake_save
    ):
        await _run_morning_push(sample_config)
    return sent, saved


@pytest.mark.asyncio
async def test_morning_push_uses_insights_highlights(sample_config):
    sent, saved = await _run_morning(
        sample_config,
        ("I", _meta(["洞察要点一", "洞察要点二"]), None),
        _meta(["RSS 要点"]),
    )

    assert sent["content"].startswith("**今日要点**\n- 洞察要点一\n- 洞察要点二\n\n")
    assert "RSS 要点" not in sent["content"]
    assert "今日要点" not in saved["content"]
    assert sent["content"].endswith(saved["content"])


@pytest.mark.asyncio
async def test_morning_push_falls_back_to_digest_highlights_when_insights_fail(
    sample_config,
):
    sent, saved = await _run_morning(
        sample_config, ("", None, "insights 失败"), _meta(["RSS 要点"])
    )

    assert sent["content"].startswith("**今日要点**\n- RSS 要点\n\n")
    assert "今日要点" not in saved["content"]


@pytest.mark.asyncio
async def test_push_file_event_count_includes_one_line_events(sample_config):
    md = (
        "### 1. A\n* x\n\n### 2. B\n* y\n\n### 3. C\n* z\n\n"
        "**其他值得看**\n\n- **D**：d。🔗 [d](https://d.com)\n- **E**：e。🔗 [e](https://e.com)\n"
    )
    counts = {}

    def fake_save(filepath, content, source_count, total_entries, **kwargs):
        counts["source_count"] = source_count
        counts["total_entries"] = total_entries

    with patch(
        "src.main.run_rss_section", new=AsyncMock(return_value=(md, _meta([]), None))
    ), patch("src.main.send_to_platforms", new=AsyncMock()), patch(
        "src.main.save_push_file", side_effect=fake_save
    ):
        await _run_default_push(sample_config)

    assert counts == {"source_count": 5, "total_entries": 5}
