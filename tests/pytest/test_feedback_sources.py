"""来源反查测试"""

from datetime import date, timedelta

from src.feedback.sources import extract_links, lookup_sources_by_links, resolve_candidates
from src.storage import get_fetch_file, save_fetch_file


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
