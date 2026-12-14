"""AWS Lambda：把请求落成私有仓库里的 GitHub issue（与项目无关的通用入口）。

event 是版本化 payload；返回 {"ok": bool, ...}，不向调用方抛异常。
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

API_BASE = "https://api.github.com"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
KEY_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,200}$")
MAX_TEXT = 4000
MAX_TITLE = 80
MAX_SUMMARY = 300
MAX_CONTEXT_BYTES = 8192
HTTP_TIMEOUT = 8

_token_cache = None


class InvalidPayload(ValueError):
    """payload 不合法"""


class GitHubError(Exception):
    def __init__(self, status, message=""):
        super().__init__(f"{status} {message}")
        self.status = status


def _text(event, key, max_len, required=True):
    value = event.get(key, "")
    if not isinstance(value, str):
        raise InvalidPayload(f"{key} 必须是字符串")
    value = value.strip()
    if required and not value:
        raise InvalidPayload(f"{key} 不能为空")
    if len(value) > max_len:
        raise InvalidPayload(f"{key} 超过 {max_len} 字")
    return value


def validate(event):
    if not isinstance(event, dict):
        raise InvalidPayload("payload 必须是对象")
    if event.get("v") != 1:
        raise InvalidPayload("不支持的版本")
    for key in ("project", "source"):
        value = event.get(key)
        if not isinstance(value, str) or not NAME_RE.match(value):
            raise InvalidPayload(f"{key} 不合法")
    dedupe_key = event.get("dedupe_key")
    if not isinstance(dedupe_key, str) or not KEY_RE.match(dedupe_key):
        raise InvalidPayload("dedupe_key 不合法")
    context = event.get("context", {})
    if not isinstance(context, dict):
        raise InvalidPayload("context 必须是对象")
    if len(json.dumps(context, ensure_ascii=False).encode("utf-8")) > MAX_CONTEXT_BYTES:
        raise InvalidPayload("context 过大")
    return {
        "project": event["project"],
        "source": event["source"],
        "dedupe_key": dedupe_key,
        "title": _text(event, "title", MAX_TITLE),
        "summary": _text(event, "summary", MAX_SUMMARY, required=False),
        "text": _text(event, "text", MAX_TEXT),
        "context": context,
    }


def _token():
    global _token_cache
    if _token_cache is None:
        import boto3

        secret = boto3.client("secretsmanager").get_secret_value(
            SecretId=os.environ["GITHUB_TOKEN_SECRET_ID"]
        )
        _token_cache = secret["SecretString"].strip()
    return _token_cache


def _github(method, path, token, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    request = urllib.request.Request(
        API_BASE + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "curry-issue-intake",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            return json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        raise GitHubError(e.code, str(e.reason)) from e
    except urllib.error.URLError as e:
        raise GitHubError(0, str(e.reason)) from e


def find_existing(token, repo, key):
    # 搜索索引有秒级延迟，去重是尽力而为；命中后再精确比对正文里的整行，避免模糊匹配
    query = f'repo:{repo} is:issue in:body "dedupe-key: {key}"'
    result = _github(
        "GET", "/search/issues?" + urllib.parse.urlencode({"q": query, "per_page": 5}), token
    )
    needle = f"dedupe-key: {key}"
    for item in result.get("items", []):
        if needle in (item.get("body") or "").splitlines():
            return item
    return None


def _code_fence(text):
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def build_body(p):
    parts = []
    if p["summary"]:
        parts.append(f"**摘要**：{p['summary']}")
    if p["source"] == "cloudwatch":
        fence = _code_fence(p["text"])
        parts.append(f"**日志片段**：\n{fence}\n{p['text']}\n{fence}")
    else:
        quoted = "\n".join(f"> {line}" for line in p["text"].splitlines()) or "> "
        parts.append(f"**原话**：\n{quoted}")
    reply = p["context"].get("reply") or {}
    sources = reply.get("sources") or []
    links = reply.get("links") or []
    if sources:
        lines = "\n".join(
            f"- {s.get('title', '')} <{s.get('xmlUrl', '')}>" for s in sources
        )
        parts.append(f"**回复所涉订阅源**：\n{lines}")
    if links:
        parts.append("**回复所涉链接**：\n" + "\n".join(f"- {link}" for link in links))
    parts.append(f"dedupe-key: {p['dedupe_key']}")
    meta = {
        "v": 1,
        "project": p["project"],
        "source": p["source"],
        "dedupe_key": p["dedupe_key"],
        "context": p["context"],
    }
    meta_json = (
        json.dumps(meta, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")
    )
    parts.append(f"<!-- curry-issue:v1 {meta_json} -->")
    return "\n\n".join(parts)


def create_issue(token, repo, p):
    title = f"[{p['project']}] {p['title']}".replace("\r", " ").replace("\n", " ")
    return _github(
        "POST",
        f"/repos/{repo}/issues",
        token,
        {
            "title": title,
            "body": build_body(p),
            "labels": [f"project:{p['project']}", f"source:{p['source']}"],
        },
    )


def _result(item, duplicate):
    return {
        "ok": True,
        "issue_number": item["number"],
        "issue_url": item["html_url"],
        "duplicate": duplicate,
    }


def lambda_handler(event, context=None):
    try:
        payload = validate(event)
    except InvalidPayload as e:
        return {"ok": False, "error": f"invalid payload: {e}"}
    repo = os.environ["ISSUE_REPO"]
    try:
        token = _token()
        existing = find_existing(token, repo, payload["dedupe_key"])
        if existing:
            return _result(existing, True)
        return _result(create_issue(token, repo, payload), False)
    except GitHubError as e:
        print(f"GitHub 错误: {e.status}")
        return {"ok": False, "error": f"github error {e.status}"}
    except Exception as e:
        print(f"内部错误: {type(e).__name__}")
        return {"ok": False, "error": "internal error"}
