"""读时调分与偏好渲染测试"""

from unittest.mock import patch

from src.feedback.apply import (
    adjust_scores,
    load_feedback_preferences,
    render_preferences,
    select_hot_entries,
)
from src.feedback.preferences import Preferences
from tests.pytest.feedback_helpers import write_preferences


def entry(score=70, title="t", tags=None, summary="", source="Src", content=""):
    return {
        "title": title,
        "tags": tags or [],
        "summary": summary,
        "source": source,
        "content": content,
        "score": score,
        "link": f"https://x/{title}",
    }


def rule(keywords, delta, source=None):
    return {"id": "r1", "keywords": keywords, "delta": delta, "source": source, "note": ""}


def test_no_rules_returns_same_list():
    entries = [entry()]
    assert adjust_scores(entries, [], 90) is entries


def test_matches_title_tags_and_summary_but_not_content():
    rules = [rule(["具身智能"], 10)]
    hit_title = entry(title="具身智能新进展")
    hit_tag = entry(title="a", tags=["具身智能"])
    hit_summary = entry(title="b", summary="聚焦具身智能")
    miss = entry(title="c", content="正文里提到具身智能")
    out = adjust_scores([hit_title, hit_tag, hit_summary, miss], rules, 90)
    assert [e["score"] for e in out] == [80, 80, 80, 70]
    assert out[3] is miss


def test_matching_is_case_insensitive():
    out = adjust_scores([entry(title="Embodied AI robot")], [rule(["EMBODIED"], 10)], 90)
    assert out[0]["score"] == 80


def test_source_restriction():
    rules = [rule(["ai"], -10, source="infoq")]
    out = adjust_scores([entry(title="AI x", source="InfoQ 中文"), entry(title="AI y", source="Other")], rules, 90)
    assert [e["score"] for e in out] == [60, 70]


def test_boost_is_capped_below_hot_threshold():
    out = adjust_scores([entry(score=85, title="robot")], [rule(["robot"], 20)], 90)
    assert out[0]["score"] == 89
    assert out[0]["score_raw"] == 85


def test_boost_never_lowers_a_score_and_leaves_hot_entries_alone():
    hot = entry(score=95, title="robot")
    out = adjust_scores([hot], [rule(["robot"], 20)], 90)
    assert out[0] is hot and out[0]["score"] == 95


def test_penalty_applies_to_hot_entries_and_floors_at_zero():
    out = adjust_scores(
        [entry(score=90, title="robot"), entry(score=10, title="robot2")],
        [rule(["robot"], -20)],
        90,
    )
    assert [e["score"] for e in out] == [70, 0]


def test_block_wins_over_boosts():
    out = adjust_scores(
        [entry(score=80, title="robot funding")],
        [rule(["robot"], 20), rule(["funding"], "block")],
        90,
    )
    assert out[0]["score"] == 0


def test_multiple_rules_accumulate():
    rules = [rule(["robot"], 10), rule(["robot"], 10), rule(["robot"], -5)]
    out = adjust_scores([entry(score=60, title="robot")], rules, 90)
    assert out[0]["score"] == 75


def test_originals_not_mutated_and_score_raw_only_when_changed():
    original = entry(score=50, title="robot")
    unchanged = entry(score=50, title="other")
    out = adjust_scores([original, unchanged], [rule(["robot"], 10)], 90)
    assert original["score"] == 50 and "score_raw" not in original
    assert out[0]["score"] == 60 and out[0]["score_raw"] == 50
    assert "score_raw" not in out[1]


def test_select_hot_entries_respects_cap_and_penalty():
    entries = [
        entry(score=85, title="robot"),
        entry(score=95, title="funding"),
        entry(score=92, title="plain"),
    ]
    rules = [rule(["robot"], 20), rule(["funding"], -20)]
    hot = select_hot_entries(entries, rules, 90)
    assert [e["title"] for e in hot] == ["plain"]


def test_render_preferences_empty_and_filled():
    assert render_preferences(Preferences()) == ""
    prefs = Preferences(
        preferences=[{"id": "p-1", "text": "偏工程落地"}, {"id": "p-2", "text": "  "}]
    )
    text = render_preferences(prefs)
    assert text.startswith("## 用户偏好")
    assert "- 偏工程落地" in text
    assert text.count("\n- ") == 1
    assert text.endswith("\n\n")


def test_load_feedback_preferences_reads_configured_dir(tmp_path):
    pdir = write_preferences(
        tmp_path / "prefs",
        rules=[{"keywords": ["x"], "delta": 10, "source": None, "note": ""}],
    )
    loaded = load_feedback_preferences({"feedback": {"preferences_dir": pdir}})
    assert loaded.score_rules[0]["keywords"] == ["x"]


def test_load_feedback_preferences_missing_dir_is_empty(tmp_path):
    config = {"feedback": {"preferences_dir": str(tmp_path / "nope")}}
    assert load_feedback_preferences(config) == Preferences()


def test_load_feedback_preferences_unexpected_error_is_empty(capsys):
    with patch("src.feedback.apply.load_preferences", side_effect=RuntimeError("boom")):
        assert load_feedback_preferences({}) == Preferences()
    assert "按无偏好处理" in capsys.readouterr().out
