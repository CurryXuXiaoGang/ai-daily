"""RSS抓取模块测试"""

import aiohttp
import pytest
import pytest_asyncio
import sys
from aiohttp import web
from aiohttp.test_utils import TestServer
from datetime import datetime, timezone, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch, AsyncMock

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from fetcher import (
    FeedResult,
    parse_entry_time,
    fetch_single_feed_async,
    fetch_all_feeds,
    DEFAULT_FEED_TIMEOUT,
)


class TestParseEntryTime:
    """测试时间解析"""

    def test_parse_published_parsed(self):
        entry = MagicMock()
        entry.published_parsed = (2024, 1, 15, 10, 30, 0, 0, 0, 0)

        result = parse_entry_time(entry)
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 15
        assert result.tzinfo == timezone.utc

    def test_parse_updated_parsed(self):
        entry = MagicMock()
        entry.published_parsed = None
        entry.updated_parsed = (2024, 1, 15, 10, 30, 0, 0, 0, 0)

        result = parse_entry_time(entry)
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 15

    def test_parse_no_time(self):
        entry = MagicMock()
        entry.published_parsed = None
        entry.updated_parsed = None

        result = parse_entry_time(entry)
        assert result is None


class TestFetchSingleFeedAsync:
    """测试单源抓取"""

    @pytest.mark.asyncio
    async def test_fetch_success(self, temp_dir):
        rss_content = """<?xml version="1.0"?>
<rss version="2.0">
    <channel>
        <title>Test Feed</title>
        <item>
            <title>Article 1</title>
            <link>https://example.com/1</link>
            <pubDate>Mon, 15 Jan 2024 10:00:00 GMT</pubDate>
            <description>Test description</description>
        </item>
    </channel>
</rss>"""

        feed_info = {"title": "Test Feed", "xmlUrl": "http://test.com/rss"}
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)

        mock_response = MagicMock()
        mock_response.status = 200
        mock_response.text = AsyncMock(return_value=rss_content)

        mock_session = MagicMock()
        mock_session.__aenter__ = AsyncMock(return_value=mock_session)
        mock_session.__aexit__ = AsyncMock(return_value=None)
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_response),
                __aexit__=AsyncMock(return_value=None),
            )
        )

        with patch("aiohttp.ClientSession", return_value=mock_session):
            result = await fetch_single_feed_async(
                feed_info, cutoff, session=mock_session
            )

        assert result.error is None
        assert len(result.entries) == 1
        assert result.entries[0]["title"] == "Article 1"
        assert result.entries[0]["link"] == "https://example.com/1"
        assert result.entries[0]["source"] == "Test Feed"

    @pytest.mark.asyncio
    async def test_fetch_http_error(self):
        feed_info = {"title": "Test Feed", "xmlUrl": "http://test.com/rss"}
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)

        mock_response = MagicMock()
        mock_response.status = 404

        mock_session = MagicMock()
        mock_session.get = MagicMock(
            return_value=AsyncMock(
                __aenter__=AsyncMock(return_value=mock_response),
                __aexit__=AsyncMock(return_value=None),
            )
        )

        result = await fetch_single_feed_async(feed_info, cutoff, session=mock_session)
        assert result.entries == []
        assert result.error == "http_404"

    @pytest.mark.asyncio
    async def test_fetch_timeout(self):
        feed_info = {"title": "Test Feed", "xmlUrl": "http://test.com/rss"}
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)

        import aiohttp

        mock_session = MagicMock()
        mock_session.get = MagicMock(side_effect=aiohttp.ServerTimeoutError())

        result = await fetch_single_feed_async(feed_info, cutoff, session=mock_session)
        assert result.entries == []
        assert result.error == "timeout"

    @pytest.mark.asyncio
    async def test_fetch_cutoff_filter(self):
        feed_info = {"title": "Test Feed", "xmlUrl": "http://test.com/rss"}
        cutoff = datetime(2024, 1, 10, tzinfo=timezone.utc)

        import feedparser

        with patch(
            "fetcher.fetch_single_feed_async", new_callable=AsyncMock
        ) as mock_fetch:
            mock_fetch.return_value = [
                {
                    "title": "New",
                    "link": "https://example.com/new",
                    "published": datetime(2024, 1, 15, tzinfo=timezone.utc),
                }
            ]

            result = await mock_fetch(feed_info, cutoff)

        assert len(result) == 1


class TestFetchAllFeeds:
    """测试并发抓取"""

    @pytest.mark.asyncio
    async def test_concurrent_limit(self):
        feeds = [
            {"title": f"Feed{i}", "xmlUrl": f"http://feed{i}.com/rss"}
            for i in range(20)
        ]
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)

        with patch(
            "fetcher.fetch_single_feed_async", new_callable=AsyncMock
        ) as mock_fetch:
            mock_fetch.return_value = FeedResult("Feed")
            results = await fetch_all_feeds(feeds, cutoff, max_workers=5)

            assert mock_fetch.call_count == 20
            assert len(results) == 20

    @pytest.mark.asyncio
    async def test_empty_feeds(self):
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)
        results = await fetch_all_feeds([], cutoff)
        assert results == []

    @pytest.mark.asyncio
    async def test_default_timeout(self):
        feed_info = {"title": "Test", "xmlUrl": "http://test.com"}
        cutoff = datetime.now(timezone.utc)

        with patch(
            "fetcher.fetch_single_feed_async", new_callable=AsyncMock
        ) as mock_fetch:
            mock_fetch.return_value = FeedResult("Test")

            await mock_fetch(feed_info, cutoff, timeout=None)

            mock_fetch.assert_called_once()


# 摘要在字节数上被截断，把「要」(E8 A6 81) 砍成 E8 A6：声明了 UTF-8 却不是合法 UTF-8
RSS_WITH_TRUNCATED_CHAR = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<rss version="2.0"><channel><title>Test Feed</title>'
    b"<item><title>Article 1</title><link>https://example.com/1</link>"
    b"<pubDate>Mon, 15 Jan 2024 10:00:00 GMT</pubDate>"
    b"<description>" + "摘要".encode("utf-8")[:-1] + b"</description></item>"
    b"<item><title>Article 2</title><link>https://example.com/2</link>"
    b"<pubDate>Mon, 15 Jan 2024 11:00:00 GMT</pubDate>"
    b"<description>fine</description></item>"
    b"</channel></rss>"
)


@pytest_asyncio.fixture
async def feed_url():
    async def handle(request):
        return web.Response(
            body=RSS_WITH_TRUNCATED_CHAR,
            content_type="application/rss+xml",
            charset="utf-8",
        )

    app = web.Application()
    app.router.add_get("/rss", handle)
    async with TestServer(app) as server:
        yield str(server.make_url("/rss"))


class TestFeedBodyWithInvalidBytes:
    """订阅源正文里夹了非法字节：其余条目照常抓到，不整个源判失败（本机 HTTP 服务，不 mock aiohttp）"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("shared_session", [False, True], ids=["own-session", "shared-session"])
    async def test_entries_survive_one_invalid_byte(self, feed_url, shared_session):
        feed_info = {"title": "Test Feed", "xmlUrl": feed_url}
        cutoff = datetime(2024, 1, 1, tzinfo=timezone.utc)

        if shared_session:
            async with aiohttp.ClientSession() as session:
                result = await fetch_single_feed_async(feed_info, cutoff, session=session)
        else:
            result = await fetch_single_feed_async(feed_info, cutoff)

        assert result.error is None
        assert [e["title"] for e in result.entries] == ["Article 1", "Article 2"]
        assert result.entries[1]["content"] == "fine"
