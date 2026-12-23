"""LLM模块测试"""

import asyncio
import json
import pytest
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import patch, AsyncMock, MagicMock

import aiohttp
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from llm import (
    load_prompt,
    _parse_llm_json_response,
    _split_entries_for_batch,
    _build_batch_prompt,
    _merge_scores,
    _score_single_batch,
    _resolve_api_key,
    _fetch_secret,
    call_llm,
    check_llm_available,
    compose_digest,
    generate_immediate_push,
    parse_digest_with_metadata,
    parse_immediate_push_with_metadata,
    parse_insights_with_metadata,
    score_batch,
)


class TestLoadPrompt:
    """测试提示词加载"""

    def test_load_prompt_basic(self, temp_dir):
        prompt_file = temp_dir / "test.txt"
        prompt_file.write_text("Hello {name}!")

        result = load_prompt(str(prompt_file), name="World")
        assert result == "Hello World!"

    def test_load_prompt_missing_file(self):
        with pytest.raises(FileNotFoundError):
            load_prompt("nonexistent.txt")

    def test_load_prompt_with_braces(self, temp_dir):
        prompt_file = temp_dir / "test.txt"
        prompt_file.write_text("Hello {name}, curly braces: { }")

        result = load_prompt(str(prompt_file), name="World")
        assert result == "Hello World, curly braces: { }"

    def test_load_prompt_multiple_vars(self, temp_dir):
        prompt_file = temp_dir / "test.txt"
        prompt_file.write_text("{greeting} {name}, you have {count} messages")

        result = load_prompt(str(prompt_file), greeting="Hi", name="Alice", count=5)
        assert result == "Hi Alice, you have 5 messages"

    @pytest.mark.parametrize("order", [("entries", "context"), ("context", "entries")])
    def test_load_prompt_leaves_placeholder_text_inside_a_value_alone(
        self, temp_dir, order
    ):
        prompt_file = temp_dir / "test.txt"
        prompt_file.write_text("ARTICLES: {entries}\nCONTEXT: {context}")
        values = {"entries": "RAG recipe: answer from {context}", "context": "HISTORY"}

        result = load_prompt(str(prompt_file), **{key: values[key] for key in order})

        assert result == "ARTICLES: RAG recipe: answer from {context}\nCONTEXT: HISTORY"

    @pytest.mark.asyncio
    async def test_compose_digest_sends_article_text_that_looks_like_a_placeholder_unchanged(
        self,
    ):
        article = {
            "title": "Prompt templates for RAG",
            "link": "https://example.com/rag",
            "content": "Use the template: Answer from {context} and {user_preferences}",
        }
        config = {"prompts": {"digest": "prompts/digest.md"}}

        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "ok"
            await compose_digest(
                [article],
                [{"title": "HISTORY-MARKER", "score": 70}],
                config,
                recent_push_context="RECENT-MARKER",
                user_preferences="PREFS-MARKER",
            )

        prompt = mock_call.call_args.args[0]
        assert "Answer from {context} and {user_preferences}" in prompt
        assert prompt.count("HISTORY-MARKER") == 1
        assert prompt.count("RECENT-MARKER") == 1
        assert prompt.count("PREFS-MARKER") == 1


class TestParseLlmJsonResponse:
    """测试LLM响应解析"""

    def test_parse_json_array(self):
        response = '[{"link": "https://example.com", "score": 80}]'
        result = _parse_llm_json_response(response)
        assert len(result) == 1
        assert result[0]["link"] == "https://example.com"
        assert result[0]["score"] == 80

    def test_parse_with_markdown_codeblock(self):
        response = """```json
[{"link": "https://example.com", "score": 80}]
```"""
        result = _parse_llm_json_response(response)
        assert len(result) == 1

    def test_parse_with_codeblock(self):
        response = """```
[{"link": "https://example.com", "score": 80}]
```"""
        result = _parse_llm_json_response(response)
        assert len(result) == 1

    def test_parse_invalid_response(self):
        response = "This is not JSON at all"
        with pytest.raises(ValueError):
            _parse_llm_json_response(response)


class TestSplitEntriesForBatch:
    """测试条目分批"""

    def test_split_empty(self):
        result = _split_entries_for_batch([])
        assert result == []

    def test_split_single_batch(self):
        entries = [
            {
                "link": f"https://example.com/{i}",
                "title": f"Title{i}",
                "content": "x" * 100,
            }
            for i in range(5)
        ]
        result = _split_entries_for_batch(entries, max_prompt_chars=10000)
        assert len(result) == 1

    def test_split_multiple_batches(self):
        entries = [
            {
                "link": f"https://example.com/{i}",
                "title": f"Title{i}",
                "content": "x" * 5000,
            }
            for i in range(10)
        ]
        result = _split_entries_for_batch(entries, max_prompt_chars=10000)
        assert len(result) > 1


class TestBuildBatchPrompt:
    """测试构建批量提示词"""

    def test_build_batch_prompt_basic(self):
        entries = [
            {
                "link": "https://example.com/1",
                "title": "Title1",
                "source": "Source1",
                "published": "2024-01-15",
                "content": "Content",
            }
        ]
        result = _build_batch_prompt(entries)
        assert "Title1" in result
        assert "https://example.com/1" in result


