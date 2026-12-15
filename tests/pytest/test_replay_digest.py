"""早报回放脚本：链接出处检查、固定输入的拷贝，以及回放依赖的 now / data_dir 参数"""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.sections.rss.section import (
    collect_entries_for_push,
    run_rss_section,
    split_digest_events,
)
from src.storage import load_recent_push_content
from tests.replay_digest import (
    check_insights,
    check_layout,
    check_link_policy,
    check_link_provenance,
    extract_links,
    format_insights_report,
    format_layout_report,
    format_link_report,
    find_unjudged_links,
    insight_paragraphs,
    format_policy_report,
    pick_morning_push,
    split_events,
    stage_replay_inputs,
)

TZ = timezone(timedelta(hours=8))


@pytest.fixture(autouse=True)
def fixed_timezone(monkeypatch):
    monkeypatch.setattr("src.storage.get_timezone", lambda config=None: TZ)
    monkeypatch.setattr("src.sections.rss.section.get_timezone", lambda config=None: TZ)


def write_fetch(directory: Path, day: str, entries: list) -> None:
    (directory / f"fetch-{day}.json").write_text(
        json.dumps({"meta": {"date": day}, "entries": entries}), encoding="utf-8"
    )


class TestExtractLinks:
    def test_markdown_and_bare_links_in_order_without_duplicates(self):
        md = (
            "🔗 [官方博客](https://a.com/post) | [论文](https://arxiv.org/abs/1)\n"
            "see https://b.com/x, and again [博客](https://a.com/post)"
        )
        assert extract_links(md) == [
            "https://a.com/post",
            "https://arxiv.org/abs/1",
            "https://b.com/x",
        ]

    def test_no_links(self):
        assert extract_links("### 1. 没有链接") == []


class TestCheckLinkProvenance:
    ENTRIES = [
        {
            "source": "OpenAI",
            "link": "https://openai.com/blog/x",
            "title": "t",
            "content": "正文里提到 https://github.com/org/repo 这个仓库",
        },
        {
            "source": "InfoQ",
            "link": "https://www.infoq.com/news/a/?utm_source=rss&utm_medium=feed",
            "title": "t2",
            "content": "",
        },
    ]

    def test_link_in_entry_link(self):
        (r,) = check_link_provenance("[x](https://openai.com/blog/x)", self.ENTRIES)
        assert r["found_in"] == "link"
        assert r["source"] == "OpenAI"

    def test_link_in_entry_content(self):
        (r,) = check_link_provenance("[x](https://github.com/org/repo)", self.ENTRIES)
        assert r["found_in"] == "content"
        assert r["source"] == "OpenAI"

    def test_link_nowhere(self):
        (r,) = check_link_provenance("[x](https://made-up.com/p)", self.ENTRIES)
        assert r["found_in"] is None
        assert r["source"] is None

    def test_utm_params_and_trailing_slash_are_ignored(self):
        (r,) = check_link_provenance("[x](https://www.infoq.com/news/a)", self.ENTRIES)
        assert r["found_in"] == "link"

    def test_other_query_params_must_match(self):
        entries = [{"link": "https://news.ycombinator.com/item?id=1", "content": ""}]
        (same,) = check_link_provenance("https://news.ycombinator.com/item?id=1", entries)
        (other,) = check_link_provenance("https://news.ycombinator.com/item?id=2", entries)
        assert same["found_in"] == "link"
        assert other["found_in"] is None

    def test_report_lists_only_links_without_provenance(self):
        results = check_link_provenance(
            "[a](https://openai.com/blog/x) [b](https://made-up.com/p)", self.ENTRIES
        )
        report = format_link_report("新生成", results)
        assert "共 2 个链接" in report
        assert "无出处 1" in report
        assert "https://made-up.com/p" in report
        assert "https://openai.com/blog/x" not in report


