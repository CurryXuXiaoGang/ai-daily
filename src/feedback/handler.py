"""消息处理核心：与 discord.py 解耦，便于测试。"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Dict, Optional

from src.feedback.ops import ExecContext, execute_ops
from src.feedback.parser import ParseError, parse_message
from src.feedback.state import (
    State,
    StateCorruptError,
    load_state,
    save_state,
    state_path,
)

MAX_REPLY_CHARS = 1900
UNDO_HINT = "回复「撤销」可回退"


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
        parse_fn: Callable = parse_message,
        now_fn: Optional[Callable[[], datetime]] = None,
        data_dir: str = "news-data",
    ):
        feedback = config["feedback"]
        self.config = config
        self.channel_id = str(feedback["channel_id"])
        self.allowed_user_id = str(feedback["allowed_user_id"])
        self.confirm_ttl = int(feedback.get("confirm_ttl_seconds", 600))
        self.state_file = state_path(config)
        self.data_dir = data_dir
        self._parse = parse_fn
        self._now = now_fn or (lambda: datetime.now(timezone.utc))
        self._lock = asyncio.Lock()
        self._pending: Optional[Dict] = None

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
        try:
            return load_state(self.state_file).last_msg_id
        except StateCorruptError:
            return None

    def init_last_msg_id(self, msg_id: str) -> None:
        try:
            state = load_state(self.state_file)
        except StateCorruptError as e:
            print(f"⚠️ 无法初始化 last_msg_id: {e}")
            return
        state.set_last_msg_id(msg_id)
        save_state(state, self.state_file)

    async def handle(self, msg: IncomingMessage) -> Optional[str]:
        if not self.wants(msg.author_id, msg.author_is_bot, msg.channel_id, msg.content):
            return None
        async with self._lock:
            try:
                state = load_state(self.state_file)
            except StateCorruptError as e:
                print(f"❌ {e}")
                return "⚠️ 反馈状态文件损坏，已拒绝修改，请先检查或删除它"
            reply = await self._process(state, msg)
            state.set_last_msg_id(msg.id)
            save_state(state, self.state_file)
            return _clip(reply) if reply else None

    async def _process(self, state: State, msg: IncomingMessage) -> Optional[str]:
        pending = self._peek_pending()
        try:
            result = await self._parse(
                msg.content,
                msg.quoted_text,
                state.summarize(),
                pending,
                self.config["llm"],
            )
        except ParseError as e:
            return f"⚠️ 没能理解：{e}"
        except Exception as e:
            print(f"⚠️ 解析失败: {e}")
            return "⚠️ 没能理解，请稍后重试"

        if result.intent == "chat":
            return None

        if result.clarify:
            self._set_pending(f"用户原话：{msg.content}\n机器人的提问：{result.clarify}")
            return f"❓ {result.clarify}"

        ctx = ExecContext(
            config=self.config,
            quoted_text=msg.quoted_text or "",
            msg_id=msg.id,
            now=self._now(),
            data_dir=self.data_dir,
        )
        outcomes = await execute_ops(state, result.ops, ctx)

        clarify = next((o for o in outcomes if o.kind == "clarify"), None)
        if clarify:
            self._set_pending(f"用户原话：{msg.content}\n{clarify.pending_context}")
        else:
            self._pending = None

        lines = [o.text for o in outcomes]
        if any(o.changed for o in outcomes):
            lines.append(UNDO_HINT)
        return "\n".join(lines)

    def _set_pending(self, context: str) -> None:
        self._pending = {
            "context": context,
            "expires": self._now() + timedelta(seconds=self.confirm_ttl),
        }

    def _peek_pending(self) -> Optional[str]:
        if self._pending is None:
            return None
        if self._now() >= self._pending["expires"]:
            self._pending = None
            return None
        return self._pending["context"]
