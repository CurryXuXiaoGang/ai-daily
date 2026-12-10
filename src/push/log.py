"""日志推送平台:把推送内容打印到 stdout(systemd 下即 journald),用于无外部推送渠道时调试"""

from typing import Dict

from .base import PushPlatform


class LogPlatform(PushPlatform):
    def validate_config(self, config: Dict) -> bool:
        return bool(config.get("enabled", False))

    async def send(self, content: str, title: str = None, metadata: Dict = None):
        bar = "=" * 60
        print(bar)
        if title:
            print(f"📬 {title}")
            print(bar)
        print(content)
        print(bar)
