"""Discord 消息游标：记录已处理到的消息 id，用于启动补扫。"""

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from src.state_sync import upload_cursor_async

DEFAULT_CURSOR_FILE = "news-data/feedback-cursor.json"


def load_cursor(path) -> Optional[int]:
    file = Path(path)
    if not file.exists():
        return None
    try:
        raw = json.loads(file.read_text(encoding="utf-8")).get("last_msg_id")
        return int(raw) if raw is not None else None
    except (OSError, ValueError, AttributeError, TypeError):
        print(f"⚠️ 游标文件不可用，按首次启动处理: {path}")
        return None


def save_cursor(path, msg_id) -> None:
    """只前进不后退：新值不大于现有游标时不写。写成功后异步镜像到 S3（仅设置了 STATE_BUCKET 时）。"""
    current = load_cursor(path)
    if current is not None and int(msg_id) <= current:
        return
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=file.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"last_msg_id": str(msg_id)}, f)
        os.replace(tmp, file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    upload_cursor_async(file)