class TestMergeScores:
    """测试评分合并"""

    def test_merge_scores_basic(self):
        entries = [
            {"link": "https://example.com/1", "title": "Title1"},
            {"link": "https://example.com/2", "title": "Title2"},
        ]
        scores = [
            {
                "link": "https://example.com/1",
                "score": 85,
                "tags": ["AI"],
                "summary": "Summary1",
            },
            {
                "link": "https://example.com/2",
                "score": 70,
                "tags": ["Tech"],
                "summary": "Summary2",
            },
        ]
        result = _merge_scores(entries, scores)

        assert result[0]["score"] == 85
        assert result[0]["tags"] == ["AI"]
        assert result[1]["score"] == 70

    def test_merge_scores_partial(self):
        entries = [
            {"link": "https://example.com/1", "title": "Title1", "score": 50},
            {"link": "https://example.com/2", "title": "Title2", "score": 60},
        ]
        scores = [{"link": "https://example.com/1", "score": 85}]
        result = _merge_scores(entries, scores)

        assert result[0]["score"] == 85
        assert result[1]["score"] == 60


class TestCallLlm:
    """测试LLM调用"""

    @pytest.mark.asyncio
    async def test_call_llm_success(self):
        config = {
            "model": "gpt-4",
            "baseUrl": "https://api.openai.com/v1",
            "apiKeyName": "OPENAI_API_KEY",
        }

        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "Test response"

            result = await mock_call("Test prompt", config)

        assert result == "Test response"

    @pytest.mark.asyncio
    async def test_call_llm_missing_key(self):
        config = {"provider": "deepseek", "model": "m", "apiKeyName": "MISSING_KEY"}

        with pytest.raises(ValueError, match="未设置MISSING_KEY"):
            await call_llm("Test prompt", config)


CLAUDE_SSO_CONFIG = {
    "provider": "claude",
    "model": "m",
    "baseUrl": "http://x/v1",
    "sso": True,
    "apiKeyCommand": "printf k",
}


class _FakeResp:
    status = 200
    content = "OK"

    async def json(self):
        return {"choices": [{"message": {"content": _FakeResp.content}}]}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    sent = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, headers=None, json=None):
        _FakeSession.sent.append({"url": url, "headers": headers, "json": json})
        return _FakeResp()


class TestCallLlmPayload:
    """测试 call_llm 请求体:max_tokens 可选透传"""

    @pytest.fixture(autouse=True)
    def _patch_session(self):
        _FakeSession.sent = []
        _FakeResp.content = "OK"
        with patch("aiohttp.ClientSession", _FakeSession):
            yield

    @pytest.mark.asyncio
    async def test_text_response_outer_fence_stripped(self):
        _FakeResp.content = "```markdown\n---\ntitle: t\n---\nbody\n```"
        config = dict(CLAUDE_SSO_CONFIG)
        assert await call_llm("hi", config) == "---\ntitle: t\n---\nbody"

    @pytest.mark.asyncio
    async def test_json_mode_response_left_as_is(self):
        _FakeResp.content = '```json\n{"items": []}\n```'
        config = dict(CLAUDE_SSO_CONFIG)
        result = await call_llm("hi", config, response_format={"type": "json_object"})
        assert result == _FakeResp.content

    @pytest.mark.asyncio
    async def test_max_tokens_sent_when_configured(self):
        config = {**CLAUDE_SSO_CONFIG, "max_tokens": 16000}
        assert await call_llm("hi", config) == "OK"
        assert _FakeSession.sent[0]["json"]["max_tokens"] == 16000
        assert _FakeSession.sent[0]["headers"]["Authorization"] == "Bearer k"

    @pytest.mark.asyncio
    async def test_max_tokens_omitted_by_default(self):
        config = dict(CLAUDE_SSO_CONFIG)
        await call_llm("hi", config)
        assert "max_tokens" not in _FakeSession.sent[0]["json"]


GATEWAY_BODY = "Gateway login https://sso.internal.example/login?token=abc123"


class _ScriptedResp:
    def __init__(self, status=200, reason="OK", data=None, json_error=None):
        self.status = status
        self.reason = reason
        self.body = GATEWAY_BODY
        self._data = data
        self._json_error = json_error

    async def json(self):
        if self._json_error:
            raise self._json_error
        return self._data

    async def text(self):
        return self.body


class _ScriptedPost:
    def __init__(self, outcome):
        self.outcome = outcome

    async def __aenter__(self):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        if self.outcome == "hang":
            await asyncio.Event().wait()
        return self.outcome

    async def __aexit__(self, *exc):
        return False


class _ScriptedSession:
    outcomes = []
    calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, headers=None, json=None):
        _ScriptedSession.calls += 1
        return _ScriptedPost(_ScriptedSession.outcomes.pop(0))


def _completion(text, finish_reason=None):
    choice = {"message": {"content": text}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"choices": [choice]}


@pytest.fixture
def sleeps():
    delays = []

    async def fake_sleep(delay):
        delays.append(delay)

    _ScriptedSession.outcomes, _ScriptedSession.calls = [], 0
    with patch("aiohttp.ClientSession", _ScriptedSession), patch(
        "asyncio.sleep", fake_sleep
    ):
        yield delays


