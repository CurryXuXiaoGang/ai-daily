"""send_to_platforms 的行为测试：多个平台依次发送，已启用却用不了的平台要在日志里看得见

飞书那头用本机起的 aiohttp 服务代替 webhook，不 mock aiohttp；日志平台把正文打到 stdout，
用来观察“发出去了”。
"""

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.push import send_to_platforms


class FakeFeishuWebhook:
    def __init__(self):
        self.status = 200
        self.body = {"code": 0, "msg": "success"}
        self.url = ""

    async def handle(self, request):
        await request.read()
        return web.json_response(self.body, status=self.status)


@pytest_asyncio.fixture
async def feishu_webhook(monkeypatch):
    fake = FakeFeishuWebhook()
    app = web.Application()
    app.router.add_post("/hook", fake.handle)
    async with TestServer(app) as server:
        fake.url = str(server.make_url("/hook"))
        monkeypatch.setenv("FEISHU_WEBHOOK_URL", fake.url)
        yield fake


@pytest.fixture(autouse=True)
def no_webhook_env(monkeypatch):
    monkeypatch.delenv("FEISHU_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)


@pytest.mark.asyncio
async def test_failing_platform_does_not_stop_the_platforms_after_it(
    feishu_webhook, capsys
):
    feishu_webhook.status = 500
    feishu_webhook.body = {"msg": "boom"}

    await send_to_platforms(
        "今日正文", {"feishu": {"enabled": True}, "log": {"enabled": True}}, "标题"
    )

    out = capsys.readouterr().out
    assert "❌ 推送到 feishu 失败" in out
    assert "今日正文" in out
    assert "✅ 已推送到 log" in out


@pytest.mark.asyncio
async def test_enabled_platform_without_webhook_env_is_reported_as_skipped(capsys):
    await send_to_platforms(
        "正文",
        {"feishu": {"enabled": True}, "log": {"enabled": True}},
    )

    out = capsys.readouterr().out
    assert "FEISHU_WEBHOOK_URL" in out
    assert "跳过" in out


@pytest.mark.asyncio
async def test_skip_report_uses_the_configured_env_var_name(capsys):
    await send_to_platforms(
        "正文",
        {"feishu": {"enabled": True, "apiKeyName": "MY_FEISHU_HOOK"}},
    )

    assert "MY_FEISHU_HOOK" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_discord_webhook_with_unexpected_address_is_skipped_without_echoing_it(
    monkeypatch, capsys
):
    monkeypatch.setenv("DISCORD_WEBHOOK_URL", "https://example.invalid/token-abc123")

    await send_to_platforms("正文", {"discord": {"enabled": True}})

    out = capsys.readouterr().out
    assert "DISCORD_WEBHOOK_URL" in out
    assert "跳过" in out
    assert "token-abc123" not in out


@pytest.mark.asyncio
async def test_disabled_platform_stays_silent(capsys):
    await send_to_platforms(
        "正文",
        {"discord": {"enabled": False}, "feishu": {"enabled": False}},
    )

    assert capsys.readouterr().out == ""


@pytest.mark.asyncio
async def test_nothing_delivered_by_enabled_platforms_is_reported_as_failure(capsys):
    await send_to_platforms("正文", {"feishu": {"enabled": True}})

    assert "❌ 没有任何推送平台送达" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_every_enabled_platform_failing_is_reported_as_failure(
    feishu_webhook, capsys
):
    feishu_webhook.status = 500
    feishu_webhook.body = {"msg": "boom"}

    await send_to_platforms("正文", {"feishu": {"enabled": True}})

    assert "❌ 没有任何推送平台送达" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_skipped_platform_is_not_a_failure_when_another_one_delivered(capsys):
    await send_to_platforms(
        "正文", {"feishu": {"enabled": True}, "log": {"enabled": True}}
    )

    out = capsys.readouterr().out
    assert "✅ 已推送到 log" in out
    assert "❌" not in out


@pytest.mark.asyncio
async def test_all_platforms_disabled_is_not_a_failure(capsys):
    await send_to_platforms(
        "正文", {"discord": {"enabled": False}, "log": {"enabled": False}}
    )

    assert "❌" not in capsys.readouterr().out
