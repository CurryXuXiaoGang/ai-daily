"""消息处理核心测试（不依赖 discord.py）"""

from datetime import datetime, timedelta, timezone

import pytest

from src.feedback.handler import FeedbackHandler, IncomingMessage, _clip
from src.feedback.parser import ParseError, ParseResult
from src.feedback.state import State, load_state, save_state


class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


class FakeParser:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    async def __call__(self, user_message, quoted_text, state_summary, pending, llm_config):
        self.calls.append(
            {"user_message": user_message, "quoted_text": quoted_text, "pending": pending}
        )
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


@pytest.fixture
def config(sample_config, sample_opml, tmp_path):
    return {
        **sample_config,
        "sources": {"base_opml": sample_opml, "add": [], "block": [], "block_domains": []},
        "feedback": {
            "enabled": True,
            "channel_id": "10",
            "allowed_user_id": "20",
            "state_file": str(tmp_path / "state.json"),
            "confirm_ttl_seconds": 600,
        },
    }


def msg(content="hi", id="1000", author="20", bot=False, channel="10", quoted=None):
    return IncomingMessage(
        id=id, author_id=author, author_is_bot=bot, channel_id=channel, content=content, quoted_text=quoted
    )


def make(config, tmp_path, *results):
    parser = FakeParser(*results)
    clock = Clock()
    handler = FeedbackHandler(config, parse_fn=parser, now_fn=clock, data_dir=str(tmp_path))
    return handler, parser, clock


PREF_OP = ParseResult("feedback", [{"type": "add_preference", "text": "偏工程落地"}], None)
CHAT = ParseResult("chat", [], None)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [{"author": "99"}, {"bot": True}, {"channel": "11"}, {"content": "   "}],
)
async def test_ignores_unwanted_messages(config, tmp_path, kwargs):
    handler, parser, _ = make(config, tmp_path)
    assert await handler.handle(msg(**kwargs)) is None
    assert parser.calls == []
    assert not (tmp_path / "state.json").exists()


@pytest.mark.asyncio
async def test_chat_is_silent_but_advances_last_msg_id(config, tmp_path):
    handler, _, _ = make(config, tmp_path, CHAT)
    assert await handler.handle(msg(id="1234")) is None
    assert load_state(config["feedback"]["state_file"]).last_msg_id == 1234


@pytest.mark.asyncio
async def test_feedback_is_executed_saved_and_acknowledged(config, tmp_path):
    handler, parser, _ = make(config, tmp_path, PREF_OP)
    reply = await handler.handle(msg("我偏好工程落地", id="2000", quoted="被引用内容"))
    assert "✅ 已添加偏好 p1" in reply
    assert "回复「撤销」可回退" in reply
    state = load_state(config["feedback"]["state_file"])
    assert state.preferences[0]["text"] == "偏工程落地"
    assert state.last_msg_id == 2000
    assert parser.calls[0]["quoted_text"] == "被引用内容"


@pytest.mark.asyncio
async def test_list_op_gets_no_undo_hint(config, tmp_path):
    handler, _, _ = make(config, tmp_path, ParseResult("feedback", [{"type": "list"}], None))
    reply = await handler.handle(msg())
    assert "撤销" not in reply


@pytest.mark.asyncio
async def test_parse_error_is_reported_and_state_untouched(config, tmp_path):
    handler, _, _ = make(config, tmp_path, ParseError("delta 不合法"))
    reply = await handler.handle(msg(id="3000"))
    assert reply.startswith("⚠️") and "delta 不合法" in reply
    state = load_state(config["feedback"]["state_file"])
    assert state.preferences == [] and state.last_msg_id == 3000


@pytest.mark.asyncio
async def test_unexpected_parser_failure_gives_generic_reply(config, tmp_path):
    handler, _, _ = make(config, tmp_path, RuntimeError("boom"))
    reply = await handler.handle(msg())
    assert reply.startswith("⚠️") and "boom" not in reply


@pytest.mark.asyncio
async def test_clarify_then_answer_then_pending_cleared(config, tmp_path):
    handler, parser, _ = make(
        config, tmp_path, ParseResult("feedback", [], "你指哪个源？"), PREF_OP, CHAT
    )
    first = await handler.handle(msg("删掉那个源", id="1"))
    assert first == "❓ 你指哪个源？"
    await handler.handle(msg("Feed1", id="2"))
    assert "机器人的提问：你指哪个源？" in parser.calls[1]["pending"]
    assert "用户原话：删掉那个源" in parser.calls[1]["pending"]
    await handler.handle(msg("thanks", id="3"))
    assert parser.calls[2]["pending"] is None


@pytest.mark.asyncio
async def test_pending_expires_after_ttl(config, tmp_path):
    handler, parser, clock = make(
        config, tmp_path, ParseResult("feedback", [], "你指哪个源？"), CHAT
    )
    await handler.handle(msg(id="1"))
    clock.now += timedelta(seconds=601)
    await handler.handle(msg(id="2"))
    assert parser.calls[1]["pending"] is None


@pytest.mark.asyncio
async def test_ambiguous_block_becomes_pending_with_candidates(config, tmp_path):
    block = ParseResult("feedback", [{"type": "block_source", "target": {"name": "feed"}}], None)
    handler, parser, _ = make(config, tmp_path, block, CHAT)
    reply = await handler.handle(msg("屏蔽 feed", id="1"))
    assert reply.startswith("❓") and "1. Feed1" in reply
    await handler.handle(msg("1", id="2"))
    assert "http://feed1.com/rss" in parser.calls[1]["pending"]


@pytest.mark.asyncio
async def test_corrupt_state_is_not_overwritten(config, tmp_path):
    path = tmp_path / "state.json"
    path.write_text("garbage", encoding="utf-8")
    handler, parser, _ = make(config, tmp_path)
    reply = await handler.handle(msg())
    assert "损坏" in reply
    assert path.read_text(encoding="utf-8") == "garbage"
    assert parser.calls == []


def test_last_msg_id_helpers(config, tmp_path):
    handler, _, _ = make(config, tmp_path)
    assert handler.last_msg_id() is None
    handler.init_last_msg_id("500")
    assert handler.last_msg_id() == 500
    handler.init_last_msg_id("100")
    assert handler.last_msg_id() == 500


def test_last_msg_id_helpers_survive_corrupt_state(config, tmp_path):
    (tmp_path / "state.json").write_text("garbage", encoding="utf-8")
    handler, _, _ = make(config, tmp_path)
    assert handler.last_msg_id() is None
    handler.init_last_msg_id("500")
    assert (tmp_path / "state.json").read_text(encoding="utf-8") == "garbage"


def test_clip_limits_reply_length():
    assert _clip("a" * 10) == "a" * 10
    clipped = _clip("a" * 3000)
    assert len(clipped) <= 1900 and clipped.endswith("...")