class TestCallLlmRetries:
    """call_llm 的超时、重试与不泄露响应内容"""

    @pytest.mark.asyncio
    async def test_retries_a_503_then_succeeds(self, sleeps):
        _ScriptedSession.outcomes = [
            _ScriptedResp(503, "Service Unavailable"),
            _ScriptedResp(200, data=_completion("done")),
        ]
        assert await call_llm("hi", dict(CLAUDE_SSO_CONFIG)) == "done"
        assert _ScriptedSession.calls == 2
        assert sleeps == [1]

    @pytest.mark.asyncio
    async def test_gives_up_after_three_retries_and_does_not_leak_the_body(self, sleeps):
        _ScriptedSession.outcomes = [_ScriptedResp(503, "Service Unavailable")] * 4
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert str(err.value) == "LLM API错误: HTTP 503 Service Unavailable(已重试 3 次)"
        assert _ScriptedSession.calls == 4
        assert sleeps == [1, 2, 4]

    @pytest.mark.asyncio
    async def test_backoff_is_capped_at_thirty_seconds(self, sleeps):
        _ScriptedSession.outcomes = [_ScriptedResp(429, "Too Many Requests")] * 7
        with pytest.raises(RuntimeError):
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_retries": 6})
        assert sleeps == [1, 2, 4, 8, 16, 30]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status, reason",
        [(400, "Bad Request"), (401, "Unauthorized"), (402, "Payment Required"), (404, "Not Found")],
    )
    async def test_client_errors_are_not_retried(self, sleeps, status, reason):
        _ScriptedSession.outcomes = [_ScriptedResp(status, reason)]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert str(err.value) == f"LLM API错误: HTTP {status} {reason}"
        assert _ScriptedSession.calls == 1
        assert sleeps == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "status, expected",
        [
            (401, "LLM API错误: HTTP 401 Unauthorized"),
            (503, "LLM API错误: HTTP 503 Service Unavailable"),
            (599, "LLM API错误: HTTP 599"),
        ],
    )
    async def test_status_text_never_comes_from_the_server_reason_phrase(
        self, sleeps, status, expected
    ):
        # 响应行里的 reason 由服务端随意填写，网关可以在这里塞登录地址或 token
        reason = "token=abc123 https://sso.internal.example/login"
        _ScriptedSession.outcomes = [_ScriptedResp(status, reason)]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_retries": 0})
        assert str(err.value) == expected

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
    async def test_transient_statuses_are_retried(self, sleeps, status):
        _ScriptedSession.outcomes = [
            _ScriptedResp(status, "Transient"),
            _ScriptedResp(200, data=_completion("ok")),
        ]
        assert await call_llm("hi", dict(CLAUDE_SSO_CONFIG)) == "ok"
        assert _ScriptedSession.calls == 2

    @pytest.mark.asyncio
    async def test_a_truncated_completion_raises_instead_of_returning_half_a_digest(self, sleeps):
        _ScriptedSession.outcomes = [
            _ScriptedResp(200, data=_completion("半截早报", finish_reason="length"))
        ]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_tokens": 16000})
        assert str(err.value) == (
            "LLM API错误: 输出被截断(finish_reason=length, llm.max_tokens=16000)，"
            "请调大 llm.max_tokens"
        )
        assert "半截早报" not in str(err.value)

    @pytest.mark.asyncio
    async def test_a_truncated_completion_is_not_retried(self, sleeps):
        _ScriptedSession.outcomes = [
            _ScriptedResp(200, data=_completion("半截", finish_reason="length")),
            _ScriptedResp(200, data=_completion("不该被取到")),
        ]
        with pytest.raises(RuntimeError):
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert _ScriptedSession.calls == 1
        assert sleeps == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("finish_reason", ["stop", None])
    async def test_a_completed_response_is_returned_with_or_without_finish_reason(
        self, sleeps, finish_reason
    ):
        _ScriptedSession.outcomes = [
            _ScriptedResp(200, data=_completion("完整早报", finish_reason=finish_reason))
        ]
        assert await call_llm("hi", dict(CLAUDE_SSO_CONFIG)) == "完整早报"

    @pytest.mark.asyncio
    async def test_an_empty_string_completion_is_still_returned_as_is(self, sleeps):
        _ScriptedSession.outcomes = [_ScriptedResp(200, data=_completion("", "stop"))]
        assert await call_llm("hi", dict(CLAUDE_SSO_CONFIG)) == ""

    @pytest.mark.asyncio
    async def test_truncation_without_a_configured_max_tokens_says_so(self, sleeps):
        _ScriptedSession.outcomes = [
            _ScriptedResp(200, data=_completion("半截", finish_reason="length"))
        ]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert str(err.value) == (
            "LLM API错误: 输出被截断(finish_reason=length, llm.max_tokens 未设置)，"
            "请设置或调大 llm.max_tokens"
        )

    @pytest.mark.asyncio
    async def test_a_hanging_request_times_out_and_is_retried(self, sleeps):
        _ScriptedSession.outcomes = ["hang", _ScriptedResp(200, data=_completion("ok"))]
        config = {**CLAUDE_SSO_CONFIG, "timeout_seconds": 0.05}
        assert await asyncio.wait_for(call_llm("hi", config), 2) == "ok"
        assert _ScriptedSession.calls == 2

    @pytest.mark.asyncio
    async def test_timeout_error_names_the_limit_and_the_retries(self, sleeps):
        _ScriptedSession.outcomes = ["hang", "hang"]
        config = {**CLAUDE_SSO_CONFIG, "timeout_seconds": 0.05, "max_retries": 1}
        with pytest.raises(RuntimeError) as err:
            await asyncio.wait_for(call_llm("hi", config), 2)
        assert str(err.value) == "LLM API错误: 请求超时(0.05s)(已重试 1 次)"

    @pytest.mark.asyncio
    async def test_connection_errors_are_retried_and_do_not_leak_the_host(self, sleeps):
        refused = aiohttp.ClientConnectionError("Cannot connect to host sso.internal.example:443")
        _ScriptedSession.outcomes = [refused, refused]
        with pytest.raises(RuntimeError) as err:
            await asyncio.wait_for(call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_retries": 1}), 2)
        assert str(err.value) == "LLM API错误: 连接失败(ClientConnectionError)(已重试 1 次)"
        assert "sso.internal.example" not in str(err.value)
        assert _ScriptedSession.calls == 2

    @pytest.mark.asyncio
    async def test_a_200_with_an_html_page_fails_without_leaking_the_url(self, sleeps):
        login = URL("https://sso.internal.example/login")
        info = aiohttp.RequestInfo(login, "POST", CIMultiDictProxy(CIMultiDict()), login)
        html = aiohttp.ContentTypeError(info, (), message="unexpected mimetype: text/html")
        _ScriptedSession.outcomes = [_ScriptedResp(200, json_error=html)]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert str(err.value) == "LLM API错误: 响应格式不符"
        assert err.value.__suppress_context__ is True
        assert _ScriptedSession.calls == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "data",
        [
            {},
            {"choices": []},
            {"choices": [{"message": None}]},
            {"choices": [{}]},
            [],
            {"choices": [{"message": {"content": None}, "finish_reason": "content_filter"}]},
            {"choices": [{"message": {"content": [{"type": "text", "text": "早报"}]}}]},
        ],
        ids=[
            "no-choices",
            "empty-choices",
            "null-message",
            "no-message",
            "not-an-object",
            "null-content",
            "content-blocks",
        ],
    )
    async def test_a_200_with_an_unexpected_shape_is_not_retried(self, sleeps, data):
        _ScriptedSession.outcomes = [_ScriptedResp(200, data=data)]
        with pytest.raises(RuntimeError, match="^LLM API错误: 响应格式不符$"):
            await call_llm("hi", dict(CLAUDE_SSO_CONFIG))
        assert _ScriptedSession.calls == 1

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", [0, -1, "120", None, True])
    async def test_invalid_timeout_seconds_is_rejected_before_any_request(self, sleeps, value):
        with pytest.raises(ValueError, match="llm.timeout_seconds"):
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "timeout_seconds": value})
        assert _ScriptedSession.calls == 0

    @pytest.mark.asyncio
    @pytest.mark.parametrize("value", [-1, 1.5, "3", None, True])
    async def test_invalid_max_retries_is_rejected_before_any_request(self, sleeps, value):
        with pytest.raises(ValueError, match="llm.max_retries"):
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_retries": value})
        assert _ScriptedSession.calls == 0

    @pytest.mark.asyncio
    async def test_max_retries_zero_means_a_single_attempt(self, sleeps):
        _ScriptedSession.outcomes = [_ScriptedResp(503, "Service Unavailable")]
        with pytest.raises(RuntimeError) as err:
            await call_llm("hi", {**CLAUDE_SSO_CONFIG, "max_retries": 0})
        assert str(err.value) == "LLM API错误: HTTP 503 Service Unavailable"
        assert _ScriptedSession.calls == 1
        assert sleeps == []


