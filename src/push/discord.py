"""Discord推送平台"""

import os
from typing import Dict

import aiohttp

from .base import PushPlatform


class DiscordPlatform(PushPlatform):
    """Discord Webhook推送"""

    def __init__(self, config: Dict):
        super().__init__(config)
        self.api_key_name = config.get("apiKeyName", "DISCORD_WEBHOOK_URL")
        self.webhook_url = os.environ.get(self.api_key_name, "")

    def validate_config(self, config: Dict) -> bool:
        """检查Discord配置是否有效"""
        if not config.get("enabled", False):
            return False
        api_key_name = config.get("apiKeyName", "DISCORD_WEBHOOK_URL")
        webhook = os.environ.get(api_key_name, "")
        if not webhook:
            print(f"⚠️ Discord 推送已启用，但环境变量 {api_key_name} 未设置，已跳过")
            return False
        if not webhook.startswith("https://discord.com/api/webhooks/"):
            print(
                f"⚠️ Discord 推送已启用，但环境变量 {api_key_name} 的值不是 "
                "https://discord.com/api/webhooks/ 开头的地址，已跳过"
            )
            return False
        return True

    async def send(self, content: str, title: str = None, metadata: Dict = None):
        """发送到Discord（忽略 metadata）"""
        full_content = f"# {title}\n\n{content}" if title else content
        chunks = self._split_content(full_content, limit=2000)  # Discord 单条消息上限

        async with aiohttp.ClientSession() as session:
            for chunk in chunks:
                payload = {"content": chunk}
                async with session.post(self.webhook_url, json=payload) as resp:
                    if resp.status != 204:
                        text = await resp.text()
                        raise RuntimeError(f"Discord推送失败: {resp.status} - {text}")
