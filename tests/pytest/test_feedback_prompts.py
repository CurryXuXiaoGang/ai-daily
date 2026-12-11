"""偏好段落注入测试"""

from pathlib import Path
from unittest.mock import patch

import pytest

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
