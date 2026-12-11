"""消息分类器测试"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from src.feedback.classifier import (
    Classification,
    ClassifyError,
    classify_message,
    parse_classification,
)


def test_chat_has_empty_title_and_summary():
    result = parse_classification('{"intent": "chat", "title": "x", "summary": "y"}')
    assert result == Classification("chat", "", "")


def test_request_is_trimmed_and_truncated():
    raw = json.dumps({"intent": "request", "title": " " + "标" * 100, "summary": "摘" * 400})
    result = parse_classification(raw)
    assert result.intent == "request"
    assert result.title == "标" * 80
    assert result.summary == "摘" * 300


def test_request_without_summary_is_allowed():
    result = parse_classification('{"intent": "request", "title": "屏蔽 Infoq"}')
    assert result == Classification("request", "屏蔽 Infoq", "")


def test_code_fence_is_tolerated():
    raw = "```json\n" + json.dumps({"intent": "request", "title": "t", "summary": "s"}) + "\n```"
    assert parse_classification(raw).title == "t"


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"intent": "dance"}',
        '{"intent": "request"}',
        '{"intent": "request", "title": "  "}',
        '{"intent": "request", "title": 5}',
        '{"intent": "request", "title": "t", "summary": 5}',
    ],
)
def test_invalid_output_raises(raw):
    with pytest.raises(ClassifyError):
        parse_classification(raw)


@pytest.mark.asyncio
async def test_classify_message_renders_prompt_in_json_mode():
    captured = {}

    async def fake_call(prompt, config, response_format=None):
        captured["prompt"] = prompt
        captured["response_format"] = response_format
        return '{"intent": "request", "title": "具身智能加分", "summary": "用户对具身智能感兴趣"}'

    with patch("src.feedback.classifier.call_llm", new=fake_call):
        result = await classify_message("我对具身智能感兴趣", {})

    assert result.intent == "request" and result.title == "具身智能加分"
    assert captured["response_format"] == {"type": "json_object"}
    assert "我对具身智能感兴趣" in captured["prompt"]
    assert "{user_message}" not in captured["prompt"]


def test_prompt_file_is_safe_for_load_prompt():
    text = Path("prompts/feedback_classify.md").read_text(encoding="utf-8")
    assert text.count("{user_message}") == 1
    assert "}}" not in text and "{{" not in text
