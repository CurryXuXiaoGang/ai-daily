"""自定义 API 推送平台的行为测试：用本地 HTTP 服务代替对方的 API，不 mock aiohttp"""

import pytest
import pytest_asyncio
from aiohttp import web
from aiohttp.test_utils import TestServer

from src.push import create_platform
from src.push.custom import CustomPlatform

CONFIG = {"enabled": True, "apiKeyName": "CUSTOM_PUSH_URL", "tokenKeyName": "CUSTOM_PUSH_TOKEN"}
TOKEN = "tok-secret-123"
URL = "https://api.example.invalid/push"


class FakeCustomApi:
    """记录收到的请求头与 JSON 请求体；回复按 replies 队列给出，队列空了就回 200"""

    def __init__(self):
        self.headers = []
        self.bodies = []
        self.replies = []
        self.url = ""

    async def handle(self, request):
        self.headers.append(dict(request.headers))
        self.bodies.append(await request.json())
        status, text = self.replies.pop(0) if self.replies else (200, "ok")
        return web.Response(status=status, text=text)


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("CUSTOM_PUSH_URL", URL)
    monkeypatch.setenv("CUSTOM_PUSH_TOKEN", TOKEN)


@pytest_asyncio.fixture
async def api(env, monkeypatch):
    fake = FakeCustomApi()
    app = web.Application()
    app.router.add_post("/push", fake.handle)
    async with TestServer(app) as server:
        fake.url = str(server.make_url("/push"))
        monkeypatch.setenv("CUSTOM_PUSH_URL", fake.url)
        yield fake


@pytest.mark.asyncio
async def test_send_posts_content_and_metadata_as_json(api):
    await CustomPlatform(CONFIG).send("**正文**", "标题", {"run_id": "r-1", "tags": ["a", "b"]})

    assert api.bodies == [{"content": "**正文**", "metadata": {"run_id": "r-1", "tags": ["a", "b"]}}]


@pytest.mark.asyncio
async def test_send_without_metadata_posts_null_metadata(api):
    await CustomPlatform(CONFIG).send("只有正文")

    assert api.bodies == [{"content": "只有正文", "metadata": None}]


@pytest.mark.asyncio
async def test_send_authenticates_with_bearer_token_from_configured_env_var(api):
    await CustomPlatform(CONFIG).send("正文")

    assert api.headers[0]["Authorization"] == f"Bearer {TOKEN}"
    assert api.headers[0]["Content-Type"].startswith("application/json")


@pytest.mark.asyncio
async def test_send_reads_url_and_token_from_the_env_var_names_in_config(api, monkeypatch):
    monkeypatch.delenv("CUSTOM_PUSH_URL")
    monkeypatch.delenv("CUSTOM_PUSH_TOKEN")
    monkeypatch.setenv("TEAM_HOOK_URL", api.url)
    monkeypatch.setenv("TEAM_HOOK_TOKEN", "team-token")
    config = {"enabled": True, "apiKeyName": "TEAM_HOOK_URL", "tokenKeyName": "TEAM_HOOK_TOKEN"}

    await CustomPlatform(config).send("正文")

    assert api.headers[0]["Authorization"] == "Bearer team-token"


@pytest.mark.asyncio
async def test_send_raises_with_status_and_body_when_api_returns_error(api):
    api.replies.append((500, "upstream exploded"))

    with pytest.raises(Exception, match=r"500.*upstream exploded"):
        await CustomPlatform(CONFIG).send("正文")


class TestValidateConfig:
    def test_valid_when_enabled_and_both_env_vars_set(self, env):
        assert CustomPlatform(CONFIG).validate_config(CONFIG) is True

    def test_invalid_when_disabled_even_if_env_vars_set(self, env):
        config = {**CONFIG, "enabled": False}

        assert CustomPlatform(config).validate_config(config) is False

    @pytest.mark.parametrize("missing", ["apiKeyName", "tokenKeyName"])
    def test_invalid_when_config_lacks_an_env_var_name(self, env, missing):
        config = {k: v for k, v in CONFIG.items() if k != missing}

        assert CustomPlatform(config).validate_config(config) is False

    @pytest.mark.parametrize("unset", ["CUSTOM_PUSH_URL", "CUSTOM_PUSH_TOKEN"])
    def test_invalid_when_an_env_var_is_not_set(self, env, monkeypatch, unset):
        monkeypatch.delenv(unset)

        assert CustomPlatform(CONFIG).validate_config(CONFIG) is False

    @pytest.mark.parametrize(
        "unset, still_set_value",
        [("CUSTOM_PUSH_URL", TOKEN), ("CUSTOM_PUSH_TOKEN", URL)],
    )
    def test_failure_message_names_the_unset_env_var_but_never_prints_the_other_one_s_value(
        self, env, monkeypatch, capsys, unset, still_set_value
    ):
        monkeypatch.delenv(unset)

        CustomPlatform(CONFIG).validate_config(CONFIG)

        out = capsys.readouterr().out
        assert unset in out
        assert still_set_value not in out


class TestFactory:
    def test_create_custom_platform_when_config_is_valid(self, env):
        platform = create_platform("custom", CONFIG)

        assert isinstance(platform, CustomPlatform)

    def test_create_custom_platform_returns_none_when_env_var_is_not_set(self, env, monkeypatch):
        monkeypatch.delenv("CUSTOM_PUSH_TOKEN")

        assert create_platform("custom", CONFIG) is None
