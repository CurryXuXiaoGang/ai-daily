"""AWS Lambda：监控 /ecs/ai-daily 的失败日志，整理上下文后调用 issue-intake 建故障 issue。

由 CloudWatch Logs 订阅过滤器异步触发，event 是 gzip + base64 的订阅事件。
"""

import base64
import gzip
import hashlib
import json
import os
import re
from datetime import datetime, timezone

import boto3

WINDOW_BEFORE_MS = 120_000
WINDOW_AFTER_MS = 15_000
MAX_LINES = 50
MAX_TEXT = 4000
MAX_SUMMARY = 300
TITLE_DETAIL_CHARS = 50
PREFIX_RE = re.compile(r"^❌\s*(?:(?:Fetch|Push) 任务失败[:：]\s*)?")

FINGERPRINT_CHARS = 120
URL_RE = re.compile(r"https?://\S+")
UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
# 纯数字的长串是数字不是哈希，所以 8 位以上的十六进制串要求至少含一个字母
HEX_RE = re.compile(r"\b0x[0-9a-f]+\b|\b(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", re.I)
ISO_TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?")
NUMBER_RE = re.compile(r"\d+")

WEBHOOK_URL_RE = re.compile(
    r"https?://(?:[\w-]+\.)?discord(?:app)?\.com/api(?:/v\d+)?/webhooks/"
    r"|https?://open\.(?:feishu\.cn|larksuite\.com)/open-apis/bot/",
    re.I,
)
USERINFO_RE = re.compile(r"https?://[^/?#\s]*@", re.I)
SENSITIVE_QUERY_RE = re.compile(
    r"[?&;](?:[\w.%-]*(?:token|key|secret|signature|password|passwd|pwd|credential)s?|sig|auth)=", re.I
)
# 凭证本体不用 \b 锚定：它紧挨着别的字符（日志拼接、变量名前缀）时也要替换，宁可多替换
ARN_RE = re.compile(r"arn:aws[\w-]*:[^\s\"'<>,;]+")
BEARER_RE = re.compile(r"Bearer\s+[\w.~+/=-]+", re.I)
# 本体至少 20 位（真实的 sk- 密钥都在 32 位以上），没有 \b 也不会误伤 task-definition-name 这类词
SK_KEY_RE = re.compile(r"sk-[\w-]{20,}")
AWS_ACCESS_KEY_RE = re.compile(r"(?:AKIA|ASIA)[0-9A-Z]{16}")
# token=…、secret: …、"password": "…"；名字必须以这些词结尾，所以 max_tokens: 4096 不受影响
ASSIGNMENT_RE = re.compile(
    r"""(\b[\w-]*(?:token|secret|password|passwd|api[_-]?key|access[_-]?key)["']?[ \t]*[:=][ \t]*["']?)([^\s"',;&}]+)""",
    re.I,
)
ACCOUNT_ID_RE = re.compile(r"(?<!\d)\d{12}(?!\d)")
# 10/8、172.16/12、192.168/16，以及 ECS 任务元数据所在的 169.254/16；边界只看数字，所以 110.0.3.17 不会被当成 10.0.3.17
PRIVATE_IP_RE = re.compile(
    r"(?<![\d.])(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|169\.254(?:\.\d{1,3}){2})(?!\d)"
)
INTERNAL_HOST_RE = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.(?:internal|local)\b")


def _decode(event):
    return json.loads(gzip.decompress(base64.b64decode(event["awslogs"]["data"])))


def fingerprint(line):
    """同类错误（仅数字、URL、哈希、时间不同）得到同一个 12 位十六进制指纹"""
    line = URL_RE.sub("<url>", line)
    line = UUID_RE.sub("<uuid>", line)
    line = HEX_RE.sub("<hex>", line)
    line = ISO_TIME_RE.sub("<time>", line)
    line = NUMBER_RE.sub("<n>", line)
    line = " ".join(line.split())[:FINGERPRINT_CHARS]
    return hashlib.sha1(line.encode("utf-8")).hexdigest()[:12]