class TestCheckLinkPolicy:
    ENTRIES = [
        {"source": "OpenAI(@OpenAI)", "link": "https://x.com/OpenAI/status/1"},
        {"source": "OpenAI Blog", "link": "https://openai.com/blog/x"},
        {"source": "爱范儿", "link": "https://www.ifanr.com/1"},
        {"source": "宝玉(@dotey)", "link": "https://x.com/dotey/status/2"},
        {"source": "宝玉(@dotey)", "link": "https://x.com/dotey/status/3"},
    ]
    FIRST_PARTY = {"OpenAI(@OpenAI)", "OpenAI Blog"}

    def check(self, md):
        return check_link_policy(md, self.ENTRIES, self.FIRST_PARTY)

    def test_split_events_by_heading(self):
        md = "### 1. A\n🔗 [x](https://a.com)\n\n### 2. B\n* 要点\n"
        assert [t for t, _ in split_events(md)] == ["1. A", "2. B"]

    def test_first_party_links_within_limit_pass(self):
        md = "### 1. A\n🔗 [博客](https://openai.com/blog/x) | [推文](https://x.com/OpenAI/status/1)\n"
        assert self.check(md) == []

    def test_more_than_two_links(self):
        md = (
            "### 1. A\n🔗 [a](https://openai.com/blog/x) | [b](https://x.com/OpenAI/status/1)"
            " | [c](https://github.com/org/repo)\n"
        )
        (v,) = self.check(md)
        assert "3 条链接" in v

    def test_secondary_link_next_to_first_party_is_rejected(self):
        md = "### 1. A\n🔗 [博客](https://openai.com/blog/x) | [解读](https://x.com/dotey/status/2)\n"
        (v,) = self.check(md)
        assert "已有一手来源" in v

    def test_media_report_alone_with_label_passes(self):
        md = "### 1. A\n🔗 [媒体报道](https://www.ifanr.com/1)\n"
        assert self.check(md) == []

    def test_secondary_alone_without_label_is_rejected(self):
        md = "### 1. A\n🔗 [爱范儿报道](https://www.ifanr.com/1)\n"
        (v,) = self.check(md)
        assert "媒体报道" in v

    def test_two_secondary_links_are_rejected_even_with_label(self):
        md = "### 1. A\n🔗 [媒体报道](https://www.ifanr.com/1) | [媒体报道](https://x.com/dotey/status/3)\n"
        (v,) = self.check(md)
        assert "只能放 1 条" in v

    def test_hacker_news_discussion_counts_as_secondary(self):
        md = "### 1. A\n🔗 [博客](https://openai.com/blog/x) | [HN 讨论](https://news.ycombinator.com/item?id=1)\n"
        (v,) = self.check(md)
        assert "已有一手来源" in v

    def test_link_only_found_in_content_is_not_judged(self):
        md = "### 1. A\n🔗 [权重](https://huggingface.co/org/model)\n"
        assert self.check(md) == []

    def test_report_text(self):
        assert "全部符合" in format_policy_report("新生成", [])
        report = format_policy_report("新生成", ["「A」有 3 条链接"])
        assert "1 处违反" in report and "「A」" in report

    def test_unjudged_links_are_those_only_found_in_content(self):
        entries = self.ENTRIES + [
            {
                "source": "宝玉(@dotey)",
                "link": "https://x.com/dotey/status/9",
                "content": "转述 https://www.wsj.com/tech/story 的内容",
            }
        ]
        md = (
            "### 1. A\n🔗 [博客](https://openai.com/blog/x) | [WSJ 报道](https://www.wsj.com/tech/story)\n"
            "### 2. B\n🔗 [HN](https://news.ycombinator.com/item?id=1) | [编造](https://made-up.com/p)\n"
        )
        assert find_unjudged_links(md, entries) == [
            ("1. A", "https://www.wsj.com/tech/story", ["宝玉(@dotey)"]),
            ("2. B", "https://made-up.com/p", []),
        ]

    def test_report_lists_unjudged_links(self):
        report = format_policy_report("新生成", [], [("1. A", "https://w.com/s", ["宝玉(@dotey)"])])
        assert "需人工看一眼" in report and "https://w.com/s" in report and "宝玉(@dotey)" in report


def layout(md):
    return check_layout(*split_digest_events(md))


def _detailed(n, bullets=3, link="[a](https://a.com)"):
    body = "\n".join(f"* 要点{i}" for i in range(bullets))
    return f"### {n}. 事件{n}\n\n{body}\n🔗 {link}\n\n"


def _one_liner(n, link="[b](https://b.com)"):
    return f"- **事件{n}**：一句话。🔗 {link}\n"


