"""消息分类：判断一条用户消息是需要处理的请求还是闲聊。"""

import json
from dataclasses import dataclass
from typing import Dict

from src.llm import call_llm, load_prompt
from src.markdown_utils import strip_outer_code_fence

MAX_TITLE = 80
MAX_SUMMARY = 300


class ClassifyError(Exception):
    """LLM 输出无法解析或不合法"""


@dataclass
class Classification:
    intent: str  # "request" | "chat"
    title: str
    summary: str


def parse_classification(response: str) -> Classification:
    text = strip_outer_code_fence(response or "").strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ClassifyError(f"LLM 返回的不是合法 JSON: {e}") from e
    if not isinstance(data, dict):
        raise ClassifyError("LLM 返回的不是 JSON 对象")

    intent = data.get("intent")
    if intent == "chat":
        return Classification("chat", "", "")
    if intent != "request":
        raise ClassifyError(f"未知 intent: {intent!r}")

    title = data.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ClassifyError("request 缺少 title")
    summary = data.get("summary", "")
    if not isinstance(summary, str):
        raise ClassifyError("summary 必须是字符串")
    return Classification("request", title.strip()[:MAX_TITLE], summary.strip()[:MAX_SUMMARY])


async def classify_message(user_message: str, llm_config: Dict) -> Classification:
    prompt_path = llm_config.get("prompts", {}).get(
        "feedback_classify", "prompts/feedback_classify.md"
    )
    prompt = load_prompt(prompt_path, user_message=user_message)
    response = await call_llm(prompt, llm_config, response_format={"type": "json_object"})
    return parse_classification(response)
