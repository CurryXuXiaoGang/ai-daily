"""消息处理核心：过滤 → 分类 → 提交 issue → 回执。与 discord.py、AWS 解耦，便于测试。"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, Optional

from src.feedback.apply import load_feedback_preferences
from src.feedback.classifier import classify_message
from src.feedback.cursor import DEFAULT_CURSOR_FILE, load_cursor, save_cursor
from src.feedback.intake import (
    IntakeResult,
    build_payload,
    build_reply_context,
    submit_issue,
)

MAX_REPLY_CHARS = 1900


@dataclass
class IncomingMessage:
    id: str
    author_id: str
    author_is_bot: bool
    channel_id: str
    content: str
    quoted_text: Optional[str] = None


def _clip(text: str) -> str:
    if len(text) <= MAX_REPLY_CHARS:
        return text
    return text[: MAX_REPLY_CHARS - 3] + "..."


class FeedbackHandler:
    def __init__(
        self,
        config: Dict,
        classify_fn: Callable = classify_message,
        submit_fn: Callable = submit_issue,
        now_fn: Optional[Callable[[], datetime]] = None,
        data_dir: str = "news-data",
    ):
        feedback = config["feedback"]
        self.config = config
        self.channel_id = str(feedback["channel_id"])
        self.allowed_user_id = str(feedback["allowed_user_id"])
        self.cursor_file = feedback.get("cursor_file", DEFAULT_CURSOR_FILE)
        self.intake = feedback["intake"]
        self.data_dir = data_dir
        self._classify = classify_fn
        self._submit = submit_fn
        self._now = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = asyncio.Lock()

    def wants(
        self, author_id: str, author_is_bot: bool, channel_id: str, content: str
    ) -> bool:
        return (
            not author_is_bot
            and str(author_id) == self.allowed_user_id
            and str(channel_id) == self.channel_id
            and bool((content or "").strip())
        )

    def last_msg_id(self) -> Optional[int]:
        return load_cursor(self.cursor_file)

    def init_last_msg_id(self, msg_id: str) -> None:
        save_cursor(self.cursor_file, msg_id)

    async def handle(self, msg: IncomingMessage) -> Optional[str]:
        if not self.wants(msg.author_id, msg.author_is_bot, msg.channel_id, msg.content):
            return None
        async with self._lock:
            reply = await self._process(msg)
            save_cursor(self.cursor_file, msg.id)
            return _clip(reply) if reply else None

    async def _process(self, msg: IncomingMessage) -> Optional[str]:
        try:
            result = await self._classify(msg.content, self.config["llm"])
        except Exception as e:
            print(f"⚠️ 分类失败: {e}")
            return "⚠️ 没能理解，请稍后重试"
        if result.intent == "chat":
            return None

        now = self._now()
        try:
            preferences = load_feedback_preferences(self.config)
            reply_context = build_reply_context(
                msg.quoted_text, self.config, preferences.data, now, self.data_dir
            )
        except Exception as e:
            print(f"⚠️ 回复上下文构造失败: {e}")
            reply_context = {"sources": [], "links": []}
        payload = build_payload(
            project=self.intake.get("project", "ai-daily"),
            message_id=msg.id,
            title=result.title,
            summary=result.summary,
            text=msg.content,
            created_at=now,
            reply_context=reply_context,
        )
        outcome = await self._submit(payload, self.intake)
        return self._ack(outcome, result.title)

    @staticmethod
    def _ack(outcome: IntakeResult, title: str) -> str:
        if not outcome.ok:
            return "⚠️ 提交失败，请稍后重试"
        if outcome.duplicate:
            return f"ℹ️ 已存在 issue #{outcome.issue_number}\n{outcome.issue_url}"
        return (
            f"✅ 已创建 issue #{outcome.issue_number}：{title}\n{outcome.issue_url}\n"
            "agent 处理后会开 PR，合并并部署后生效"
        )
