"""op 执行测试"""

from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import pytest

from src.config import merge_sources
from src.feedback.ops import ExecContext, execute_ops
from src.feedback.state import MAX_RULES, State
from src.storage import get_fetch_file, save_fetch_file

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)
RSS = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>Andrej</title>'
    "<item><title>a</title><link>http://x/1</link></item></channel></rss>"
)


@pytest.fixture
def ctx(sample_config, sample_opml, tmp_path):
    config = {
        **sample_config,
        "sources": {
            "base_opml": sample_opml,
            "add": [],
            "block": [],
            "block_domains": ["*.substack.com"],
        },
    }
    return ExecContext(config=config, quoted_text="", msg_id="100", now=NOW, data_dir=str(tmp_path))


def _urls(ctx, state):
    return {s["xmlUrl"] for s in merge_sources(ctx.config["sources"], state.data)}


async def run(state, ctx, *ops):
    return await execute_ops(state, list(ops), ctx)


@pytest.mark.asyncio
async def test_add_rule_records_state_and_mentions_cap(ctx):
    state = State()
    [out] = await run(
        state, ctx,
        {"type": "add_rule", "keywords": ["具身智能", "embodied"], "delta": 10, "source": None, "note": "对具身智能感兴趣"},
    )
    assert out.kind == "ok" and out.changed
    assert state.score_rules[0]["id"] == "r1"
    assert "r1" in out.text and "+10" in out.text and "加分封顶 89" in out.text
    assert state.data["history"][0]["op"] == "add_rule"


@pytest.mark.asyncio
async def test_add_rule_penalty_and_block_do_not_mention_cap(ctx):
    state = State()
    outs = await run(
        state, ctx,
        {"type": "add_rule", "keywords": ["a"], "delta": -10, "source": "InfoQ", "note": ""},
        {"type": "add_rule", "keywords": ["b"], "delta": "block", "source": None, "note": ""},
    )
    assert all("封顶" not in o.text for o in outs)
    assert "InfoQ" in outs[0].text and "屏蔽" in outs[1].text


@pytest.mark.asyncio
async def test_add_preference(ctx):
    state = State()
    [out] = await run(state, ctx, {"type": "add_preference", "text": "偏工程落地"})
    assert out.changed and state.preferences[0]["text"] == "偏工程落地"
    assert "p1" in out.text


@pytest.mark.asyncio
async def test_rule_limit_reports_failure_without_crashing(ctx):
    state = State()
    for _ in range(MAX_RULES):
        state.insert("score_rules", {"keywords": ["x"], "delta": 5, "source": None, "note": ""})
    [out] = await run(state, ctx, {"type": "add_rule", "keywords": ["y"], "delta": 5, "source": None, "note": ""})
    assert out.kind == "fail" and "上限" in out.text


@pytest.mark.asyncio
async def test_add_source_from_handle(ctx):
    state = State()
    with patch("src.feedback.ops.fetch_feed_text", new=AsyncMock(return_value=RSS)):
        [out] = await run(state, ctx, {"type": "add_source", "input": "@karpathy", "category": None})
    assert out.kind == "ok" and out.changed
    item = state.sources_add[0]
    assert item["xmlUrl"] == "https://xcancel.com/karpathy/rss"
    assert item["category"] == "X" and item["title"] == "Andrej"
    assert "https://xcancel.com/karpathy/rss" in _urls(ctx, state)


@pytest.mark.asyncio
async def test_add_source_handle_unavailable_changes_nothing(ctx):
    state = State()
    with patch("src.feedback.ops.fetch_feed_text", new=AsyncMock(return_value=None)):
        [out] = await run(state, ctx, {"type": "add_source", "input": "@ghost", "category": None})
    assert out.kind == "fail" and state.sources_add == []


@pytest.mark.asyncio
async def test_add_source_from_website_uses_discovery(ctx):
    state = State()
    found = ("https://blog.example.com/feed", "Blog")
    with patch("src.feedback.ops.discover_feed", new=AsyncMock(return_value=found)):
        [out] = await run(state, ctx, {"type": "add_source", "input": "https://blog.example.com", "category": None})
    assert out.kind == "ok"
    assert state.sources_add[0]["category"] == "用户添加"


@pytest.mark.asyncio
async def test_add_source_not_found_asks_for_direct_link(ctx):
    state = State()
    with patch("src.feedback.ops.discover_feed", new=AsyncMock(return_value=None)):
        [out] = await run(state, ctx, {"type": "add_source", "input": "https://nofeed.example.com", "category": None})
    assert out.kind == "fail" and "RSS 链接" in out.text


@pytest.mark.asyncio
async def test_add_source_rejects_bad_input(ctx):
    [out] = await run(State(), ctx, {"type": "add_source", "input": "karpathy", "category": None})
    assert out.kind == "fail"


@pytest.mark.asyncio
async def test_add_source_already_subscribed_is_noop(ctx):
    state = State()
    with patch("src.feedback.ops.discover_feed", new=AsyncMock(return_value=("http://feed2.com/rss", "Feed2"))):
        [out] = await run(state, ctx, {"type": "add_source", "input": "http://feed2.com/rss", "category": None})
    assert out.kind == "ok" and not out.changed
    assert state.sources_add == []


@pytest.mark.asyncio
async def test_add_source_blocked_domain_is_rolled_back(ctx):
    state = State()
    found = ("https://foo.substack.com/feed", "Foo")
    with patch("src.feedback.ops.discover_feed", new=AsyncMock(return_value=found)):
        [out] = await run(state, ctx, {"type": "add_source", "input": "https://foo.substack.com", "category": None})
    assert out.kind == "fail" and "block" in out.text
    assert state.sources_add == []


