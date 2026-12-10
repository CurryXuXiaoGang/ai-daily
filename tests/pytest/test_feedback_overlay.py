"""订阅源叠加与 source_url 测试"""

from datetime import datetime, timezone

from src.config import merge_sources
from src.fetcher import _parse_feed_entries


def _urls(sources):
    return {s["xmlUrl"] for s in sources}


def test_overlay_none_keeps_old_behaviour(sample_opml):
    cfg = {"base_opml": sample_opml, "add": [], "block": [], "block_domains": []}
    assert _urls(merge_sources(cfg)) == {"http://feed1.com/rss", "http://feed2.com/rss"}


def test_overlay_adds_and_blocks(sample_opml):
    cfg = {"base_opml": sample_opml, "add": [], "block": [], "block_domains": []}
    overlay = {
        "sources_add": [{"id": "s1", "title": "New", "xmlUrl": "http://new.com/rss", "category": "X"}],
        "sources_block": [{"id": "b2", "title": "Feed1", "xmlUrl": "http://feed1.com/rss"}],
    }
    assert _urls(merge_sources(cfg, overlay)) == {"http://feed2.com/rss", "http://new.com/rss"}


def test_overlay_combines_with_config_add_and_block(sample_opml):
    cfg = {
        "base_opml": sample_opml,
        "add": [{"title": "Cfg", "xmlUrl": "http://cfg.com/rss", "category": "c"}],
        "block": [{"title": "Feed2", "xmlUrl": "http://feed2.com/rss"}],
        "block_domains": [],
    }
    overlay = {"sources_add": [], "sources_block": [{"title": "Cfg", "xmlUrl": "http://cfg.com/rss"}]}
    assert _urls(merge_sources(cfg, overlay)) == {"http://feed1.com/rss"}


def test_overlay_added_source_still_subject_to_block_domains(sample_opml):
    cfg = {"base_opml": sample_opml, "add": [], "block": [], "block_domains": ["*.substack.com"]}
    overlay = {"sources_add": [{"title": "S", "xmlUrl": "https://foo.substack.com/feed"}], "sources_block": []}
    assert "https://foo.substack.com/feed" not in _urls(merge_sources(cfg, overlay))


def test_parsed_entries_carry_source_url():
    rss = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>T</title>'
        "<item><title>a</title><link>https://e.com/1</link></item></channel></rss>"
    )
    entries = _parse_feed_entries(
        rss, {"title": "T", "xmlUrl": "http://t.com/rss"}, datetime(2000, 1, 1, tzinfo=timezone.utc)
    )
    assert entries[0]["source"] == "T"
    assert entries[0]["source_url"] == "http://t.com/rss"