def dedupe_key(job, line, timestamp_ms):
    """key 带 UTC 日期：intake 的去重不限定 open，不带日期会让修好后的复发被永久吞掉"""
    day = datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).strftime("%Y%m%d")
    return f"{job}:{fingerprint(line)}:{day}"


def _iso(timestamp_ms):
    return datetime.fromtimestamp(timestamp_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact_url(match):
    url = match.group(0)
    if WEBHOOK_URL_RE.match(url):
        return "[webhook-url]"
    if USERINFO_RE.match(url) or SENSITIVE_QUERY_RE.search(url):
        return "[url-with-credentials]"
    return url


def redact(text):
    """仓库公开，issue 人人可见：日志进入 issue 之前把凭证、账号与内部地址替换成占位符"""
    text = URL_RE.sub(_redact_url, text)
    text = ARN_RE.sub("[arn]", text)
    text = BEARER_RE.sub("Bearer [redacted]", text)
    text = SK_KEY_RE.sub("[api-key]", text)
    text = AWS_ACCESS_KEY_RE.sub("[aws-access-key]", text)
    text = ASSIGNMENT_RE.sub(r"\1[redacted]", text)
    text = ACCOUNT_ID_RE.sub("[account-id]", text)
    text = PRIVATE_IP_RE.sub("[private-ip]", text)
    return INTERNAL_HOST_RE.sub("[internal-host]", text)


def _fingerprint_line(lines):
    """最先出现的 ❌ 行；没有就取最后一个 traceback 的异常行，再不行取最后一行"""
    for line in lines:
        if "❌" in line:
            return line
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("Traceback"):
            for line in lines[i + 1:]:
                if not line.startswith((" ", "\t")):
                    return line
            break
    return lines[-1]


def _job(lines):
    for line in lines:
        if "Fetch 任务失败" in line:
            return "fetch"
        if "Push 任务失败" in line:
            return "push"
    return "unknown"


def lambda_handler(event, context=None):
    batch = _decode(event)
    if batch["messageType"] != "DATA_MESSAGE":
        return None
    first_hit = min(e["timestamp"] for e in batch["logEvents"])
    window_start = first_hit - WINDOW_BEFORE_MS
    window_end = first_hit + WINDOW_AFTER_MS
    window = boto3.client("logs").get_log_events(
        logGroupName=batch["logGroup"],
        logStreamName=batch["logStream"],
        startTime=window_start,
        endTime=window_end,
        limit=MAX_LINES,
        startFromHead=False,
    )["events"]
    lines = [e["message"] for e in window or batch["logEvents"]]
    job = _job(lines)
    fingerprint_line = redact(_fingerprint_line(lines))
    detail = PREFIX_RE.sub("", fingerprint_line)[:TITLE_DETAIL_CHARS]
    payload = {
        "v": 1,
        "project": os.environ["PROJECT"],
        "source": "cloudwatch",
        "dedupe_key": dedupe_key(job, fingerprint_line, first_hit),
        "title": f"[故障] {job} 任务失败: {detail}",
        "summary": fingerprint_line[:MAX_SUMMARY],
        "text": redact("\n".join(lines))[-MAX_TEXT:],
        "context": {
            "job": job,
            "log_group": batch["logGroup"],
            "log_stream": batch["logStream"],
            "window_start": _iso(window_start),
            "window_end": _iso(window_end),
            "fingerprint": fingerprint(fingerprint_line),
        },
    }
    response = boto3.client("lambda").invoke(
        FunctionName=os.environ["INTAKE_FUNCTION_NAME"],
        InvocationType="RequestResponse",
        Payload=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    result = json.loads(response["Payload"].read())
    if result.get("ok") is not True:
        raise RuntimeError(f"intake 建 issue 失败: {result}")
    return result
