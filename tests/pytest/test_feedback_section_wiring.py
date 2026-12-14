"""各板块把偏好段落传给 LLM 的接线测试（偏好来自 preferences/ 目录）"""

from unittest.mock import AsyncMock, patch

import pytest

from src.feedback.apply import render_preferences
from src.feedback.preferences import Preferences
from tests.pytest.feedback_helpers import write_preferences


@pytest.mark.asyncio
async def test_rss_section_passes_preferences_to_digest(sample_config, tmp_path):
    pdir = write_preferences(tmp_path / "prefs", prefs=[{"text": "偏好A"}])
    config = {**sample_config, "feedback": {"preferences_dir": pdir}}
    compose = AsyncMock(return_value="### body")
    from src.sections.rss.section import run_rss_section

    with patch(
        "src.sections.rss.section.collect_entries_for_push",
        return_value=([{"link": "x", "title": "t", "score": 80}], []),
    ), patch("src.sections.rss.section.compose_digest", new=compose), patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch("src.sections.rss.section.get_last_push_file", return_value=None):
        await run_rss_section(config, now=None)

    assert "偏好A" in compose.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_insights_section_passes_preferences(sample_config, tmp_path):
    pdir = write_preferences(tmp_path / "prefs", prefs=[{"text": "偏好B"}])
    config = {
        **sample_config,
        "sections": {"insights": {"enabled": True}},
        "feedback": {"preferences_dir": pdir},
    }
    gen = AsyncMock(return_value=("---\ntitle: x\n---\nbody", None))
    from src.sections.insights.section import run_insights_section

    with patch("src.llm.generate_trend_insights", new=gen):
        await run_insights_section("a", "b", "c", config)

    assert "偏好B" in gen.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_github_section_passes_preferences(tmp_path):
    pdir = write_preferences(tmp_path / "prefs", prefs=[{"text": "偏好C"}])
    config = {
        "sections": {
            "github_trending": {"enabled": True, "history_file": str(tmp_path / "h.json")}
        },
        "filter": {"keep_days": 7},
        "llm": {},
        "feedback": {"preferences_dir": pdir},
    }
    repo = {"url": "https://github.com/o/r", "full_name": "o/r"}
    summarize = AsyncMock(return_value=("## md", None))
    from src.sections.github.section import run_github_section

    with patch(
        "src.sections.github.section.fetch_trending_page", new=AsyncMock(return_value="<html>")
    ), patch("src.sections.github.section.parse_trending_html", return_value=[repo]), patch(
        "src.sections.github.section.enrich_repos", new=AsyncMock(return_value=([repo], []))
    ), patch("src.llm.summarize_github_trending", new=summarize):
        await run_github_section(config, now=None)

    assert "偏好C" in summarize.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_hackernews_section_passes_preferences(tmp_path):
    pdir = write_preferences(tmp_path / "prefs", prefs=[{"text": "偏好D"}])
    config = {
        "sections": {"hackernews": {"enabled": True}},
        "llm": {},
        "feedback": {"preferences_dir": pdir},
    }
    select = AsyncMock(return_value=(["1"], None))
    from src.sections.hackernews.section import run_hackernews_section

    with patch(
        "src.sections.hackernews.section.fetch_frontpage", new=AsyncMock(return_value="<html>")
    ), patch(
        "src.sections.hackernews.section.parse_frontpage_html",
        return_value=[{"id": "1", "title": "t"}],
    ), patch("src.llm.select_ai_related_hn", new=select), patch(
        "src.sections.hackernews.section.enrich_stories",
        new=AsyncMock(return_value=([{"id": "1"}], [])),
    ), patch("src.llm.summarize_hackernews", new=AsyncMock(return_value=("md", None))):
        await run_hackernews_section(config, now=None)

    assert "偏好D" in select.call_args.kwargs["user_preferences"]


def test_render_preferences_output_is_what_prompts_expect():
    prefs = Preferences(preferences=[{"id": "p-1", "text": "x"}])
    assert render_preferences(prefs).startswith("## 用户偏好")
