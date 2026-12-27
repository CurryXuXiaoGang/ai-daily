"""整轮抓取任务的行为测试夹具：只替换订阅响应、评分、即时推送生成和推送平台，其余是真实代码"""

import json
import sys
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import run_fetch_job
from src.storage import read_entries

EMPTY_OPML = '<?xml version="1.0"?><opml version="2.0"><body></body></opml>'
DEFAULT_SCORE = 50


def rss_xml(items):
    """published 为 datetime、原样写入 pubDate 的字符串，或 None（不写 pubDate）；可选第四项是正文 HTML，缺省用标题"""
    parts = []
    for title, link, published, *body in items:
        if published is None:
            pub = ""
        else:
            text = format_datetime(published) if isinstance(published, datetime) else published
            pub = f"<pubDate>{text}</pubDate>"
        parts.append(
            f"<item><title>{escape(title)}</title><link>{escape(link)}</link>"
            f"{pub}<description>{escape(body[0] if body else title)}</description></item>"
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
        self.data_dir = tmp_path / "news-data"
        self.responses = {}
        self.scores = {}
        self.scored_titles = []
        self.immediate_push_inputs = []
        self.platform_sends = []

    def feed(self, title, items):
        url = f"https://feeds.test/{len(self.responses)}.xml"
        self.config["sources"]["add"].append(
            {"title": title, "xmlUrl": url, "category": "test"}
        )
        self.responses[url] = rss_xml(items)

    def failing_feed(self, title, error):
        """该订阅源的抓取抛出 error（真实抓取层会抛的异常）"""
        url = f"https://feeds.test/{len(self.responses)}.xml"
        self.config["sources"]["add"].append(
            {"title": title, "xmlUrl": url, "category": "test"}
        )
        self.responses[url] = error

    async def run(self, now=None):
        async def fake_fetch(url, timeout, session=None):
            response = self.responses[url]
            if isinstance(response, BaseException):
                raise response
            return response

        async def fake_score(entries, llm_config, user_preferences=""):
            self.scored_titles.extend(e["title"] for e in entries)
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
            await run_fetch_job(self.config, now=now)

    def health_rounds(self, day=None):
        """某天健康记录文件里每一轮的 {订阅源名: 记录}，按写入顺序"""
        files = sorted(self.data_dir.glob("source-health-*.jsonl"))
        if day is not None:
            files = [f for f in files if f.stem == f"source-health-{day}"]
        return [
            {feed["title"]: feed for feed in json.loads(line)["feeds"]}
            for f in files
            for line in f.read_text(encoding="utf-8").splitlines()
        ]

    def saved_by_day(self):
        return {
            f.stem.removeprefix("fetch-"): [e["title"] for e in read_entries(str(f))]
            for f in sorted(self.data_dir.glob("fetch-*.json"))
        }

    def saved_titles(self):
        return [t for titles in self.saved_by_day().values() for t in titles]
