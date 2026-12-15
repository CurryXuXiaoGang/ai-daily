"""一手来源白名单：名单文件本身、加载、给条目打标，以及 RSS 板块的接线"""

import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.first_party import (
    DEFAULT_FIRST_PARTY_FILE,
    load_first_party_sources,
    mark_first_party,
)
from src.sections.rss.section import run_rss_section

ROOT = Path(__file__).parent.parent.parent


def known_source_titles() -> set:
    opml = ET.parse(ROOT / "resources/rss.opml").getroot()
    titles = {o.get("title", "").strip() for o in opml.findall(".//outline[@type='rss']")}
    example = json.loads((ROOT / "config.json.example").read_text(encoding="utf-8"))
    titles |= {s["title"].strip() for s in example["sources"].get("add", [])}
    return titles


class TestShippedWhitelist:
    def test_every_name_is_a_known_source(self):
        names = load_first_party_sources(str(ROOT / DEFAULT_FIRST_PARTY_FILE))
        assert names, "白名单不应为空"
        unknown = sorted(names - known_source_titles())
        assert unknown == []

    def test_no_name_listed_twice(self):
        lines = [
            line.strip()
            for line in (ROOT / DEFAULT_FIRST_PARTY_FILE).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        assert len(lines) == len(set(lines))


class TestLoadFirstPartySources:
    def test_skips_comments_and_blank_lines_and_strips(self, tmp_path):
        f = tmp_path / "list.txt"
        f.write_text(
            "# 注释\n\nOpenAI(@OpenAI)  \n  Anthropic News\n# Gary Marcus(@GaryMarcus)\n",
            encoding="utf-8",
        )
        assert load_first_party_sources(str(f)) == {"OpenAI(@OpenAI)", "Anthropic News"}

    def test_missing_file_gives_empty_set_and_warns(self, tmp_path, capsys):
        assert load_first_party_sources(str(tmp_path / "nope.txt")) == set()
        assert "⚠️" in capsys.readouterr().out


class TestMarkFirstParty:
    def test_marks_listed_sources_only(self):
        entries = [
            {"source": "OpenAI(@OpenAI)", "link": "a"},
            {"source": "宝玉(@dotey)", "link": "b"},
            {"source": None, "link": "c"},
            {"link": "d"},
        ]
        marked = mark_first_party(entries, {"OpenAI(@OpenAI)"})
        assert [e["first_party"] for e in marked] == [True, False, False, False]

    def test_source_with_stray_whitespace_still_matches(self):
        (e,) = mark_first_party(
            [{"source": "The Keyword (blog.google) "}], {"The Keyword (blog.google)"}
        )
        assert e["first_party"] is True

    def test_does_not_mutate_input(self):
        entries = [{"source": "a"}]
        mark_first_party(entries, {"a"})
        assert "first_party" not in entries[0]


DIGEST_RAW = '---\ntitle: "t"\nlead: ""\nhighlights: []\n---\n\n### 1. x'


@pytest.mark.asyncio
async def test_run_rss_section_sends_marked_entries_to_compose_digest(
    sample_config, tmp_path
):
    whitelist = tmp_path / "wl.txt"
    whitelist.write_text("OpenAI(@OpenAI)\n", encoding="utf-8")
    sample_config.setdefault("sources", {})["first_party_file"] = str(whitelist)
    to_push = [
        {"link": "a", "title": "t", "score": 80, "source": "OpenAI(@OpenAI)"},
        {"link": "b", "title": "t", "score": 80, "source": "宝玉(@dotey)"},
    ]

    with patch(
        "src.sections.rss.section.collect_entries_for_push",
        return_value=(to_push, []),
    ), patch(
        "src.sections.rss.section.compose_digest",
        new=AsyncMock(return_value=DIGEST_RAW),
    ) as compose, patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch("src.sections.rss.section.get_last_push_file", return_value=None):
        await run_rss_section(sample_config, now=None)

    sent = compose.call_args.args[0]
    assert [e["first_party"] for e in sent] == [True, False]


@pytest.mark.asyncio
async def test_run_rss_section_without_whitelist_file_still_composes(
    sample_config, tmp_path
):
    sample_config.setdefault("sources", {})["first_party_file"] = str(tmp_path / "nope.txt")
    to_push = [{"link": "a", "title": "t", "score": 80, "source": "OpenAI(@OpenAI)"}]

    with patch(
        "src.sections.rss.section.collect_entries_for_push",
        return_value=(to_push, []),
    ), patch(
        "src.sections.rss.section.compose_digest",
        new=AsyncMock(return_value=DIGEST_RAW),
    ) as compose, patch(
        "src.sections.rss.section.load_recent_push_content", return_value=""
    ), patch("src.sections.rss.section.get_last_push_file", return_value=None):
        md, _meta, err = await run_rss_section(sample_config, now=None)

    assert err is None
    assert md == "### 1. x"
    assert compose.call_args.args[0][0]["first_party"] is False