@pytest.mark.asyncio
async def test_add_source_reenables_a_blocked_source(ctx):
    state = State()
    state.insert("sources_block", {"title": "Feed1", "xmlUrl": "http://feed1.com/rss"})
    assert "http://feed1.com/rss" not in _urls(ctx, state)
    with patch("src.feedback.ops.discover_feed", new=AsyncMock(return_value=("http://feed1.com/rss", "Feed1"))):
        [out] = await run(state, ctx, {"type": "add_source", "input": "http://feed1.com/rss", "category": None})
    assert out.kind == "ok" and out.changed and "重新启用" in out.text
    assert state.sources_block == [] and state.sources_add == []
    assert "http://feed1.com/rss" in _urls(ctx, state)


@pytest.mark.asyncio
async def test_block_source_by_name_and_undo(ctx):
    state = State()
    [out] = await run(state, ctx, {"type": "block_source", "target": {"name": "Feed1"}})
    assert out.kind == "ok" and out.changed
    assert state.sources_block[0]["xmlUrl"] == "http://feed1.com/rss"
    assert "http://feed1.com/rss" not in _urls(ctx, state)
    [undo] = await run(state, ctx, {"type": "undo"})
    assert undo.kind == "ok"
    assert state.sources_block == []
    assert "http://feed1.com/rss" in _urls(ctx, state)


@pytest.mark.asyncio
async def test_block_source_ambiguous_asks_and_changes_nothing(ctx):
    state = State()
    [out] = await run(state, ctx, {"type": "block_source", "target": {"name": "feed"}})
    assert out.kind == "clarify"
    assert "1. Feed1" in out.text and "2. Feed2" in out.text
    assert "http://feed1.com/rss" in out.pending_context and "http://feed2.com/rss" in out.pending_context
    assert state.sources_block == []


@pytest.mark.asyncio
async def test_block_source_not_found(ctx):
    [out] = await run(State(), ctx, {"type": "block_source", "target": {"name": "zzz"}})
    assert out.kind == "fail"


@pytest.mark.asyncio
async def test_block_source_from_reply_uses_fetch_history(ctx):
    save_fetch_file(
        get_fetch_file(NOW.date(), ctx.data_dir),
        {},
        [{"link": "https://example.com/a", "source": "Feed2", "source_url": "http://feed2.com/rss"}],
    )
    ctx.quoted_text = "🔗 [原文](https://example.com/a)"
    state = State()
    [out] = await run(state, ctx, {"type": "block_source", "target": {"from_reply": True}})
    assert out.kind == "ok"
    assert state.sources_block[0]["xmlUrl"] == "http://feed2.com/rss"


@pytest.mark.asyncio
async def test_block_source_from_reply_with_two_sources_asks(ctx):
    save_fetch_file(
        get_fetch_file(NOW.date(), ctx.data_dir),
        {},
        [
            {"link": "https://example.com/a", "source": "Feed1", "source_url": "http://feed1.com/rss"},
            {"link": "https://example.com/b", "source": "Feed2", "source_url": "http://feed2.com/rss"},
        ],
    )
    ctx.quoted_text = "[a](https://example.com/a) [b](https://example.com/b)"
    [out] = await run(State(), ctx, {"type": "block_source", "target": {"from_reply": True}})
    assert out.kind == "clarify"


@pytest.mark.asyncio
async def test_block_source_from_reply_without_links_or_history_fails(ctx):
    ctx.quoted_text = "没有链接的文字"
    [no_links] = await run(State(), ctx, {"type": "block_source", "target": {"from_reply": True}})
    assert no_links.kind == "fail" and "链接" in no_links.text
    ctx.quoted_text = "[x](https://unknown.example.com/z)"
    [unknown] = await run(State(), ctx, {"type": "block_source", "target": {"from_reply": True}})
    assert unknown.kind == "fail" and "定位" in unknown.text


@pytest.mark.asyncio
async def test_block_source_removes_state_added_source_instead(ctx):
    state = State()
    state.insert("sources_add", {"title": "New", "xmlUrl": "http://new.com/rss", "category": "X"})
    [out] = await run(state, ctx, {"type": "block_source", "target": {"url": "http://new.com/rss"}})
    assert out.kind == "ok"
    assert state.sources_add == [] and state.sources_block == []
    await run(state, ctx, {"type": "undo"})
    assert state.sources_add[0]["xmlUrl"] == "http://new.com/rss"


@pytest.mark.asyncio
async def test_remove_and_undo_remove(ctx):
    state = State()
    state.insert("preferences", {"text": "x"})
    [out] = await run(state, ctx, {"type": "remove", "id": "p1"})
    assert out.kind == "ok" and state.preferences == []
    await run(state, ctx, {"type": "undo"})
    assert state.preferences[0]["text"] == "x"
    [missing] = await run(state, ctx, {"type": "remove", "id": "r99"})
    assert missing.kind == "fail"


@pytest.mark.asyncio
async def test_undo_with_nothing_to_undo(ctx):
    [out] = await run(State(), ctx, {"type": "undo"})
    assert out.kind == "fail"


@pytest.mark.asyncio
async def test_list_summarizes_state(ctx):
    state = State()
    [empty] = await run(state, ctx, {"type": "list"})
    assert "没有" in empty.text and not empty.changed
    state.insert("preferences", {"text": "偏工程落地"})
    [filled] = await run(state, ctx, {"type": "list"})
    assert "偏工程落地" in filled.text and not filled.changed


@pytest.mark.asyncio
async def test_one_failing_op_does_not_stop_the_others(ctx):
    state = State()
    outs = await run(
        state, ctx,
        {"type": "remove", "id": "r99"},
        {"type": "add_preference", "text": "ok"},
    )
    assert [o.kind for o in outs] == ["fail", "ok"]
    assert state.preferences[0]["text"] == "ok"
