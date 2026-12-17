"""整轮抓取任务的行为测试夹具。

只替换边界：订阅响应、评分、即时推送的生成、推送平台。订阅解析、回看窗口、
去重、入库、热点判定都是真实代码。测试通过夹具观察"存了什么、推了什么"，
不断言内部函数的调用。
"""

import sys
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import run_fetch_job
from src.storage import get_fetch_file, read_entries

EMPTY_OPML = '<?xml version="1.0"?><opml version="2.0"><body></body></opml>'
DEFAULT_SCORE = 50


def rss_xml(items):
    """items: [(title, link, published)]，published 是 datetime、原样写入 pubDate 的字符串，或 None（不写 pubDate）"""
    parts = []
    for title, link, published in items:
        if published is None:
            pub = ""
        else:
            text = format_datetime(published) if isinstance(published, datetime) else published
            pub = f"<pubDate>{text}</pubDate>"
        parts.append(
            f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
            f"{pub}<description>{escape(title)}</description></item>"
        )
    return (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>t</title>'
        + "".join(parts)
        + "</channel></rss>"
    )


class FetchJobHarness:
    def __init__(self, tmp_path, monkeypatch, config):
        monkeypatch.chdir(tmp_path)
        opml = tmp_path / "empty.opml"
        opml.write_text(EMPTY_OPML, encoding="utf-8")
        config["sources"] = {"base_opml": str(opml), "add": [], "block": []}
        self.config = config
        self.responses = {}
        self.scores = {}
        self.immediate_push_inputs = []
        self.platform_sends = []

    def feed(self, title, items):
        url = f"https://feeds.test/{len(self.responses)}.xml"
        self.config["sources"]["add"].append(
            {"title": title, "xmlUrl": url, "category": "test"}
        )
        self.responses[url] = rss_xml(items)

    async def run(self, now=None):
        async def fake_fetch(url, timeout, session=None):
            return self.responses.get(url)

        async def fake_score(entries, llm_config, user_preferences=""):
            scored = [
                {
                    **e,
                    "score": self.scores.get(e["title"], DEFAULT_SCORE),
                    "tags": [],
                    "summary": e["title"],
                }
                for e in entries
            ]
            return scored, []

        async def fake_immediate_push(entries, llm_config, recent_push_context=""):
            self.immediate_push_inputs.append([e["title"] for e in entries])
            return "# 测试快讯\n正文", None

        async def fake_send(content, push_config, title, metadata=None):
            self.platform_sends.append(title)

        with patch("src.fetcher._fetch_aiohttp_content", fake_fetch), patch(
            "src.main.score_batch", fake_score
        ), patch("src.main.generate_immediate_push", fake_immediate_push), patch(
            "src.main.send_to_platforms", fake_send
        ):
            await run_fetch_job(self.config, **({"now": now} if now else {}))

    def saved_titles(self):
        return [e["title"] for e in read_entries(get_fetch_file())]
