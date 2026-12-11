"""把请求提交给 Lambda（issue-intake）：构造 payload、同步调用、解析响应。"""

import asyncio
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, Optional

import boto3
from botocore.config import Config

from src.config import merge_sources
from src.feedback.sources import extract_links, lookup_sources_by_links, resolve_candidates

MAX_TEXT = 4000
MAX_TITLE = 80
MAX_SUMMARY = 300
MAX_ITEMS = 10
MAX_CONTEXT_BYTES = 8192


@dataclass
class IntakeResult:
    ok: bool
    issue_number: Optional[int] = None
    issue_url: str = ""
    duplicate: bool = False
    error: str = ""


def build_reply_context(
    quoted_text: Optional[str],
    config: Dict,
    prefs_data: Dict,
    now: datetime,
    data_dir: str = "news-data",
) -> Dict:
    """回复上下文只含可信信息：被回复推送里文章所属的订阅源和文章链接，不含文章原文。"""
    links = list(dict.fromkeys(extract_links(quoted_text)))[:MAX_ITEMS]
    if not links:
        return {"sources": [], "links": []}
    found = lookup_sources_by_links(
        links, config["filter"]["keep_days"], data_dir, now.date()
    )
    merged = merge_sources(config["sources"], prefs_data)
    sources = [
        {"title": s["title"], "xmlUrl": s["xmlUrl"]}
        for s in resolve_candidates(found, merged)[:MAX_ITEMS]
    ]
    return {"sources": sources, "links": links}


def _fit_context(context: dict) -> dict:
    """Trim context to ≤ MAX_CONTEXT_BYTES by dropping links then sources from the end."""
    def _size(links, sources):
        c = {"discord_message_id": context["discord_message_id"], "reply": {"sources": sources, "links": links}}
        return len(json.dumps(c, ensure_ascii=False).encode("utf-8"))

    if _size(context["reply"]["links"], context["reply"]["sources"]) <= MAX_CONTEXT_BYTES:
        return context

    links = list(context["reply"]["links"])
    sources = list(context["reply"]["sources"])
    while links and _size(links, sources) > MAX_CONTEXT_BYTES:
        links.pop()
    while sources and _size(links, sources) > MAX_CONTEXT_BYTES:
        sources.pop()
    return {"discord_message_id": context["discord_message_id"], "reply": {"sources": sources, "links": links}}


def build_payload(
    *,
    project: str,
    message_id: str,
    title: str,
    summary: str,
    text: str,
    created_at: datetime,
    reply_context: Dict,
) -> Dict:
    return {
        "v": 1,
        "project": project,
        "source": "discord",
        "dedupe_key": f"{project}/discord/{message_id}",
        "title": title[:MAX_TITLE],
        "summary": summary[:MAX_SUMMARY],
        "text": text[:MAX_TEXT],
        "created_at": created_at.isoformat(),
        "context": _fit_context({"discord_message_id": str(message_id), "reply": reply_context}),
    }


def _invoke(payload: Dict, function_name: str, region: Optional[str], timeout: int) -> Dict:
    client = boto3.client(
        "lambda",
        region_name=region,
        config=Config(connect_timeout=5, read_timeout=timeout, retries={"max_attempts": 1}),
    )
    response = client.invoke(
        FunctionName=function_name,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    body = response["Payload"].read()
    if response.get("FunctionError"):
        raise RuntimeError(f"Lambda 执行出错: {response['FunctionError']}")
    return json.loads(body or b"{}")


async def submit_issue(payload: Dict, intake_config: Dict) -> IntakeResult:
    timeout = int(intake_config.get("timeout_seconds", 15))
    try:
        result = await asyncio.to_thread(
            _invoke,
            payload,
            intake_config["function_name"],
            intake_config.get("awsRegion"),
            timeout,
        )
    except Exception as e:
        print(f"⚠️ 调用 Lambda 失败: {e}")
        return IntakeResult(ok=False, error=str(e))
    if not isinstance(result, dict) or not result.get("ok"):
        error = result.get("error", "unknown") if isinstance(result, dict) else "bad response"
        return IntakeResult(ok=False, error=str(error))
    return IntakeResult(
        ok=True,
        issue_number=result.get("issue_number"),
        issue_url=result.get("issue_url", ""),
        duplicate=bool(result.get("duplicate")),
    )