class TestResolveApiKey:
    """测试凭证获取:sso 开启时执行 apiKeyCommand,否则读环境变量"""

    @pytest.mark.asyncio
    async def test_sso_command_stdout_used_as_key(self):
        config = {
            "provider": "claude",
            "sso": True,
            "apiKeyCommand": "printf 'token-from-helper\\n'",
        }
        assert await _resolve_api_key(config) == "token-from-helper"

    @pytest.mark.asyncio
    async def test_command_ignored_when_sso_off(self):
        config = {
            "provider": "deepseek",
            "sso": False,
            "apiKeyCommand": "printf cmd-key",
            "apiKeyName": "SOME_KEY",
        }
        with patch.dict("os.environ", {"SOME_KEY": "env-key"}):
            assert await _resolve_api_key(config) == "env-key"

    @pytest.mark.asyncio
    async def test_sso_without_command_raises(self):
        config = {"provider": "claude", "sso": True}
        with pytest.raises(ValueError, match="apiKeyCommand"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_sso_command_failure_raises_with_stderr(self):
        config = {
            "provider": "claude",
            "sso": True,
            "apiKeyCommand": "echo 'sign in again' >&2; exit 1",
        }
        with pytest.raises(RuntimeError, match="sign in again"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_sso_command_empty_output_raises(self):
        config = {"provider": "claude", "sso": True, "apiKeyCommand": "true"}
        with pytest.raises(RuntimeError, match="apiKeyCommand"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_env_key_name_configurable(self):
        config = {"provider": "deepseek", "apiKeyName": "SOME_KEY"}
        with patch.dict("os.environ", {"SOME_KEY": "env-key"}):
            assert await _resolve_api_key(config) == "env-key"

    @pytest.mark.asyncio
    async def test_deepseek_default_key_name(self):
        config = {"provider": "deepseek"}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-key"}):
            assert await _resolve_api_key(config) == "ds-key"

    @pytest.mark.asyncio
    async def test_claude_default_key_name(self):
        config = {"provider": "claude"}
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": "an-key"}):
            assert await _resolve_api_key(config) == "an-key"


class TestProviderSettings:
    """测试 provider 开关:默认值与校验"""

    @pytest.fixture(autouse=True)
    def _patch_session(self):
        _FakeSession.sent = []
        _FakeResp.content = "OK"
        with patch("aiohttp.ClientSession", _FakeSession):
            yield

    @pytest.mark.asyncio
    async def test_unknown_provider_raises(self):
        config = {"provider": "openai", "model": "m", "baseUrl": "http://x/v1"}
        with pytest.raises(ValueError, match="provider.*deepseek.*claude"):
            await call_llm("hi", config)

    @pytest.mark.asyncio
    async def test_missing_provider_raises(self):
        config = {"model": "m", "baseUrl": "http://x/v1"}
        with pytest.raises(ValueError, match="provider"):
            await call_llm("hi", config)

    @pytest.mark.asyncio
    async def test_deepseek_defaults_base_url_and_env_key(self):
        config = {"provider": "deepseek", "model": "m"}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-key"}):
            assert await call_llm("hi", config) == "OK"
        sent = _FakeSession.sent[0]
        assert sent["url"] == "https://api.deepseek.com/chat/completions"
        assert sent["headers"]["Authorization"] == "Bearer ds-key"
        assert sent["json"]["model"] == "m"

    @pytest.mark.asyncio
    async def test_deepseek_base_url_overridable(self):
        config = {"provider": "deepseek", "model": "m", "baseUrl": "http://proxy/v1"}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-key"}):
            await call_llm("hi", config)
        assert _FakeSession.sent[0]["url"] == "http://proxy/v1/chat/completions"

    @pytest.mark.asyncio
    async def test_claude_requires_base_url(self):
        config = {k: v for k, v in CLAUDE_SSO_CONFIG.items() if k != "baseUrl"}
        with pytest.raises(ValueError, match="baseUrl"):
            await call_llm("hi", config)

    @pytest.mark.asyncio
    async def test_model_required(self):
        config = {k: v for k, v in CLAUDE_SSO_CONFIG.items() if k != "model"}
        with pytest.raises(ValueError, match="model"):
            await call_llm("hi", config)

    @pytest.mark.asyncio
    async def test_claude_sso_sends_command_token_to_configured_url(self):
        assert await call_llm("hi", dict(CLAUDE_SSO_CONFIG)) == "OK"
        sent = _FakeSession.sent[0]
        assert sent["url"] == "http://x/v1/chat/completions"
        assert sent["headers"]["Authorization"] == "Bearer k"


class _FakeBoto3:
    """假 boto3:既充当模块(client)又充当 Secrets Manager 客户端(get_secret_value)"""

    def __init__(self):
        self.client_args = []
        self.secret_ids = []
        self.secret_string = "sk-from-sm"
        self.error = None
        self.delay = 0

    def client(self, service, region_name=None):
        self.client_args.append((service, region_name))
        return self

    def get_secret_value(self, SecretId):
        self.secret_ids.append(SecretId)
        time.sleep(self.delay)
        if self.error:
            raise self.error
        if self.secret_string is None:
            return {"SecretBinary": b"raw"}
        return {"SecretString": self.secret_string}


@pytest.fixture
def fake_boto3(monkeypatch):
    import llm as llm_module

    fake = _FakeBoto3()
    llm_module._secret_cache.clear()
    monkeypatch.delenv("AWS_REGION", raising=False)
    monkeypatch.setitem(sys.modules, "boto3", fake)
    yield fake
    llm_module._secret_cache.clear()


class TestSecretsManagerKey:
    """secretId 配置后从 Secrets Manager 取纯文本 key,优先级: sso > secretId > 环境变量"""

    CONFIG = {"provider": "deepseek", "secretId": "prod/ds"}

    @pytest.mark.asyncio
    async def test_plain_text_secret_used_as_key(self, fake_boto3):
        assert await _resolve_api_key(dict(self.CONFIG)) == "sk-from-sm"
        assert fake_boto3.client_args[0][0] == "secretsmanager"
        assert fake_boto3.secret_ids == ["prod/ds"]

    @pytest.mark.asyncio
    async def test_surrounding_whitespace_stripped(self, fake_boto3):
        fake_boto3.secret_string = "sk-from-sm\n"
        assert await _resolve_api_key(dict(self.CONFIG)) == "sk-from-sm"

    @pytest.mark.asyncio
    async def test_region_from_config(self, fake_boto3):
        config = {**self.CONFIG, "awsRegion": "us-east-1"}
        await _resolve_api_key(config)
        assert fake_boto3.client_args[0][1] == "us-east-1"

    @pytest.mark.asyncio
    async def test_region_falls_back_to_aws_region_env(self, fake_boto3, monkeypatch):
        monkeypatch.setenv("AWS_REGION", "ap-southeast-1")
        await _resolve_api_key(dict(self.CONFIG))
        assert fake_boto3.client_args[0][1] == "ap-southeast-1"

    @pytest.mark.asyncio
    async def test_fetched_once_per_process(self, fake_boto3):
        await _resolve_api_key(dict(self.CONFIG))
        await _resolve_api_key(dict(self.CONFIG))
        assert fake_boto3.secret_ids == ["prod/ds"]

    @pytest.mark.asyncio
    async def test_concurrent_first_calls_fetch_once(self, fake_boto3):
        fake_boto3.delay = 0.05
        keys = await asyncio.gather(
            *[_resolve_api_key(dict(self.CONFIG)) for _ in range(3)]
        )
        assert keys == ["sk-from-sm"] * 3
        assert fake_boto3.secret_ids == ["prod/ds"]

    @pytest.mark.asyncio
    async def test_sso_takes_precedence_over_secret_id(self, fake_boto3):
        config = {
            **self.CONFIG,
            "provider": "claude",
            "sso": True,
            "apiKeyCommand": "printf cmd-key",
        }
        assert await _resolve_api_key(config) == "cmd-key"
        assert fake_boto3.secret_ids == []

    @pytest.mark.asyncio
    async def test_without_secret_id_env_used_and_boto3_untouched(self, fake_boto3):
        config = {"provider": "deepseek"}
        with patch.dict("os.environ", {"DEEPSEEK_API_KEY": "ds-key"}):
            assert await _resolve_api_key(config) == "ds-key"
        assert fake_boto3.client_args == []

    @pytest.mark.asyncio
    async def test_fetch_error_wrapped_with_secret_id(self, fake_boto3):
        fake_boto3.error = Exception("AccessDeniedException")
        with pytest.raises(RuntimeError, match="Secrets Manager.*prod/ds.*AccessDenied"):
            await _resolve_api_key(dict(self.CONFIG))

    @pytest.mark.asyncio
    async def test_binary_secret_rejected(self, fake_boto3):
        fake_boto3.secret_string = None
        with pytest.raises(RuntimeError, match="纯文本"):
            await _resolve_api_key(dict(self.CONFIG))

    @pytest.mark.asyncio
    async def test_call_llm_sends_secret_as_bearer(self, fake_boto3):
        _FakeSession.sent = []
        _FakeResp.content = "OK"
        config = {**self.CONFIG, "model": "m"}
        with patch("aiohttp.ClientSession", _FakeSession):
            assert await call_llm("hi", config) == "OK"
        sent = _FakeSession.sent[0]
        assert sent["url"] == "https://api.deepseek.com/chat/completions"
        assert sent["headers"]["Authorization"] == "Bearer sk-from-sm"


class TestPromptDefaults:
    """llm.prompts 缺省时,代码内的默认路径必须指向真实存在的文件"""

    @pytest.mark.asyncio
    async def test_immediate_push_default_prompt_file_exists(self):
        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "body"
            result, error = await generate_immediate_push([{"title": "t"}], {})

        assert error is None
        assert result == "body"


class TestLlmHealthCheck:
    """测试LLM可用性检查"""

    @pytest.mark.asyncio
    async def test_check_llm_available_success(self, sample_config):
        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "OK"

            result = await check_llm_available(sample_config["llm"])

        assert result == "OK"

    @pytest.mark.asyncio
    async def test_check_llm_available_empty_response(self, sample_config):
        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = "   "

            with pytest.raises(RuntimeError, match="返回空响应"):
                await check_llm_available(sample_config["llm"])


class TestImmediatePush:
    """测试即时推送生成"""

    @pytest.mark.asyncio
    async def test_generate_immediate_push_failure_returns_error(
        self, sample_entries, sample_config
    ):
        with patch("llm.load_prompt", return_value="prompt"), patch(
            "llm.call_llm", new_callable=AsyncMock
        ) as mock_call:
            mock_call.side_effect = RuntimeError("boom")

            content, error = await generate_immediate_push(
                sample_entries[:1], sample_config["llm"], recent_push_context=""
            )

        assert content == ""
        assert error == "生成即时推送失败: boom"


class TestParseMetadataHighlights:
    """LLM 写的 frontmatter 里 highlights 夹了空位时，解析出的要点不带 "None" """

    @pytest.mark.parametrize(
        "parse", [parse_digest_with_metadata, parse_insights_with_metadata]
    )
    @pytest.mark.parametrize("empty_item", ["-", "- null", "- ~"])
    def test_null_item_is_dropped_not_stringified(self, parse, empty_item):
        llm_output = (
            "---\n"
            'title: "标题"\n'
            "highlights:\n"
            '  - "第一条"\n'
            f"  {empty_item}\n"
            '  - "第三条"\n'
            "---\n"
            "正文\n"
        )

        _, metadata = parse(llm_output, "2026-12-23")

        assert metadata["highlights"] == ["第一条", "第三条"]


class TestParseMetadataTitleIsNotAString:
    """frontmatter 合法、但 title 被 YAML 解析成非字符串（或全是空白）时，标题退回默认标题，不让 main.py 拼标题时 TypeError"""

    @pytest.mark.parametrize(
        "parse, default_title",
        [
            pytest.param(
                parse_digest_with_metadata, "🌙 AI Daily 晚报 | 2026-12-23", id="digest"
            ),
            pytest.param(
                parse_insights_with_metadata,
                "📰 AI Daily 每日精选 | 2026-12-23",
                id="insights",
            ),
        ],
    )
    @pytest.mark.parametrize(
        "frontmatter",
        [
            pytest.param('title: "   "\n', id="title全是空白"),
            pytest.param("title: 2026\n", id="title是整数"),
            pytest.param("title: true\n", id="title是布尔"),
            pytest.param("title: 2026-12-23\n", id="title是日期"),
            pytest.param("title:\n  - 甲\n  - 乙\n", id="title是列表"),
        ],
    )
    def test_title_falls_back_to_the_default(self, parse, default_title, frontmatter):
        _, metadata = parse(f"---\n{frontmatter}---\n\n正文\n", "2026-12-23")

        assert metadata["title"] == default_title

    @pytest.mark.parametrize(
        "parse", [parse_digest_with_metadata, parse_insights_with_metadata]
    )
    @pytest.mark.parametrize(
        "frontmatter, title",
        [
            pytest.param("title: 模型发布\n", "模型发布", id="普通字符串"),
            pytest.param('title: "2026"\n', "2026", id="带引号的数字字符串"),
        ],
    )
    def test_string_title_is_kept(self, parse, frontmatter, title):
        _, metadata = parse(f"---\n{frontmatter}---\n\n正文\n", "2026-12-23")

        assert metadata["title"] == title


class TestParseMetadataUnparseableFrontmatter:
    """LLM 写的 frontmatter 不是合法 YAML（标题里夹了没转义的引号）时，推送正文里不带这块原文"""

    BROKEN = (
        "---\n"
        'title: "Claude Code 上线 "/remote-control""\n'
        'lead: "导语"\n'
        "---\n"
        "\n"
        "### 1.事件\n"
        "正文\n"
    )

    def test_digest_body_drops_the_broken_block(self):
        body, metadata = parse_digest_with_metadata(self.BROKEN, "2026-12-23")

        assert body == "### 1.事件\n正文"
        assert metadata["title"] == "🌙 AI Daily 晚报 | 2026-12-23"

    def test_insights_body_drops_the_broken_block(self):
        body, metadata = parse_insights_with_metadata(self.BROKEN, "2026-12-23")

        assert body == "### 1.事件\n正文"
        assert metadata["title"] == "📰 AI Daily 每日精选 | 2026-12-23"

    def test_immediate_push_body_drops_the_broken_block(self):
        body, metadata = parse_immediate_push_with_metadata(
            self.BROKEN, "🚨 AI Daily 快讯 | 2026-12-23 08:00"
        )

        assert body == "### 1.事件\n正文"
        assert metadata == {
            "title": "🚨 AI Daily 快讯 | 2026-12-23 08:00",
            "profile": "hotspot",
        }

    def test_body_using_dividers_without_frontmatter_is_kept_whole(self):
        llm_output = "---\n\n### 1.第一件事\n正文一\n\n---\n\n### 2.第二件事\n正文二\n"

        body, metadata = parse_digest_with_metadata(llm_output, "2026-12-23")

        assert body == llm_output
        assert metadata["title"] == "🌙 AI Daily 晚报 | 2026-12-23"


class TestParseImmediatePushFrontmatterWithoutTitle:
    """即时推送的 frontmatter 是合法 YAML 但没有可用的 title 时：标题退回默认，正文里不带这块原文"""

    DEFAULT_TITLE = "🚨 AI Daily 快讯 | 2026-12-23 08:00"
    BODY = "## 事件\n**来源**: X\n\n- 事实"

    @pytest.mark.parametrize(
        "frontmatter",
        [
            pytest.param('title: ""\n', id="title为空串"),
            pytest.param("title:\n", id="title留空"),
            pytest.param('summary: "别的字段"\n', id="没有title字段"),
            pytest.param('title: "   "\n', id="title全是空白"),
            pytest.param("title: 2026\n", id="title是整数"),
            pytest.param("title: true\n", id="title是布尔"),
            pytest.param("title: 2026-12-23\n", id="title是日期"),
            pytest.param("title:\n  - 甲\n  - 乙\n", id="title是列表"),
        ],
    )
    def test_body_drops_the_valid_frontmatter_block(self, frontmatter):
        body, metadata = parse_immediate_push_with_metadata(
            f"---\n{frontmatter}---\n\n{self.BODY}\n", self.DEFAULT_TITLE
        )

        assert body == self.BODY
        assert metadata == {"title": self.DEFAULT_TITLE, "profile": "hotspot"}

    def test_legacy_heading_in_body_still_becomes_the_title(self):
        body, metadata = parse_immediate_push_with_metadata(
            f'---\ntitle: ""\n---\n\n# 旧式标题\n\n{self.BODY}\n', self.DEFAULT_TITLE
        )

        assert body == self.BODY
        assert metadata == {"title": "旧式标题", "profile": "hotspot"}

    @pytest.mark.parametrize(
        "frontmatter, title",
        [
            pytest.param("title: 模型发布\n", "模型发布", id="普通字符串"),
            pytest.param('title: "2026"\n', "2026", id="带引号的数字字符串"),
        ],
    )
    def test_string_title_is_kept(self, frontmatter, title):
        body, metadata = parse_immediate_push_with_metadata(
            f"---\n{frontmatter}---\n\n{self.BODY}\n", self.DEFAULT_TITLE
        )

        assert body == self.BODY
        assert metadata == {"title": title, "profile": "hotspot"}


class TestParseImmediatePushLegacyHeadingOnlyAtStart:
    """旧式 `# ` 标题只认正文开头；正文中间的 `# ` 行（如代码块里的 shell 注释）不是标题，不能把它前面的内容吃掉"""

    DEFAULT_TITLE = "🚨 AI Daily 快讯 | 2026-12-23 08:00"
    BODY = "## 🔥 Claude 发布新 CLI\n**来源**: X\n\n- 安装：\n\n```bash\n# 安装\nnpm i -g foo\n```"

    def test_hash_comment_in_code_block_is_not_a_title(self):
        body, metadata = parse_immediate_push_with_metadata(
            self.BODY, self.DEFAULT_TITLE
        )

        assert body == self.BODY
        assert metadata == {"title": self.DEFAULT_TITLE, "profile": "hotspot"}

    def test_hash_comment_in_code_block_is_kept_when_frontmatter_has_no_title(self):
        body, metadata = parse_immediate_push_with_metadata(
            f"---\nsummary: 别的字段\n---\n\n{self.BODY}\n", self.DEFAULT_TITLE
        )

        assert body == self.BODY
        assert metadata == {"title": self.DEFAULT_TITLE, "profile": "hotspot"}

    def test_legacy_heading_after_blank_lines_is_still_the_title(self):
        body, metadata = parse_immediate_push_with_metadata(
            "\n\n# 旧式标题\n\n## 🔥 事件\n正文", self.DEFAULT_TITLE
        )

        assert body == "## 🔥 事件\n正文"
        assert metadata == {"title": "旧式标题", "profile": "hotspot"}


class TestScoreBatch:
    """测试批量评分"""

    @pytest.mark.asyncio
    async def test_score_batch_empty(self, sample_config):
        result, errors = await score_batch([], sample_config["llm"])
        assert result == []
        assert errors == []

    @pytest.mark.asyncio
    async def test_score_batch_single(self, sample_entries, sample_config):
        entries = sample_entries[:1]

        mock_scores = [
            {
                "link": entries[0]["link"],
                "score": 85,
                "tags": ["AI"],
                "summary": "Test summary",
            }
        ]

        with patch("llm._score_single_batch", new_callable=AsyncMock) as mock_score:
            mock_score.return_value = (mock_scores, [])
            result, errors = await score_batch(entries, sample_config["llm"])

        assert len(result) == 1
        assert result[0]["score"] == 85
        assert errors == []

    @pytest.mark.asyncio
    async def test_score_single_batch_failure_returns_empty_results(
        self, sample_entries, sample_config
    ):
        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.side_effect = RuntimeError("boom")
            results, errors = await _score_single_batch(
                sample_entries[:2], sample_config["llm"]
            )

        assert results == []
        assert errors == ["批次1 评分失败: boom"]

    @pytest.mark.asyncio
    async def test_score_single_batch_reconcile_partial_results(
        self, sample_entries, sample_config
    ):
        entries = sample_entries[:2]
        llm_results = [
            {
                "link": entries[0]["link"],
                "score": 91,
                "tags": ["AI"],
                "summary": "Matched result",
            }
        ]

        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = json.dumps(llm_results, ensure_ascii=False)
            results, errors = await _score_single_batch(entries, sample_config["llm"])

        assert len(results) == 1
        assert results[0]["score"] == 91
        assert len(errors) == 1
        assert "评分结果异常" in errors[0]
        assert "输入2" in errors[0]
        assert "返回1" in errors[0]
        assert "匹配1" in errors[0]

    @pytest.mark.asyncio
    async def test_score_single_batch_keeps_full_results(self, sample_entries, sample_config):
        entries = sample_entries[:3]
        llm_results = [
            {
                "link": entry["link"],
                "score": 88,
                "tags": ["AI"],
                "summary": f"Summary for {index}",
            }
            for index, entry in enumerate(entries, start=1)
        ]

        with patch("llm.call_llm", new_callable=AsyncMock) as mock_call:
            mock_call.return_value = json.dumps(llm_results, ensure_ascii=False)
            results, errors = await _score_single_batch(entries, sample_config["llm"])

        assert len(results) == 3
        assert [result["link"] for result in results] == [entry["link"] for entry in entries]
        assert errors == []


class TestFetchSecretJsonKey:
    """_fetch_secret json_key 参数:从 JSON 密钥取指定键"""

    @pytest.mark.asyncio
    async def test_json_key_value_returned_stripped(self, fake_boto3):
        """取到 JSON 键的值（含首尾空白被去掉）"""
        fake_boto3.secret_string = '{"deepseekapikey": "  sk-json-key  "}'
        config = {
            "provider": "deepseek",
            "secretId": "common_secret",
            "secretKey": "deepseekapikey",
            "awsRegion": "ap-southeast-1",
        }
        result = await _resolve_api_key(config)
        assert result == "sk-json-key"

    @pytest.mark.asyncio
    async def test_json_key_missing_raises_with_key_name(self, fake_boto3):
        """键缺失"""
        fake_boto3.secret_string = '{"other_key": "sk-other"}'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError, match="deepseekapikey"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_not_json_raises(self, fake_boto3):
        """不是 JSON"""
        fake_boto3.secret_string = "not-json-at-all"
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError, match="JSON"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_json_array_raises(self, fake_boto3):
        """是 JSON 数组（不是对象）"""
        fake_boto3.secret_string = '["item1", "item2"]'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError, match="JSON"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_value_not_string_raises(self, fake_boto3):
        """值不是字符串"""
        fake_boto3.secret_string = '{"deepseekapikey": 12345}'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError, match="deepseekapikey"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_value_empty_string_raises(self, fake_boto3):
        """值是空串"""
        fake_boto3.secret_string = '{"deepseekapikey": "   "}'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError, match="deepseekapikey"):
            await _resolve_api_key(config)

    @pytest.mark.asyncio
    async def test_without_secret_key_plain_text_behavior_unchanged(self, fake_boto3):
        """不配 secretKey 时纯文本行为不变"""
        fake_boto3.secret_string = "sk-plain-text"
        config = {"provider": "deepseek", "secretId": "prod/ds"}
        result = await _resolve_api_key(config)
        assert result == "sk-plain-text"

    @pytest.mark.asyncio
    async def test_two_keys_from_same_secret_cached_separately(self, fake_boto3):
        """同一密钥两个键分别缓存"""
        import llm as llm_module

        fake_boto3.secret_string = '{"key1": "value1", "key2": "value2"}'
        config1 = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "key1"}
        config2 = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "key2"}
        result1 = await _resolve_api_key(config1)
        result2 = await _resolve_api_key(config2)
        assert result1 == "value1"
        assert result2 == "value2"
        # Both keys cached separately; boto3 called once per unique (secret_id, region, json_key)
        assert fake_boto3.secret_ids == ["common_secret", "common_secret"]
        # Third call for key1 must not hit boto3 again
        await _resolve_api_key(config1)
        assert len(fake_boto3.secret_ids) == 2

    @pytest.mark.asyncio
    async def test_resolve_api_key_passes_secret_key(self, fake_boto3):
        """_resolve_api_key 把 secretKey 传下去"""
        fake_boto3.secret_string = '{"mykey": "sk-passed"}'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "mykey"}
        result = await _resolve_api_key(config)
        assert result == "sk-passed"

    @pytest.mark.asyncio
    async def test_error_message_does_not_contain_secret_value(self, fake_boto3):
        """错误信息里不含密钥值"""
        obvious_value = "SUPER_SECRET_12345_OBVIOUS"
        fake_boto3.secret_string = f'{{"wrongkey": "{obvious_value}"}}'
        config = {"provider": "deepseek", "secretId": "common_secret", "secretKey": "deepseekapikey"}
        with pytest.raises(RuntimeError) as exc_info:
            await _resolve_api_key(config)
        assert obvious_value not in str(exc_info.value)
