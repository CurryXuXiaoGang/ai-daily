"""飞书推送 send() 的行为测试：用本地 HTTP 服务代替飞书 webhook，不 mock aiohttp"""

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.push.feishu import FeishuPlatform

SUCCESS = (200, {"code": 0, "msg": "success"})


class FakeFeishuWebhook:
    """记录收到的 JSON 请求体；回复按 replies 队列给出，队列空了就回成功"""

    def __init__(self):
        self.received = []
        self.replies = []
        self.url = ""

    async def handle(self, request):
        self.received.append(await request.json())
        status, body = self.replies.pop(0) if self.replies else SUCCESS
        if isinstance(body, str):
            return web.Response(status=status, text=body)
        return web.json_response(body, status=status)


@pytest_asyncio.fixture
async def webhook(monkeypatch):
    fake = FakeFeishuWebhook()
    app = web.Application()
    app.router.add_post("/hook", fake.handle)
    async with TestServer(app) as server:
        fake.url = str(server.make_url("/hook"))
        monkeypatch.setenv("FEISHU_WEBHOOK_URL", fake.url)
        yield fake


def make_platform():
    return FeishuPlatform({"enabled": True})


@pytest.mark.asyncio
async def test_send_posts_titled_markdown_card_to_webhook(webhook):
    await make_platform().send("**正文**", "每日精选")

    assert webhook.received == [
        {
            "msg_type": "interactive",
            "card": {
                "schema": "2.0",
                "header": {
                    "title": {"content": "每日精选", "tag": "plain_text"},
                    "template": "blue",
                },
                "body": {
                    "elements": [
                        {"tag": "markdown", "content": "**正文**", "text_align": "left"}
                    ]
                },
            },
        }
    ]


@pytest.mark.asyncio
async def test_send_without_title_posts_card_with_no_title(webhook):
    await make_platform().send("只有正文")

    assert "title" not in webhook.received[0]["card"]["header"]


@pytest.mark.asyncio
async def test_send_does_not_forward_metadata_to_webhook(webhook):
    await make_platform().send("正文", "标题", {"run_id": "internal-run-42"})

    assert "internal-run-42" not in str(webhook.received)


@pytest.mark.asyncio
async def test_send_uses_webhook_from_configured_env_var_name(webhook, monkeypatch):
    monkeypatch.delenv("FEISHU_WEBHOOK_URL")
    monkeypatch.setenv("TEAM_FEISHU_HOOK", webhook.url)

    await FeishuPlatform({"enabled": True, "apiKeyName": "TEAM_FEISHU_HOOK"}).send("正文")

    assert len(webhook.received) == 1


def posted_texts(webhook):
    return [r["card"]["body"]["elements"][0]["content"] for r in webhook.received]


@pytest.mark.asyncio
async def test_send_splits_long_digest_into_ordered_cards_without_losing_lines(webhook):
    lines = [f"{i:03d}-" + "字" * 96 for i in range(100)]
    content = "\n".join(lines)

    await make_platform().send(content, "每日精选")

    texts = posted_texts(webhook)
    assert len(texts) == 2
    assert all(len(t) <= 8000 for t in texts)
    assert "\n".join(texts) == content


@pytest.mark.asyncio
async def test_send_never_puts_more_than_8000_chars_in_one_card(webhook):
    content = "甲" * 4000 + "\n" + "乙" * 4000

    await make_platform().send(content)

    assert [len(t) for t in posted_texts(webhook)] == [4000, 4000]


@pytest.mark.asyncio
async def test_send_splits_a_single_line_longer_than_the_limit_without_losing_text(webhook):
    content = "头\n" + "字" * 17000 + "\n尾"

    await make_platform().send(content)

    texts = posted_texts(webhook)
    assert all(len(t) <= 8000 for t in texts)
    assert "".join(texts).replace("\n", "") == content.replace("\n", "")


@pytest.mark.asyncio
async def test_send_raises_with_status_and_body_when_webhook_returns_http_error(webhook):
    webhook.replies.append((400, '{"code":9499,"msg":"Bad Request"}'))

    with pytest.raises(RuntimeError, match=r"400.*Bad Request"):
        await make_platform().send("正文", "标题")


@pytest.mark.asyncio
async def test_send_raises_when_http_200_carries_nonzero_code(webhook):
    webhook.replies.append((200, {"code": 19024, "msg": "Key Words Not Found"}))

    with pytest.raises(RuntimeError, match="Key Words Not Found"):
        await make_platform().send("正文", "标题")


@pytest.mark.asyncio
async def test_send_stops_after_first_rejected_card(webhook):
    webhook.replies.append((200, {"code": 19024, "msg": "Key Words Not Found"}))
    content = "\n".join("字" * 100 for _ in range(200))

    with pytest.raises(RuntimeError):
        await make_platform().send(content)

    assert len(webhook.received) == 1
