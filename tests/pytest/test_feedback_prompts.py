"""偏好段落注入测试"""

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.feedback.apply import render_preferences
from src.feedback.state import State, save_state
from src.llm import (
    _build_batch_prompt,
    compose_digest,
    generate_trend_insights,
    load_prompt,
    select_ai_related_hn,
    summarize_github_trending,
)

PREFS = "## 用户偏好（测试）\n- 偏好甲\n\n"

PROMPTS = {
    "score_batch": ("prompts/score_batch.md", {"entries_json": "[]"}),
    "digest": (
        "prompts/digest.md",
        {"count": 0, "entries": "[]", "context": "", "recent_push_context": "", "date": "2026-01-01"},
    ),
    "section_github": ("prompts/section_github.md", {"repos_json": "[]", "max_items": 3}),
    "section_hackernews_select": (
        "prompts/section_hackernews_select.md",
        {"k": 1, "candidates_json": "[]"},
    ),
    "insights": ("prompts/insights.md", {"rss": "", "github": "", "hackernews": ""}),
}


@pytest.mark.parametrize("name", PROMPTS)
def test_placeholder_appears_exactly_once(name):
    path, _ = PROMPTS[name]
    assert Path(path).read_text(encoding="utf-8").count("{user_preferences}") == 1


@pytest.mark.parametrize("name", PROMPTS)
def test_empty_preferences_leave_no_trace(name):
    path, kwargs = PROMPTS[name]
    rendered = load_prompt(path, **kwargs, user_preferences="")
    assert "{user_preferences}" not in rendered
    assert "用户偏好" not in rendered


@pytest.mark.parametrize("name", PROMPTS)
def test_preferences_are_rendered_when_given(name):
    path, kwargs = PROMPTS[name]
    rendered = load_prompt(path, **kwargs, user_preferences=PREFS)
    assert "- 偏好甲" in rendered
    assert "{user_preferences}" not in rendered


def test_build_batch_prompt_includes_preferences():
    assert "- 偏好甲" in _build_batch_prompt([], None, PREFS)
    assert "用户偏好" not in _build_batch_prompt([], None)


def _capture():
    captured = {}

    async def fake_call(prompt, config, response_format=None):
        captured["prompt"] = prompt
        return "[]" if "candidates" in prompt else "ok"

    return captured, fake_call


@pytest.mark.asyncio
async def test_llm_functions_forward_preferences(tmp_path):
    def prompt_file(name, body):
        path = tmp_path / name
        path.write_text(body, encoding="utf-8")
        return str(path)

    cfg = {
        "prompts": {
            "digest": prompt_file("d.md", "{user_preferences}D {count} {entries} {context} {recent_push_context} {date}"),
            "section_github": prompt_file("g.md", "{user_preferences}G {repos_json} {max_items}"),
            "section_hackernews_select": prompt_file("h.md", "{user_preferences}candidates {k} {candidates_json}"),
            "insights": prompt_file("i.md", "{user_preferences}I {rss} {github} {hackernews}"),
        },
        "sections": {"github_trending": {"max_items": 3}},
    }
    captured, fake_call = _capture()
    with patch("src.llm.call_llm", new=fake_call):
        await compose_digest([], [], cfg, user_preferences=PREFS)
        assert captured["prompt"].startswith(PREFS)
        await summarize_github_trending([], cfg, user_preferences=PREFS)
        assert captured["prompt"].startswith(PREFS)
        await select_ai_related_hn([], 1, cfg, user_preferences=PREFS)
        assert captured["prompt"].startswith(PREFS)
        await generate_trend_insights({}, cfg, user_preferences=PREFS)
        assert captured["prompt"].startswith(PREFS)


@pytest.mark.asyncio
async def test_rss_section_passes_preferences_to_digest(sample_config, tmp_path):
    state = State()
    state.insert("preferences", {"text": "偏好A"})
    path = str(tmp_path / "s.json")
    save_state(state, path)
    config = {**sample_config, "feedback": {"state_file": path}}
    compose = AsyncMock(return_value="### body")
    from src.sections.rss.section import run_rss_section

    with patch(
        "src.main.collect_entries_for_push",
        return_value=([{"link": "x", "title": "t", "score": 80}], []),
    ), patch("src.sections.rss.section.compose_digest", new=compose), patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch("src.sections.rss.section.get_last_push_file", return_value=None):
        await run_rss_section(config, now=None)

    assert "偏好A" in compose.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_insights_section_passes_preferences(sample_config, tmp_path):
    state = State()
    state.insert("preferences", {"text": "偏好B"})
    path = str(tmp_path / "s.json")
    save_state(state, path)
    config = {
        **sample_config,
        "sections": {"insights": {"enabled": True}},
        "feedback": {"state_file": path},
    }
    gen = AsyncMock(return_value=("---\ntitle: x\n---\nbody", None))
    from src.sections.insights.section import run_insights_section

    with patch("src.llm.generate_trend_insights", new=gen):
        await run_insights_section("a", "b", "c", config)

    assert "偏好B" in gen.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_github_section_passes_preferences(tmp_path):
    state = State()
    state.insert("preferences", {"text": "偏好C"})
    spath = str(tmp_path / "s.json")
    save_state(state, spath)
    config = {
        "sections": {"github_trending": {"enabled": True, "history_file": str(tmp_path / "h.json")}},
        "filter": {"keep_days": 7},
        "llm": {},
        "feedback": {"state_file": spath},
    }
    repo = {"url": "https://github.com/o/r", "full_name": "o/r"}
    summarize = AsyncMock(return_value=("## md", None))
    from src.sections.github.section import run_github_section

    with patch("src.sections.github.section.fetch_trending_page", new=AsyncMock(return_value="<html>")), patch(
        "src.sections.github.section.parse_trending_html", return_value=[repo]
    ), patch("src.sections.github.section.enrich_repos", new=AsyncMock(return_value=([repo], []))), patch(
        "src.llm.summarize_github_trending", new=summarize
    ):
        await run_github_section(config, now=None)

    assert "偏好C" in summarize.call_args.kwargs["user_preferences"]


@pytest.mark.asyncio
async def test_hackernews_section_passes_preferences(tmp_path):
    state = State()
    state.insert("preferences", {"text": "偏好D"})
    spath = str(tmp_path / "s.json")
    save_state(state, spath)
    config = {
        "sections": {"hackernews": {"enabled": True}},
        "llm": {},
        "feedback": {"state_file": spath},
    }
    select = AsyncMock(return_value=(["1"], None))
    from src.sections.hackernews.section import run_hackernews_section

    with patch("src.sections.hackernews.section.fetch_frontpage", new=AsyncMock(return_value="<html>")), patch(
        "src.sections.hackernews.section.parse_frontpage_html", return_value=[{"id": "1", "title": "t"}]
    ), patch("src.llm.select_ai_related_hn", new=select), patch(
        "src.sections.hackernews.section.enrich_stories", new=AsyncMock(return_value=([{"id": "1"}], []))
    ), patch("src.llm.summarize_hackernews", new=AsyncMock(return_value=("md", None))):
        await run_hackernews_section(config, now=None)

    assert "偏好D" in select.call_args.kwargs["user_preferences"]


def test_render_preferences_output_is_what_prompts_expect():
    state = State()
    state.insert("preferences", {"text": "x"})
    assert render_preferences(state).startswith("## 用户偏好")
