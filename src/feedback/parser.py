"""把用户回复解析成类型化 ops，并做 schema 校验。"""

import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Union

from src.llm import call_llm, load_prompt
from src.markdown_utils import strip_outer_code_fence

DELTAS = {5, 10, 20, -5, -10, -20}
MAX_KEYWORDS = 10
MAX_KEYWORD_LEN = 30
MAX_PREF_LEN = 200
MAX_NOTE_LEN = 60
MAX_SOURCE_LEN = 60
MAX_QUOTED_CHARS = 3000
_ID_RE = re.compile(r"^[sbrp]\d+$")


class ParseError(Exception):
    """LLM 输出无法解析或 op 校验不通过"""


@dataclass
class ParseResult:
    intent: str
    ops: List[Dict]
    clarify: Optional[str]


def _text(value, name: str, max_len: int, allow_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ParseError(f"{name} 必须是字符串")
    value = value.strip()
    if not value and not allow_empty:
        raise ParseError(f"{name} 不能为空")
    if len(value) > max_len:
        raise ParseError(f"{name} 超过 {max_len} 字")
    return value


def _delta(value) -> Union[int, str]:
    if value == "block":
        return "block"
    if isinstance(value, bool):
        raise ParseError("delta 不合法")
    if isinstance(value, str):
        try:
            value = int(value.strip())
        except ValueError as e:
            raise ParseError(f"delta 不合法: {value!r}") from e
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if not isinstance(value, int) or value not in DELTAS:
        raise ParseError('delta 只能是 5/10/20/-5/-10/-20 或 "block"')
    return value


def _validate_op(op) -> Dict:
    if not isinstance(op, dict):
        raise ParseError("op 必须是对象")
    op_type = op.get("type")

    if op_type == "add_source":
        category = op.get("category")
        return {
            "type": op_type,
            "input": _text(op.get("input"), "add_source.input", 500),
            "category": _text(category, "category", 30) if category else None,
        }

    if op_type == "block_source":
        target = op.get("target")
        if not isinstance(target, dict):
            raise ParseError("block_source.target 必须是对象")
        if target.get("from_reply") is True:
            return {"type": op_type, "target": {"from_reply": True}}
        if target.get("url"):
            return {"type": op_type, "target": {"url": _text(target["url"], "target.url", 500)}}
        if target.get("name"):
            return {"type": op_type, "target": {"name": _text(target["name"], "target.name", 100)}}
        raise ParseError("block_source.target 需要 from_reply / url / name 之一")

    if op_type == "add_rule":
        keywords = op.get("keywords")
        if not isinstance(keywords, list) or not 1 <= len(keywords) <= MAX_KEYWORDS:
            raise ParseError(f"keywords 需要 1-{MAX_KEYWORDS} 个")
        source = op.get("source")
        return {
            "type": op_type,
            "keywords": [_text(k, "keyword", MAX_KEYWORD_LEN) for k in keywords],
            "delta": _delta(op.get("delta")),
            "source": _text(source, "source", MAX_SOURCE_LEN) if source else None,
            "note": _text(op.get("note") or "", "note", MAX_NOTE_LEN, allow_empty=True),
        }

    if op_type == "add_preference":
        return {"type": op_type, "text": _text(op.get("text"), "text", MAX_PREF_LEN)}

    if op_type == "remove":
        item_id = op.get("id")
        if not isinstance(item_id, str) or not _ID_RE.match(item_id):
            raise ParseError("remove.id 不合法")
        return {"type": op_type, "id": item_id}

    if op_type in ("undo", "list"):
        return {"type": op_type}

    raise ParseError(f"不支持的操作类型: {op_type!r}")


def validate_ops(raw_ops) -> List[Dict]:
    if not isinstance(raw_ops, list):
        raise ParseError("ops 必须是数组")
    return [_validate_op(op) for op in raw_ops]


def parse_response(response: str) -> ParseResult:
    text = strip_outer_code_fence(response or "").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ParseError(f"LLM 返回的不是合法 JSON: {e}") from e
    if not isinstance(data, dict):
        raise ParseError("LLM 返回的不是 JSON 对象")

    intent = data.get("intent")
    if intent == "chat":
        return ParseResult("chat", [], None)
    if intent != "feedback":
        raise ParseError(f"未知 intent: {intent!r}")

    clarify = data.get("clarify")
    if isinstance(clarify, str) and clarify.strip():
        return ParseResult("feedback", [], clarify.strip())

    ops = validate_ops(data.get("ops", []))
    if not ops:
        raise ParseError("没有解析出可执行的变更")
    return ParseResult("feedback", ops, None)


async def parse_message(
    user_message: str,
    quoted_text: Optional[str],
    state_summary: str,
    pending: Optional[str],
    llm_config: Dict,
) -> ParseResult:
    prompt_path = llm_config.get("prompts", {}).get(
        "feedback_parse", "prompts/feedback_parse.md"
    )
    prompt = load_prompt(
        prompt_path,
        state_summary=state_summary or "（空）",
        pending=pending or "（无）",
        quoted_text=(quoted_text or "（无）")[:MAX_QUOTED_CHARS],
        user_message=user_message,
    )
    response = await call_llm(
        prompt, llm_config, response_format={"type": "json_object"}
    )
    return parse_response(response)
