"""Discord 推送 send() 的行为测试：用本地 HTTP 服务代替 Discord webhook，不 mock aiohttp"""

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.push.discord import DiscordPlatform


class FakeDiscordWebhook:
    """记录收到的 JSON 请求体，一律回 204（Discord webhook 成功时的状态码）"""

    def __init__(self):
        self.received = []
        self.url = ""

    async def handle(self, request):
        self.received.append(await request.json())
        return web.Response(status=204)


@pytest_asyncio.fixture
async def webhook(monkeypatch):
    fake = FakeDiscordWebhook()
    app = web.Application()
    app.router.add_post("/hook", fake.handle)
    async with TestServer(app) as server:
        fake.url = str(server.make_url("/hook"))
        monkeypatch.setenv("DISCORD_WEBHOOK_URL", fake.url)
        yield fake


def posted_texts(webhook):
    return [r["content"] for r in webhook.received]


@pytest.mark.asyncio
async def test_send_splits_a_single_line_longer_than_the_limit_without_losing_text(webhook):
    content = "头\n" + "字" * 4500 + "\n尾"

    await DiscordPlatform({"enabled": True}).send(content)

    texts = posted_texts(webhook)
    assert all(len(t) <= 2000 for t in texts)
    assert "".join(texts).replace("\n", "") == content.replace("\n", "")
