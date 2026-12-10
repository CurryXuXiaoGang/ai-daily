"""反馈状态文件存储测试"""

from datetime import datetime, timezone

import pytest

from src.feedback.state import (
    DEFAULT_STATE_FILE,
    MAX_HISTORY,
    MAX_RULES,
    State,
    StateCorruptError,
    StateLimitError,
    format_delta,
    load_state,
    load_state_safe,
    save_state,
    state_path,
)

NOW = datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc)


def _rule(**kw):
    base = {"keywords": ["具身智能"], "delta": 10, "source": None, "note": "n"}
    base.update(kw)
    return base


def test_missing_file_gives_empty_state(tmp_path):
    state = load_state(str(tmp_path / "nope.json"))
    assert state.score_rules == []
    assert state.last_msg_id is None


def test_save_and_load_roundtrip_leaves_no_temp_files(tmp_path):
    path = str(tmp_path / "sub" / "state.json")
    state = State()
    state.insert("preferences", {"text": "不关注融资"})
    save_state(state, path)
    loaded = load_state(path)
    assert loaded.preferences[0]["text"] == "不关注融资"
    assert [p.name for p in (tmp_path / "sub").iterdir()] == ["state.json"]


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"version": 99}', '{"version": 1, "score_rules": {}}'],
)
def test_corrupt_file_raises(tmp_path, content):
    path = tmp_path / "state.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(StateCorruptError):
        load_state(str(path))


def test_load_state_safe_returns_empty_on_corrupt(tmp_path, capsys):
    path = tmp_path / "state.json"
    path.write_text("garbage", encoding="utf-8")
    state = load_state_safe(str(path))
    assert state.score_rules == []
    assert "按无反馈处理" in capsys.readouterr().out
    assert path.read_text(encoding="utf-8") == "garbage"


def test_ids_use_prefix_and_are_never_reused():
    state = State()
    first = state.insert("score_rules", _rule())
    assert first["id"] == "r1"
    state.remove("score_rules", "r1")
    second = state.insert("score_rules", _rule())
    assert second["id"] == "r2"
    assert state.insert("preferences", {"text": "x"})["id"] == "p3"
    assert state.insert("sources_add", {"title": "t", "xmlUrl": "u"})["id"] == "s4"
    assert state.insert("sources_block", {"title": "t", "xmlUrl": "u"})["id"] == "b5"


def test_rule_limit_enforced():
    state = State()
    for _ in range(MAX_RULES):
        state.insert("score_rules", _rule())
    with pytest.raises(StateLimitError):
        state.insert("score_rules", _rule())


def test_undo_reverts_add():
    state = State()
    item = state.insert("score_rules", _rule())
    inverse = [{"action": "remove", "list": "score_rules", "id": item["id"]}]
    state.record("add_rule", item["id"], inverse, "m1", NOW)
    entry = state.undo_last()
    assert entry["target"] == item["id"]
    assert state.score_rules == []
    assert state.undo_last() is None


def test_undo_reverts_remove_by_reinserting():
    state = State()
    item = state.insert("score_rules", _rule())
    removed = state.remove("score_rules", item["id"])
    inverse = [{"action": "insert", "list": "score_rules", "item": removed}]
    state.record("remove", item["id"], inverse, "m2", NOW)
    state.undo_last()
    assert state.score_rules == [removed]


def test_undo_walks_back_past_reverted_entries():
    state = State()
    a = state.insert("preferences", {"text": "a"})
    state.record("add_preference", a["id"], [{"action": "remove", "list": "preferences", "id": a["id"]}], "m1", NOW)
    b = state.insert("preferences", {"text": "b"})
    state.record("add_preference", b["id"], [{"action": "remove", "list": "preferences", "id": b["id"]}], "m2", NOW)
    assert state.undo_last()["target"] == b["id"]
    assert state.undo_last()["target"] == a["id"]
    assert state.preferences == []


def test_history_is_capped():
    state = State()
    for i in range(MAX_HISTORY + 5):
        state.record("add_rule", f"r{i}", [], str(i), NOW)
    assert len(state.data["history"]) == MAX_HISTORY
    assert state.data["history"][0]["target"] == "r5"


def test_find_locates_item_across_lists():
    state = State()
    item = state.insert("preferences", {"text": "x"})
    assert state.find(item["id"]) == ("preferences", item)
    assert state.find("zzz") is None


def test_last_msg_id_only_moves_forward():
    state = State()
    state.set_last_msg_id("100")
    state.set_last_msg_id("50")
    assert state.last_msg_id == 100
    state.set_last_msg_id("200")
    assert state.last_msg_id == 200


def test_summarize_lists_everything_with_ids():
    state = State()
    state.insert("score_rules", _rule(keywords=["a", "b"], delta=-10, source="InfoQ"))
    state.insert("preferences", {"text": "偏工程落地"})
    state.insert("sources_add", {"title": "Blog", "xmlUrl": "http://b/rss"})
    state.insert("sources_block", {"title": "Bad", "xmlUrl": "http://bad/rss"})
    text = state.summarize()
    for needle in ("r1", "a, b", "-10", "InfoQ", "p2", "偏工程落地", "s3", "http://b/rss", "b4", "http://bad/rss"):
        assert needle in text
    assert State().summarize() == ""


def test_state_path_default_and_custom():
    assert state_path({}) == DEFAULT_STATE_FILE
    assert state_path({"feedback": {"state_file": "x/y.json"}}) == "x/y.json"


def test_format_delta():
    assert format_delta(10) == "+10"
    assert format_delta(-5) == "-5"
    assert "屏蔽" in format_delta("block")
