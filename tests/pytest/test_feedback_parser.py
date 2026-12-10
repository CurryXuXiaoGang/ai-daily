"""回复解析与校验测试"""

import json
from unittest.mock import patch

import pytest

from src.feedback.parser import (
    MAX_QUOTED_CHARS,
    ParseError,
    parse_message,
    parse_response,
    validate_ops,
)


def test_validate_each_op_type():
    ops = validate_ops(
        [
            {"type": "add_source", "input": " @karpathy ", "category": "X"},
            {"type": "add_source", "input": "https://blog.example.com"},
            {"type": "block_source", "target": {"from_reply": True}},
            {"type": "block_source", "target": {"url": "http://a/rss"}},
            {"type": "block_source", "target": {"name": "Infoq"}},
            {"type": "add_rule", "keywords": ["具身智能", " Robot "], "delta": 10, "note": "n"},
            {"type": "add_preference", "text": "偏工程落地"},
            {"type": "remove", "id": "r12"},
            {"type": "undo"},
            {"type": "list"},
        ]
    )
    assert ops[0] == {"type": "add_source", "input": "@karpathy", "category": "X"}
    assert ops[1]["category"] is None
    assert ops[2]["target"] == {"from_reply": True}
    assert ops[5] == {
        "type": "add_rule",
        "keywords": ["具身智能", "Robot"],
        "delta": 10,
        "source": None,
        "note": "n",
    }
    assert ops[7] == {"type": "remove", "id": "r12"}


@pytest.mark.parametrize("delta,expected", [(5, 5), (-20, -20), ("+10", 10), ("-5", -5), (10.0, 10), ("block", "block")])
def test_delta_accepts_enum_variants(delta, expected):
    op = {"type": "add_rule", "keywords": ["a"], "delta": delta}
    assert validate_ops([op])[0]["delta"] == expected


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "explode"},
        {"type": "add_rule", "keywords": ["a"], "delta": 7},
        {"type": "add_rule", "keywords": ["a"], "delta": True},
        {"type": "add_rule", "keywords": [], "delta": 10},
        {"type": "add_rule", "keywords": ["k"] * 11, "delta": 10},
        {"type": "add_rule", "keywords": ["x" * 31], "delta": 10},
        {"type": "add_preference", "text": ""},
        {"type": "add_preference", "text": "x" * 201},
        {"type": "remove", "id": "zzz"},
        {"type": "remove"},
        {"type": "add_source", "input": ""},
        {"type": "block_source", "target": {}},
        {"type": "block_source", "target": "Infoq"},
        "not a dict",
    ],
)
def test_invalid_ops_rejected(bad):
    with pytest.raises(ParseError):
        validate_ops([bad])


def test_ops_must_be_a_list():
    with pytest.raises(ParseError):
        validate_ops({"type": "undo"})


def test_one_bad_op_rejects_the_whole_batch():
    with pytest.raises(ParseError):
        validate_ops([{"type": "undo"}, {"type": "explode"}])


def test_parse_response_chat():
    result = parse_response('{"intent": "chat", "ops": [], "clarify": null}')
    assert result.intent == "chat" and result.ops == [] and result.clarify is None


def test_parse_response_clarify_ignores_ops():
    raw = json.dumps({"intent": "feedback", "ops": [{"type": "undo"}], "clarify": " 你指哪个源？ "})
    result = parse_response(raw)
    assert result.clarify == "你指哪个源？"
    assert result.ops == []


def test_parse_response_feedback_with_code_fence():
    raw = "```json\n" + json.dumps({"intent": "feedback", "ops": [{"type": "list"}], "clarify": None}) + "\n```"
    result = parse_response(raw)
    assert result.intent == "feedback"
    assert result.ops == [{"type": "list"}]


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        "[]",
        '{"intent": "dance"}',
        '{"intent": "feedback", "ops": [], "clarify": null}',
        '{"intent": "feedback", "ops": [{"type": "explode"}]}',
    ],
)
def test_parse_response_errors(raw):
    with pytest.raises(ParseError):
        parse_response(raw)


@pytest.mark.asyncio
async def test_parse_message_renders_prompt_and_forces_json_mode():
    captured = {}

    async def fake_call(prompt, config, response_format=None):
        captured["prompt"] = prompt
        captured["response_format"] = response_format
        return '{"intent": "chat", "ops": [], "clarify": null}'

    with patch("src.feedback.parser.call_llm", new=fake_call):
        result = await parse_message(
            "我对具身智能感兴趣",
            "Q" * (MAX_QUOTED_CHARS + 500),
            "r1 规则 [a] +10",
            "待确认示例",
            {},
        )

    assert result.intent == "chat"
    assert captured["response_format"] == {"type": "json_object"}
    prompt = captured["prompt"]
    assert "我对具身智能感兴趣" in prompt
    assert "r1 规则 [a] +10" in prompt
    assert "待确认示例" in prompt
    assert "Q" * MAX_QUOTED_CHARS in prompt and "Q" * (MAX_QUOTED_CHARS + 1) not in prompt
    for placeholder in ("{user_message}", "{quoted_text}", "{state_summary}", "{pending}"):
        assert placeholder not in prompt
    assert '"from_reply": true}' in prompt


@pytest.mark.asyncio
async def test_parse_message_uses_placeholders_for_empty_inputs():
    captured = {}

    async def fake_call(prompt, config, response_format=None):
        captured["prompt"] = prompt
        return '{"intent": "chat", "ops": [], "clarify": null}'

    with patch("src.feedback.parser.call_llm", new=fake_call):
        await parse_message("hi", None, "", None, {})

    assert "（空）" in captured["prompt"]
    assert "（无）" in captured["prompt"]
