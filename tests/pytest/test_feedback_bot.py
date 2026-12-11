"""discord.py 适配层与 CLI 测试（用假消息对象，不连 Discord）"""

import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

discord = pytest.importorskip("discord")

from src.feedback.bot import FeedbackClient, _quoted_text  # noqa: E402
from src.feedback.handler import FeedbackHandler  # noqa: E402


def fake_message(id=1, author_id=20, bot=False, channel_id=10, content="hi", reference=None, created_at=None):
    return SimpleNamespace(
        id=id,
        author=SimpleNamespace(id=author_id, bot=bot),
        channel=SimpleNamespace(id=channel_id, fetch_message=AsyncMock()),
        content=content,
        reference=reference,
        created_at=created_at or datetime.now(timezone.utc),
        reply=AsyncMock(),
    )


@pytest.fixture
def handler(sample_config, tmp_path):
    config = {
        **sample_config,
        "feedback": {
            "enabled": True,
            "channel_id": "10",
            "allowed_user_id": "20",
            "cursor_file": str(tmp_path / "cursor.json"),
            "preferences_dir": str(tmp_path / "prefs"),
            "intake": {"function_name": "fn", "project": "ai-daily"},
        },
    }
    return FeedbackHandler(config, data_dir=str(tmp_path))


@pytest.mark.asyncio
async def test_quoted_text_none_without_reference():
    assert await _quoted_text(fake_message()) is None


@pytest.mark.asyncio
async def test_quoted_text_uses_resolved_message():
    resolved = MagicMock(spec=discord.Message)
    resolved.content = "orig"
    message = fake_message(reference=SimpleNamespace(message_id=5, resolved=resolved))
    assert await _quoted_text(message) == "orig"
    message.channel.fetch_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_quoted_text_fetches_when_not_resolved():
    message = fake_message(reference=SimpleNamespace(message_id=5, resolved=None))
    message.channel.fetch_message.return_value = SimpleNamespace(content="fetched")
    assert await _quoted_text(message) == "fetched"
    message.channel.fetch_message.assert_awaited_once_with(5)


@pytest.mark.asyncio
async def test_quoted_text_none_when_fetch_fails():
    message = fake_message(reference=SimpleNamespace(message_id=5, resolved=None))
    message.channel.fetch_message.side_effect = discord.HTTPException(
        MagicMock(status=404, reason="x"), "gone"
    )
    assert await _quoted_text(message) is None


@pytest.mark.asyncio
async def test_process_replies_with_handler_output(handler):
    client = FeedbackClient(handler, 10)
    handler.handle = AsyncMock(return_value="✅ done")
    message = fake_message()
    await client._process(message)
    message.reply.assert_awaited_once_with("✅ done", mention_author=False)


@pytest.mark.asyncio
async def test_process_skips_unwanted_and_silent_results(handler):
    client = FeedbackClient(handler, 10)
    handler.handle = AsyncMock(return_value=None)
    other_user = fake_message(author_id=99)
    await client._process(other_user)
    handler.handle.assert_not_awaited()
    quiet = fake_message()
    await client._process(quiet)
    quiet.reply.assert_not_awaited()


@pytest.mark.asyncio
async def test_process_survives_handler_exception(handler):
    client = FeedbackClient(handler, 10)
    handler.handle = AsyncMock(side_effect=RuntimeError("boom"))
    message = fake_message()
    await client._process(message)
    assert message.reply.await_args.args[0].startswith("⚠️")


@pytest.mark.asyncio
async def test_process_survives_quoted_text_failure(handler):
    client = FeedbackClient(handler, 10)
    handler.handle = AsyncMock(return_value="✅ done")
    message = fake_message(reference=SimpleNamespace(message_id=5, resolved=None))
    message.channel.fetch_message.side_effect = RuntimeError("network down")
    await client._process(message)
    handler.handle.assert_not_awaited()
    assert message.reply.await_args.args[0].startswith("⚠️")


class FakeChannel:
    def __init__(self, messages):
        self._messages = messages

    def history(self, limit=100):
        async def gen():
            for message in self._messages[:limit]:
                yield message

        return gen()


@pytest.mark.asyncio
async def test_first_start_initialises_last_msg_id_without_replaying(handler):
    client = FeedbackClient(handler, 10)
    client.get_channel = lambda _id: FakeChannel([fake_message(id=300), fake_message(id=200)])
    client._process = AsyncMock()
    await client._catch_up()
    client._process.assert_not_awaited()
    assert handler.last_msg_id() == 300


@pytest.mark.asyncio
async def test_catch_up_processes_only_recent_unseen_messages_in_order(handler):
    handler.init_last_msg_id("200")
    now = datetime.now(timezone.utc)
    messages = [
        fake_message(id=301, created_at=now - timedelta(hours=1)),
        fake_message(id=250, created_at=now - timedelta(hours=2)),
        fake_message(id=260, created_at=now - timedelta(hours=30)),
        fake_message(id=150, created_at=now - timedelta(hours=1)),
    ]
    client = FeedbackClient(handler, 10)
    client.get_channel = lambda _id: FakeChannel(messages)
    client._process = AsyncMock()
    await client._catch_up()
    processed = [call.args[0].id for call in client._process.await_args_list]
    assert processed == [250, 301]


def test_parse_args_accepts_feedback_command(monkeypatch):
    from src.main import _parse_args

    monkeypatch.setattr(sys, "argv", ["daily-news", "feedback"])
    assert _parse_args().command == "feedback"


@pytest.mark.asyncio
async def test_cmd_feedback_returns_nonzero_when_service_fails():
    from src.main import cmd_feedback

    with patch("src.feedback.bot.run_feedback", new=AsyncMock(side_effect=ValueError("bad config"))):
        assert await cmd_feedback({}) == 1
    with patch("src.feedback.bot.run_feedback", new=AsyncMock(return_value=None)):
        assert await cmd_feedback({}) == 0