class TestCheckLayout:
    def test_three_detailed_plus_one_liners_pass(self):
        md = _detailed(1) + _detailed(2) + _detailed(3) + "**其他值得看**\n\n" + _one_liner(4) + _one_liner(5)
        assert layout(md) == []
        assert "详写 3，一行 2" in format_layout_report("新生成", *split_digest_events(md), [])

    def test_fewer_than_four_events_must_all_be_detailed(self):
        assert layout(_detailed(1) + _detailed(2)) == []
        md = _detailed(1) + _detailed(2) + "**其他值得看**\n\n" + _one_liner(3)
        (v,) = layout(md)
        assert "应全部详写" in v

    def test_all_detailed_when_four_or_more_is_rejected(self):
        md = "".join(_detailed(i) for i in range(1, 6))
        (v,) = layout(md)
        assert "应有 3 个详写，实际 5 个" in v

    def test_more_than_ten_events(self):
        md = _detailed(1) + _detailed(2) + _detailed(3) + "**其他值得看**\n\n" + "".join(_one_liner(i) for i in range(4, 13))
        assert any("超过 10 个" in v for v in layout(md))

    def test_detailed_event_needs_exactly_three_bullets(self):
        md = _detailed(1, bullets=4) + _detailed(2) + _detailed(3) + "**其他值得看**\n\n" + _one_liner(4)
        (v,) = layout(md)
        assert "应有 3 个要点，实际 4 个" in v

    def test_link_line_with_bullet_marker_is_not_a_bullet(self):
        md = "### 1. A\n* a\n* b\n* c\n* 🔗 [x](https://x.com)\n"
        assert layout(md) == []

    def test_one_liner_needs_exactly_one_link(self):
        md = (
            _detailed(1) + _detailed(2) + _detailed(3) + "**其他值得看**\n\n"
            + _one_liner(4, link="[a](https://a.com) | [b](https://b.com)")
        )
        (v,) = layout(md)
        assert "只有 1 个链接，实际 2 个" in v

    def test_no_events(self):
        assert layout("没有任何事件") == ["没有识别到事件"]

    def test_policy_check_covers_one_liners(self):
        entries = [{"source": "爱范儿", "link": "https://www.ifanr.com/1"}]
        md = _detailed(1) + "**其他值得看**\n\n" + _one_liner(2, link="[爱范儿](https://www.ifanr.com/1)")
        (v,) = check_link_policy(md, entries, set())
        assert "事件2" in v


class TestCheckInsights:
    TWO = "## 今日洞察\n\n第一段，判断开头。接下来看什么。\n\n第二段，另一个判断。接下来看什么。\n"

    def test_heading_is_not_a_paragraph(self):
        assert len(insight_paragraphs(self.TWO)) == 2

    def test_two_short_paragraphs_pass(self):
        assert check_insights(self.TWO) == []

    def test_more_than_two_paragraphs(self):
        md = self.TWO + "\n第三段。\n"
        (v,) = check_insights(md)
        assert "共 3 段" in v

    def test_more_than_400_chars(self):
        md = "## 今日洞察\n\n" + "字" * 401 + "\n"
        (v,) = check_insights(md)
        assert "401 字" in v

    def test_whitespace_is_not_counted(self):
        md = "## 今日洞察\n\n" + "字 " * 400 + "\n"
        assert check_insights(md) == []

    def test_bold_label_or_list_prefix_is_rejected(self):
        problems = check_insights("## 今日洞察\n\n**成本信号**：正文\n\n- 列表项\n")
        assert len(problems) == 2

    def test_empty_body(self):
        assert check_insights("## 今日洞察\n") == ["没有识别到洞察正文"]

    def test_report_lists_numbers_repeated_from_events(self):
        insights = "## 今日洞察\n\n额度涨到 4000 万，其中 2.5 倍来自新档。\n"
        rss = "### 1. A\n* 额度 4000 万\n"
        report = format_insights_report("新生成洞察板块", insights, rss, [])
        assert "1 段" in report and "与事件段重复 1 个" in report and "4000" in report


class TestPickMorningPush:
    def test_earliest_push_of_the_day(self, tmp_path):
        for name in (
            "push-2026-12-15-17-01-24.md",
            "push-2026-12-15-08-03-09.md",
            "push-2026-12-14-08-01-54.md",
        ):
            (tmp_path / name).write_text("x", encoding="utf-8")
        assert pick_morning_push(tmp_path, "2026-12-15").name == (
            "push-2026-12-15-08-03-09.md"
        )

    def test_missing_day_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            pick_morning_push(tmp_path, "2026-12-15")


