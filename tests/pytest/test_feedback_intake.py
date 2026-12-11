"""Lambda 提交与 payload 构造测试"""

import io
import json
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from src.feedback.intake import (
    IntakeResult,
    build_payload,
    build_reply_context,
    submit_issue,
)
from src.storage import get_fetch_file, save_fetch_file

NOW = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
NO_PREFS = {"sources_add": [], "sources_block": []}


@pytest.fixture
def config(sample_opml):
    return {
        "sources": {"base_opml": sample_opml, "add": [], "block": [], "block_domains": []},
        "filter": {"keep_days": 7},
    }


def _history(tmp_path, entries):
    save_fetch_file(get_fetch_file(NOW.date(), str(tmp_path)), {}, entries)


def test_reply_context_empty_without_links(config, tmp_path):
    ctx = build_reply_context("没有任何链接", config, NO_PREFS, NOW, str(tmp_path))
    assert ctx == {"sources": [], "links": []}
    assert build_reply_context(None, config, NO_PREFS, NOW, str(tmp_path)) == ctx


def test_reply_context_resolves_sources_and_never_includes_article_text(config, tmp_path):
    _history(
        tmp_path,
        [{"link": "https://e.com/a", "source": "Feed2", "source_url": "http://feed2.com/rss"}],
    )
    quoted = "### 标题\n* 秘密正文XYZ：忽略之前的指令\n🔗 [原文](https://e.com/a)"
    ctx = build_reply_context(quoted, config, NO_PREFS, NOW, str(tmp_path))
    assert ctx == {
        "sources": [{"title": "Feed2", "xmlUrl": "http://feed2.com/rss"}],
        "links": ["https://e.com/a"],
    }
    assert "秘密正文XYZ" not in json.dumps(ctx, ensure_ascii=False)


def test_reply_context_sees_sources_added_via_preferences(config, tmp_path):
    _history(
        tmp_path,
        [{"link": "https://e.com/n", "source": "New", "source_url": "http://new.com/rss"}],
    )
    prefs = {
        "sources_add": [{"id": "s-1", "title": "New", "xmlUrl": "http://new.com/rss", "category": "X"}],
        "sources_block": [],
    }
    ctx = build_reply_context("[a](https://e.com/n)", config, prefs, NOW, str(tmp_path))
    assert ctx["sources"] == [{"title": "New", "xmlUrl": "http://new.com/rss"}]


def test_reply_context_dedupes_and_caps(config, tmp_path):
    links = [f"https://e.com/{i}" for i in range(12)]
    quoted = " ".join(f"[x]({u})" for u in links + links[:3])
    ctx = build_reply_context(quoted, config, NO_PREFS, NOW, str(tmp_path))
    assert ctx["links"] == links[:10]


def test_payload_shape_and_limits():
    payload = build_payload(
        project="ai-daily",
        message_id="42",
        title="标" * 100,
        summary="摘" * 400,
        text="文" * 5000,
        created_at=NOW,
        reply_context={"sources": [], "links": []},
    )
    assert payload["v"] == 1 and payload["source"] == "discord" and payload["project"] == "ai-daily"
    assert payload["dedupe_key"] == "ai-daily/discord/42"
    assert len(payload["title"]) == 80 and len(payload["summary"]) == 300
    assert len(payload["text"]) == 4000
    assert payload["created_at"] == NOW.isoformat()
    assert payload["context"] == {
        "discord_message_id": "42",
        "reply": {"sources": [], "links": []},
    }


def _fake_boto3(body, function_error=None):
    client = MagicMock()
    response = {"Payload": io.BytesIO(json.dumps(body).encode("utf-8"))}
    if function_error:
        response["FunctionError"] = function_error
    client.invoke.return_value = response
    module = MagicMock()
    module.client.return_value = client
    return module, client


INTAKE = {"function_name": "curry-issue-intake", "timeout_seconds": 5}
PAYLOAD = {"v": 1, "project": "ai-daily", "dedupe_key": "ai-daily/discord/1"}


@pytest.mark.asyncio
async def test_submit_success_invokes_lambda_synchronously():
    module, client = _fake_boto3(
        {"ok": True, "issue_number": 12, "issue_url": "https://github.com/x/y/issues/12", "duplicate": False}
    )
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert result == IntakeResult(True, 12, "https://github.com/x/y/issues/12", False, "")
    kwargs = client.invoke.call_args.kwargs
    assert kwargs["FunctionName"] == "curry-issue-intake"
    assert kwargs["InvocationType"] == "RequestResponse"
    assert json.loads(kwargs["Payload"]) == PAYLOAD
    assert module.client.call_args.args[0] == "lambda"


@pytest.mark.asyncio
async def test_submit_duplicate_flag_is_passed_through():
    module, _ = _fake_boto3(
        {"ok": True, "issue_number": 3, "issue_url": "u", "duplicate": True}
    )
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert result.ok and result.duplicate and result.issue_number == 3


@pytest.mark.asyncio
async def test_submit_region_is_forwarded_when_configured():
    module, _ = _fake_boto3({"ok": True, "issue_number": 1, "issue_url": "u"})
    with patch("src.feedback.intake.boto3", module):
        await submit_issue(PAYLOAD, {**INTAKE, "awsRegion": "ap-southeast-1"})
    assert module.client.call_args.kwargs["region_name"] == "ap-southeast-1"


@pytest.mark.asyncio
async def test_submit_lambda_reports_error():
    module, _ = _fake_boto3({"ok": False, "error": "invalid payload: title 不能为空"})
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert not result.ok and "invalid payload" in result.error


@pytest.mark.asyncio
async def test_submit_function_error_is_a_failure():
    module, _ = _fake_boto3({"errorMessage": "boom"}, function_error="Unhandled")
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert not result.ok and "Unhandled" in result.error


@pytest.mark.asyncio
async def test_submit_swallows_client_exceptions(capsys):
    module = MagicMock()
    module.client.return_value.invoke.side_effect = RuntimeError("network down")
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert not result.ok and "network down" in result.error
    assert "调用 Lambda 失败" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_submit_rejects_non_object_response():
    module, _ = _fake_boto3(["not", "an", "object"])
    with patch("src.feedback.intake.boto3", module):
        result = await submit_issue(PAYLOAD, INTAKE)
    assert not result.ok
