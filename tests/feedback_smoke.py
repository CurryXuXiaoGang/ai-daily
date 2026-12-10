"""手工冒烟：用真实 bot token 读取反馈频道最近 10 条消息，检查权限与 Message Content Intent。

只读，不会往频道发送任何内容。
用法（在仓库根目录）：python tests/feedback_smoke.py
"""

import asyncio
import os
import sys
from pathlib import Path

import aiohttp
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import load_config, validate_feedback_config  # noqa: E402

API = "https://discord.com/api/v10"


async def main() -> int:
    load_dotenv()
    config = load_config()
    key_name = validate_feedback_config(config)
    token = os.environ[key_name]
    channel = config["feedback"]["channel_id"]

    async with aiohttp.ClientSession(headers={"Authorization": f"Bot {token}"}) as session:
        async with session.get(f"{API}/channels/{channel}/messages?limit=10") as resp:
            print("HTTP", resp.status)
            body = await resp.json()
            if resp.status != 200:
                print(body)
                print("401 = token 无效；403 = bot 没有该频道的 View Channel / Read Message History 权限")
                return 1

    for message in reversed(body):
        reply_to = (message.get("message_reference") or {}).get("message_id")
        content = message.get("content", "")
        print(
            f"[type={message['type']}] {message['author']['username']} "
            f"bot={message['author'].get('bot', False)} reply_to={reply_to} content={content[:60]!r}"
        )
        if not content and message["type"] in (0, 19):
            print("  ! 正文为空：Message Content Intent 可能没有开启")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