class TestStageReplayInputs:
    def test_keeps_only_what_existed_at_push_time(self, tmp_path):
        replay = tmp_path / "replay"
        staging = tmp_path / "staging"
        replay.mkdir()
        (replay / "push-2026-12-14-17-01-06.md").write_text("earlier", encoding="utf-8")
        (replay / "push-2026-12-15-08-03-09.md").write_text("target", encoding="utf-8")
        (replay / "push-2026-12-15-17-01-24.md").write_text("later", encoding="utf-8")
        write_fetch(
            replay,
            "2026-12-14",
            [{"link": "l1", "fetched_at": "2026-12-14T23:00:00+08:00"}],
        )
        write_fetch(
            replay,
            "2026-12-15",
            [
                {"link": "l2", "fetched_at": "2026-12-15T07:59:00+08:00"},
                {"link": "l3", "fetched_at": "2026-12-15T09:30:00+08:00"},
            ],
        )
        write_fetch(
            replay,
            "2026-12-16",
            [{"link": "l4", "fetched_at": "2026-12-16T01:00:00+08:00"}],
        )

        entries = stage_replay_inputs(
            replay, replay / "push-2026-12-15-08-03-09.md", staging
        )

        assert sorted(e["link"] for e in entries) == ["l1", "l2"]
        assert sorted(p.name for p in staging.glob("push-*.md")) == [
            "push-2026-12-14-17-01-06.md"
        ]
        assert sorted(p.name for p in staging.glob("fetch-*.json")) == [
            "fetch-2026-12-14.json",
            "fetch-2026-12-15.json",
        ]
        staged = json.loads((staging / "fetch-2026-12-15.json").read_text())
        assert [e["link"] for e in staged["entries"]] == ["l2"]

    def test_unparseable_push_name_raises(self, tmp_path):
        bad = tmp_path / "push-oops.md"
        bad.write_text("x", encoding="utf-8")
        with pytest.raises(ValueError):
            stage_replay_inputs(tmp_path, bad, tmp_path / "staging")


class TestExplicitNow:
    """回放靠显式的 now / data_dir 走和线上相同的路径"""

    def test_collect_uses_given_now_for_day_files_and_cutoff(self, tmp_path):
        now = datetime(2026, 12, 15, 8, 3, tzinfo=TZ)
        write_fetch(
            tmp_path,
            "2026-12-15",
            [
                {
                    "title": "old",
                    "link": "a",
                    "score": 80,
                    "fetched_at": "2026-12-14T16:00:00+08:00",
                },
                {
                    "title": "new",
                    "link": "b",
                    "score": 80,
                    "fetched_at": "2026-12-15T07:00:00+08:00",
                },
            ],
        )
        last_push = datetime(2026, 12, 14, 17, 0, tzinfo=TZ)

        to_push, context = collect_entries_for_push(
            last_push_time=last_push,
            context_days=2,
            min_score=60,
            data_dir=str(tmp_path),
            now=now,
        )

        assert [e["title"] for e in to_push] == ["new"]
        assert [e["title"] for e in context] == ["old"]

    def test_load_recent_push_content_uses_given_now(self, tmp_path):
        (tmp_path / "push-2026-12-14-08-00-00.md").write_text(
            "<!-- SECTION:rss BEGIN -->\n昨天的事件\n<!-- SECTION:rss END -->",
            encoding="utf-8",
        )
        now = datetime(2026, 12, 15, 8, 3, tzinfo=TZ)

        assert "昨天的事件" in load_recent_push_content(
            2, data_dir=str(tmp_path), now=now
        )
        assert (
            load_recent_push_content(
                1, data_dir=str(tmp_path), now=now + timedelta(days=3)
            )
            == ""
        )

    @pytest.mark.asyncio
    async def test_run_rss_section_passes_now_and_data_dir_through(
        self, sample_config, tmp_path
    ):
        now = datetime(2026, 12, 15, 8, 3, tzinfo=TZ)
        digest_raw = '---\ntitle: "t"\nlead: ""\nhighlights: []\n---\n\n### 1. x'
        with patch(
            "src.sections.rss.section.get_last_push_file", return_value=None
        ) as last_push, patch(
            "src.sections.rss.section.collect_entries_for_push",
            return_value=([{"link": "x", "title": "t", "score": 80}], []),
        ) as collect, patch(
            "src.sections.rss.section.load_recent_push_content", return_value=""
        ) as recent, patch(
            "src.sections.rss.section.compose_digest",
            new=AsyncMock(return_value=digest_raw),
        ):
            await run_rss_section(sample_config, now=now, data_dir=str(tmp_path))

        last_push.assert_called_once_with(str(tmp_path))
        assert collect.call_args.kwargs["now"] == now
        assert collect.call_args.kwargs["data_dir"] == str(tmp_path)
        assert recent.call_args.kwargs == {"data_dir": str(tmp_path), "now": now}
