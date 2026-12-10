"""discord.py 适配层：把 Discord 消息转成 IncomingMessage，交给 FeedbackHandler。"""

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

import discord

from src.config import validate_feedback_config
from src.feedback.handler import FeedbackHandler, IncomingMessage

CATCH_UP_LIMIT = 20
CATCH_UP_WINDOW = timedelta(hours=24)


async def _quoted_text(message) -> Optional[str]:
    reference = message.reference
    if reference is None or reference.message_id is None:
        return None
    resolved = reference.resolved
    if isinstance(resolved, discord.Message):
        return resolved.content
    try:
        fetched = await message.channel.fetch_message(reference.message_id)
    except discord.HTTPException:
        return None
    return fetched.content


class FeedbackClient(discord.Client):
    def __init__(self, handler: FeedbackHandler, channel_id: int):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.handler = handler
        self.channel_id = channel_id
        self._caught_up = False

    async def on_ready(self):
        print(f"✅ Feedback bot 已连接: {self.user}")
        if self._caught_up:
            return
        self._caught_up = True
        try:
            await self._catch_up()
        except Exception as e:
            print(f"⚠️ 启动补扫失败: {e}")

    async def on_message(self, message):
        if message.channel.id == self.channel_id:
            await self._process(message)

    async def _process(self, message):
        if not self.handler.wants(
            str(message.author.id),
            message.author.bot,
            str(message.channel.id),
            message.content or "",
        ):
            return
        try:
            incoming = IncomingMessage(
                id=str(message.id),
                author_id=str(message.author.id),
                author_is_bot=message.author.bot,
                channel_id=str(message.channel.id),
                content=message.content,
                quoted_text=await _quoted_text(message),
            )
            reply = await self.handler.handle(incoming)
        except Exception as e:
            print(f"❌ 处理消息失败: {e}")
            reply = "⚠️ 处理出错，请稍后重试"
        if reply:
            await message.reply(reply, mention_author=False)

    async def _catch_up(self):
        channel = self.get_channel(self.channel_id) or await self.fetch_channel(
            self.channel_id
        )
        last = self.handler.last_msg_id()
        if last is None:
            latest = [m async for m in channel.history(limit=1)]
            if latest:
                self.handler.init_last_msg_id(str(latest[0].id))
            print("ℹ️ 首次启动，跳过补扫")
            return
        cutoff = datetime.now(timezone.utc) - CATCH_UP_WINDOW
        missed = [
            m
            async for m in channel.history(limit=CATCH_UP_LIMIT)
            if m.id > last and m.created_at >= cutoff
        ]
        for message in sorted(missed, key=lambda m: m.id):
            await self._process(message)
        print(f"ℹ️ 启动补扫完成: 处理 {len(missed)} 条")


async def run_feedback(config: Dict) -> None:
    key_name = validate_feedback_config(config)
    discord.utils.setup_logging(level=logging.INFO)
    handler = FeedbackHandler(config)
    client = FeedbackClient(handler, int(config["feedback"]["channel_id"]))
    await client.start(os.environ[key_name])
