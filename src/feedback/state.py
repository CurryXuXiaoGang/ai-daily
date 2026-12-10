"""反馈状态文件：读、原子写、id 分配、操作历史与撤销。"""

import json
import os
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

STATE_VERSION = 1
DEFAULT_STATE_FILE = "news-data/feedback-state.json"
MAX_RULES = 50
MAX_PREFERENCES = 20
MAX_HISTORY = 100

LIST_NAMES = ("sources_add", "sources_block", "score_rules", "preferences")
ID_PREFIX = {
    "sources_add": "s",
    "sources_block": "b",
    "score_rules": "r",
    "preferences": "p",
}
LIMITS = {"score_rules": MAX_RULES, "preferences": MAX_PREFERENCES}
LIMIT_LABELS = {"score_rules": "规则", "preferences": "偏好"}


class StateCorruptError(Exception):
    """状态文件无法解析或结构不合法"""


class StateLimitError(Exception):
    """规则/偏好条数超出上限"""


def format_delta(delta: Union[int, str]) -> str:
    return "屏蔽（分数置 0）" if delta == "block" else f"{delta:+d}"


def state_path(config: Dict) -> str:
    return config.get("feedback", {}).get("state_file", DEFAULT_STATE_FILE)


def _empty_data() -> Dict:
    return {
        "version": STATE_VERSION,
        "seq": 0,
        "last_msg_id": None,
        "sources_add": [],
        "sources_block": [],
        "score_rules": [],
        "preferences": [],
        "history": [],
    }


class State:
    def __init__(self, data: Optional[Dict] = None):
        self.data: Dict = _empty_data()
        if data:
            self.data.update(data)

    @property
    def sources_add(self) -> List[Dict]:
        return self.data["sources_add"]

    @property
    def sources_block(self) -> List[Dict]:
        return self.data["sources_block"]

    @property
    def score_rules(self) -> List[Dict]:
        return self.data["score_rules"]

    @property
    def preferences(self) -> List[Dict]:
        return self.data["preferences"]

    @property
    def last_msg_id(self) -> Optional[int]:
        raw = self.data.get("last_msg_id")
        return int(raw) if raw is not None else None

    def set_last_msg_id(self, msg_id: str) -> None:
        current = self.last_msg_id
        if current is None or int(msg_id) > current:
            self.data["last_msg_id"] = str(msg_id)

    def new_id(self, list_name: str) -> str:
        self.data["seq"] += 1
        return f"{ID_PREFIX[list_name]}{self.data['seq']}"

    def insert(self, list_name: str, item: Dict) -> Dict:
        limit = LIMITS.get(list_name)
        if limit is not None and len(self.data[list_name]) >= limit:
            raise StateLimitError(
                f"{LIMIT_LABELS[list_name]}已达上限 {limit} 条，请先删除旧的"
            )
        if "id" not in item:
            item = {"id": self.new_id(list_name), **item}
        self.data[list_name].append(item)
        return item

    def remove(self, list_name: str, item_id: str) -> Optional[Dict]:
        items = self.data[list_name]
        for index, item in enumerate(items):
            if item.get("id") == item_id:
                return items.pop(index)
        return None

    def find(self, item_id: str) -> Optional[Tuple[str, Dict]]:
        for name in LIST_NAMES:
            for item in self.data[name]:
                if item.get("id") == item_id:
                    return name, item
        return None

    def record(
        self, op: str, target: str, inverse: List[Dict], msg_id: str, now: datetime
    ) -> None:
        self.data["history"].append(
            {
                "ts": now.isoformat(),
                "msg_id": msg_id,
                "op": op,
                "target": target,
                "inverse": inverse,
                "reverted": False,
            }
        )
        del self.data["history"][:-MAX_HISTORY]

    def undo_last(self) -> Optional[Dict]:
        for entry in reversed(self.data["history"]):
            if entry.get("reverted"):
                continue
            for step in entry["inverse"]:
                if step["action"] == "remove":
                    self.remove(step["list"], step["id"])
                elif step["action"] == "insert":
                    self.insert(step["list"], step["item"])
            entry["reverted"] = True
            return entry
        return None

    def summarize(self) -> str:
        lines = []
        for rule in self.score_rules:
            line = f"{rule['id']} 规则 [{', '.join(rule['keywords'])}] {format_delta(rule['delta'])}"
            if rule.get("source"):
                line += f" 限来源含「{rule['source']}」"
            lines.append(line)
        for pref in self.preferences:
            lines.append(f"{pref['id']} 偏好 {pref['text']}")
        for item in self.sources_add:
            lines.append(f"{item['id']} 新增源 {item['title']} {item['xmlUrl']}")
        for item in self.sources_block:
            lines.append(f"{item['id']} 屏蔽源 {item['title']} {item['xmlUrl']}")
        return "\n".join(lines)


def load_state(path: str) -> State:
    file = Path(path)
    if not file.exists():
        return State()
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise StateCorruptError(f"无法读取 {path}: {e}") from e
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        raise StateCorruptError(f"{path} 结构不合法或版本不支持")
    for name in LIST_NAMES + ("history",):
        if not isinstance(data.get(name, []), list):
            raise StateCorruptError(f"{path} 的 {name} 不是数组")
    return State(data)


def load_state_safe(path: str) -> State:
    try:
        return load_state(path)
    except StateCorruptError as e:
        print(f"⚠️ 反馈状态不可用，按无反馈处理: {e}")
        return State()


def save_state(state: State, path: str) -> None:
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=file.parent, prefix=file.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, file)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
