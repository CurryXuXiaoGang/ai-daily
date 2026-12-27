"""公开版处理（docs/specs/005-public-morning-report.md）。夹具里的项目名和标题全是编的。"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.public_report import build_public_sections


def story(n="1", title="Alpha ships", url="https://alpha.example/post",
          comments=True, content="Alpha body text"):
    return {
        "id": n,
        "title": title,
        "url": url,
        "points": 100,
        "comments": 20,
        "comments_url": f"https://news.ycombinator.com/item?id={n}",
        "link_content": content,
        "top_comments": [{"l1": "c", "replies": []}] if comments else [],
    }


def block(n="1", title="Alpha ships", url="https://alpha.example/post", link_line=True):
    text = f"""### {title}

100 pts · 20 comments · [alpha.example]({url})

**📌 内容总结**

- 要点甲
- HN 关注点：
  - 关注甲
- 要点乙

**💬 讨论总结**

- 讨论甲

**🔍 额外小节**

- 额外甲
"""
    if link_line:
        text += (
            f"\n🔗 [原文]({url}) · "
            f"[HN 讨论页](https://news.ycombinator.com/item?id={n})\n"
        )
    return text


def hn(*blocks, preamble=""):
    return preamble + "## 🟧 Hacker News 热议\n\n" + "\n".join(blocks)


def build(hackernews="", stories=(), preferences=(), **sections):
    public, _ = build_public_sections(
        {"hackernews": hackernews, **sections}, list(stories), list(preferences)
    )
    return public


def build_hn(md, stories):
    return build(md, stories).get("hackernews", "")


# ---- 四种情况 ----


def test_no_comments_and_no_content_is_rewritten_from_data():
    out = build_hn(hn(block()), [story(comments=False, content="")])
    assert out == (
        "### Alpha ships\n\n"
        "100 pts · 20 comments\n\n"
        "🔗 [原文](https://alpha.example/post) · "
        "[HN 讨论页](https://news.ycombinator.com/item?id=1)"
    )


def test_comments_without_content_keeps_discussion_only():
    out = build_hn(hn(block()), [story(content="")])
    assert "讨论甲" in out
    assert "100 pts" in out and "🔗 [原文]" in out
    for gone in ("要点甲", "内容总结", "关注甲", "额外"):
        assert gone not in out


def test_content_without_comments_drops_discussion_and_hn_focus():
    out = build_hn(hn(block()), [story(comments=False)])
    assert "要点甲" in out and "要点乙" in out
    assert "100 pts" in out and "🔗 [原文]" in out
    for gone in ("讨论总结", "讨论甲", "HN 关注点", "关注甲", "额外"):
        assert gone not in out


def test_comments_and_content_keeps_whole_entry():
    out = build_hn(hn(block()), [story()])
    for kept in ("要点甲", "关注甲", "讨论甲", "额外甲", "🔗 [原文]"):
        assert kept in out


def test_each_entry_is_judged_on_its_own_comments():
    md = hn(block(), block("2", "Beta lands", "https://beta.example/x"))
    out = build_hn(md, [
        story(),
        story("2", "Beta lands", "https://beta.example/x", comments=False),
    ])
    first, second = out.split("### Beta lands")
    assert "讨论甲" in first
    assert "讨论甲" not in second and "要点甲" in second


def test_blocked_page_counts_as_no_content():
    page = "Title: x\n\nPlease Enable JavaScript to continue."
    out = build_hn(hn(block()), [story(comments=False, content=page)])
    assert "内容总结" not in out and out.startswith("### Alpha ships")
    assert len(out.split("\n\n")) == 3


def test_long_article_about_captcha_is_real_content():
    out = build_hn(hn(block()), [story(comments=False, content="captcha " * 500)])
    assert "要点甲" in out


# ---- 对号 ----


def judged_empty(out):
    """对上了一条「没评论、没正文」的数据：整条被重写。"""
    return "内容总结" not in out


def test_matches_by_item_id_even_when_title_and_url_differ():
    md = hn(block("7", "改写过的标题", "https://other.example"))
    out = build_hn(md, [story("7", comments=False, content="")])
    assert judged_empty(out) and "### Alpha ships" in out


def test_matches_by_original_link_from_score_line_when_no_link_line():
    md = hn(block(title="改写过的标题", link_line=False))
    out = build_hn(md, [story(comments=False, content="")])
    assert judged_empty(out)


def test_matches_by_title():
    md = hn(block(url="https://alpha.example", link_line=False))
    out = build_hn(md, [story(comments=False, content="")])
    assert judged_empty(out)


def test_ambiguous_match_is_treated_as_content_without_comments():
    md = hn(block(url="https://alpha.example", link_line=False))
    stories = [
        story("1", comments=False, content=""),
        story("2", comments=False, content=""),
    ]
    out = build_hn(md, stories)
    assert "要点甲" in out and "讨论甲" not in out


def test_one_result_never_matches_two_entries():
    md = hn(block(link_line=False), block(link_line=False))
    out = build_hn(md, [story(comments=False, content="")])
    assert out.count("要点甲") == 2


# ---- 段首与段尾 ----


def test_hn_text_before_first_entry_is_dropped():
    md = hn(block(), preamble="> 今天的数据不全。\n> 第二行\n\n").replace(
        "热议\n\n", "热议\n\n编者按一句\n\n"
    )
    out = build_hn(md, [story()])
    assert out.startswith("### Alpha ships")


def test_hn_without_entries_is_omitted():
    assert "hackernews" not in build("## 🟧 Hacker News 热议\n\n今天没有。")


PROJECT = """## ⭐ GitHub 趋势

