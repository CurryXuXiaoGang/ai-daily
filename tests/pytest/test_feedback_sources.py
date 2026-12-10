"""订阅源辅助函数测试"""

from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from src.feedback.sources import (
    classify_input,
    discover_feed,
    extract_links,
    find_sources,
    lookup_sources_by_links,
    parse_feed,
    resolve_candidates,
    to_xcancel_url,
)
from src.storage import get_fetch_file, save_fetch_file

RSS = (
    '<?xml version="1.0"?><rss version="2.0"><channel><title>My Feed</title>'
    "<item><title>a</title><link>http://x/1</link></item></channel></rss>"
)
RSS_NO_TITLE = '<?xml version="1.0"?><rss version="2.0"><channel><item><title>a</title></item></channel></rss>'
HTML_WITH_LINK = (
    '<html><head><title>Blog</title>'
    '<link rel="alternate" type="application/rss+xml" href="/atom-feed.xml"></head><body></body></html>'
)
HTML_PLAIN = "<html><head><title>Blog</title></head><body>hi</body></html>"


@pytest.mark.parametrize(
    "text,expected",
    [
        ("@karpathy", ("handle", "karpathy")),
        (" @karpathy ", ("handle", "karpathy")),
        ("https://x.com/karpathy", ("handle", "karpathy")),
        ("https://twitter.com/karpathy/status/123", ("handle", "karpathy")),
        ("https://blog.example.com/", ("url", "https://blog.example.com/")),
        ("http://a.com/feed.xml", ("url", "http://a.com/feed.xml")),
    ],
)
def test_classify_input_ok(text, expected):
    assert classify_input(text) == expected


@pytest.mark.parametrize(
    "text",
    ["karpathy", "", "ftp://x.com/a", "@bad handle!", "https://x.com/i/status/1", "https://x.com/"],
)
def test_classify_input_rejects(text):
    with pytest.raises(ValueError):
        classify_input(text)


def test_to_xcancel_url():
    assert to_xcancel_url("karpathy") == "https://xcancel.com/karpathy/rss"


def test_parse_feed():
    assert parse_feed(RSS) == "My Feed"
    assert parse_feed(RSS_NO_TITLE) == ""
    assert parse_feed(HTML_PLAIN) is None
    assert parse_feed("") is None


def _fake_fetch(pages):
    return AsyncMock(side_effect=lambda url, timeout=15: pages.get(url))


@pytest.mark.asyncio
async def test_discover_direct_feed():
    with patch("src.feedback.sources.fetch_feed_text", new=_fake_fetch({"https://a.com/rss": RSS})):
        assert await discover_feed("https://a.com/rss") == ("https://a.com/rss", "My Feed")


@pytest.mark.asyncio
async def test_discover_via_alternate_link():
    pages = {"https://a.com/": HTML_WITH_LINK, "https://a.com/atom-feed.xml": RSS}
    with patch("src.feedback.sources.fetch_feed_text", new=_fake_fetch(pages)):
        assert await discover_feed("https://a.com/") == ("https://a.com/atom-feed.xml", "My Feed")


@pytest.mark.asyncio
async def test_discover_via_fallback_paths():
    pages = {"https://a.com/": HTML_PLAIN, "https://a.com/rss.xml": RSS}
    with patch("src.feedback.sources.fetch_feed_text", new=_fake_fetch(pages)):
        assert await discover_feed("https://a.com/") == ("https://a.com/rss.xml", "My Feed")


@pytest.mark.asyncio
async def test_discover_returns_none_when_nothing_found():
    with patch("src.feedback.sources.fetch_feed_text", new=_fake_fetch({"https://a.com/": HTML_PLAIN})):
        assert await discover_feed("https://a.com/") is None
    with patch("src.feedback.sources.fetch_feed_text", new=_fake_fetch({})):
        assert await discover_feed("https://a.com/") is None


def test_extract_links_from_markdown():
    text = "🔗 [InfoQ](https://www.infoq.com/news/a?x=1) | [HN](https://news.ycombinator.com/item?id=5)。结尾 https://e.com/z."
    assert extract_links(text) == [
        "https://www.infoq.com/news/a?x=1",
        "https://news.ycombinator.com/item?id=5",
        "https://e.com/z",
    ]
    assert extract_links("") == []
    assert extract_links(None) == []


def test_lookup_sources_by_links_scans_recent_days(tmp_path):
    today = date(2026, 12, 10)
    save_fetch_file(
        get_fetch_file(today, str(tmp_path)),
        {},
        [
            {"link": "https://e.com/a", "source": "Feed2", "source_url": "http://feed2.com/rss"},
            {"link": "https://e.com/b", "source": "OldFeed"},
            {"link": "https://e.com/other", "source": "Nope", "source_url": "http://nope/rss"},
        ],
    )
    save_fetch_file(
        get_fetch_file(today - timedelta(days=1), str(tmp_path)),
        {},
        [{"link": "https://e.com/c", "source": "Feed1", "source_url": "http://feed1.com/rss"}],
    )
    found = lookup_sources_by_links(
        ["https://e.com/a", "https://e.com/b", "https://e.com/c", "https://nope"],
        days=7,
        data_dir=str(tmp_path),
        today=today,
    )
    assert {(f["source"], f["source_url"]) for f in found} == {
        ("Feed2", "http://feed2.com/rss"),
        ("OldFeed", ""),
        ("Feed1", "http://feed1.com/rss"),
    }


MERGED = [
    {"title": "Feed1", "xmlUrl": "http://feed1.com/rss"},
    {"title": "Feed2", "xmlUrl": "http://feed2.com/rss"},
    {"title": "Infoq", "xmlUrl": "https://feed.infoq.com/"},
    {"title": "Infoq(en)", "xmlUrl": "http://www.infoq.com/rss/rss.action"},
]


def test_resolve_candidates_prefers_source_url_then_title():
    found = [
        {"source": "x", "source_url": "http://feed2.com/rss"},
        {"source": "Infoq", "source_url": ""},
        {"source": "Gone", "source_url": "http://gone/rss"},
    ]
    result = resolve_candidates(found, MERGED)
    assert [s["title"] for s in result] == ["Feed2", "Infoq"]


def test_find_sources_exact_beats_partial():
    assert [s["title"] for s in find_sources("infoq", MERGED)] == ["Infoq"]
    assert [s["title"] for s in find_sources("infoq.com", MERGED)] == ["Infoq", "Infoq(en)"]
    assert [s["title"] for s in find_sources("eed2.com", MERGED)] == ["Feed2"]
    assert [s["title"] for s in find_sources("http://feed1.com/rss", MERGED)] == ["Feed1"]
    assert find_sources("zzz", MERGED) == []