### 1. acme/widget ⭐ 今日 +10

**语言/许可：** Python / MIT
**总 Stars：** 1k

**项目定位：**

做小部件。

**核心功能：**
- 功能甲

**技术亮点：**
亮点甲。
"""


def test_github_notes_after_separator_are_dropped():
    md = PROJECT + "\n---\n\n另有两个仓库没选：acme/foo、acme/bar。\n"
    out = build(github=md)["github"]
    assert out.endswith("亮点甲。")
    assert "做小部件" in out and "功能甲" in out


def test_github_notes_without_separator_are_dropped():
    md = PROJECT + "\n**今日略过：** acme/foo（不相关）。\n"
    out = build(github=md)["github"]
    assert out.endswith("亮点甲。") and "做小部件" in out


def test_github_earlier_projects_and_separators_survive():
    second = "\n---\n\n### 2. acme/gadget ⭐ 今日 +5\n\n**总 Stars：** 2k\n"
    out = build(github=PROJECT + second)["github"]
    assert "acme/widget" in out and "---" in out and out.endswith("2k")


def test_github_without_projects_is_omitted():
    assert "github" not in build(github="## ⭐ GitHub 趋势\n\n- 今日无显著 AI 相关趋势")


# ---- 词表 ----


def test_word_hit_removes_whole_block_and_empty_label():
    md = (
        "### 1.事件\n\n* 保留项\n* 这里提到 TOP_COMMENTS 为空\n  * 子项\n\n"
        "> 引用里的跳过说明\n> 第二行\n\n"
        "**其他值得看**\n\n- 因为我偏好少看融资新闻，所以略过\n\n### 2.另一件\n\n结尾段落。"
    )
    out = build(rss=md, preferences=["少看融资新闻"])["rss"]
    assert out == "### 1.事件\n\n* 保留项\n\n### 2.另一件\n\n结尾段落。"


def test_hn_only_words_are_kept_in_other_sections():
    text = "- 本批芯片已出货"
    assert build(rss=text)["rss"] == text
    md = hn(block().replace("要点甲", "本批数据缺正文"))
    out = build_hn(md, [story()])
    assert "本批" not in out and "要点乙" in out


LINK_LINE = (
    "🔗 [原文](https://alpha.example/post) · "
    "[HN 讨论页](https://news.ycombinator.com/item?id=1)"
)


@pytest.mark.parametrize("gap", ["\n\n", "\n"])
def test_emptied_discussion_label_is_dropped_and_link_line_stays(gap):
    md = hn(
        "### Alpha ships\n\n100 pts · 20 comments\n\n"
        "**📌 内容总结**\n\n- 正文说了一件事。\n\n"
        "**💬 讨论总结**\n\n- 本次输入没有评论。" + gap + LINK_LINE
    )
    out = build_hn(md, [story()])
    assert "讨论总结" not in out
    assert "正文说了一件事" in out and out.endswith(LINK_LINE)


def test_emptied_content_label_is_dropped_when_there_are_no_comments():
    md = hn(block().replace("要点甲", "本批甲").replace("要点乙", "本批乙")
            .replace("关注甲", "本批丙"))
    out = build_hn(md, [story(comments=False)])
    assert "内容总结" not in out
    assert out.startswith("### Alpha ships") and out.endswith(LINK_LINE)


def test_rewritten_entry_also_goes_through_word_list():
    out = build(hn(block()), [story(comments=False, content="")], ["alpha.example"])
    assert "🔗" not in out["hackernews"]


# ---- 收尾 ----


def test_comments_first_heading_and_yaml_header_are_removed():
    md = '---\ntitle: "x"\n---\n\n<!-- 备注\n两行 -->\n## 今日洞察\n\n正文。\n'
    assert build(insights=md) == {"insights": "正文。"}


def test_empty_sections_are_omitted():
    assert build(rss="", insights="## 今日洞察\n") == {}


def test_counts_record_each_rule_without_content():
    md = hn(block(), preamble="> 缺数据\n\n")
    _, counts = build_public_sections(
        {"hackernews": md, "github": PROJECT + "\n---\n\n尾注\n", "rss": "- 跳过说明"},
        [story(comments=False, content="")],
        [],
    )
    assert counts == {
        "hn_preamble": 1,
        "hn_rewritten": 1,
        "github_tail": 1,
        "word_list": 1,
    }
