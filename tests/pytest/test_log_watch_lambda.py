"""log-watch Lambda 测试（fake CloudWatch Logs 与 intake，无网络、无 AWS）"""

import base64
import gzip
import importlib.util
import io
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest

DEPLOY_DIR = Path(__file__).parent.parent.parent / "deploy" / "log-watch"

LOG_GROUP = "/ecs/ai-daily"
LOG_STREAM = "app/ai-daily/0123456789abcdef0123456789abcdef"
T0 = int(datetime(2026, 12, 14, 8, 0, 3, tzinfo=timezone.utc).timestamp() * 1000)

FETCH_FAILURE = [
    (-5000, "📡 开始抓取 412 个订阅源..."),
    (-3000, "⚠️ [score_batch] 2 个错误: timeout"),
    (0, "Traceback (most recent call last):"),
    (1, '  File "/app/src/main.py", line 510, in cmd_fetch'),
    (1, "    await run_fetch_job(config)"),
    (2, "RuntimeError: boom"),
    (3, "❌ Fetch 任务失败: boom"),
]


PUSH_FAILURE = [
    (-2000, "📨 开始推送..."),
    (0, "Traceback (most recent call last):"),
    (1, '  File "/app/src/main.py", line 520, in cmd_push'),
    (2, "ConnectionError: webhook rejected"),
    (3, "❌ Push 任务失败: webhook rejected"),
]

ENTRYPOINT_FAILURE = [(0, "❌ 拉取配置失败，终止本次任务")]


def _load():
    spec = importlib.util.spec_from_file_location("log_watch_handler", DEPLOY_DIR / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeLogs:
    """按真实 get_log_events 的语义：[startTime, endTime) 内的事件，取最新的 limit 条，按时间升序返回"""

    def __init__(self):
        self.events = []
        self.calls = []

    def get_log_events(self, **kwargs):
        self.calls.append(kwargs)
        picked = sorted(
            (e for e in self.events if kwargs["startTime"] <= e["timestamp"] < kwargs["endTime"]),
            key=lambda e: e["timestamp"],
        )
        return {"events": picked[-kwargs["limit"]:]}


class FakeLambda:
    def __init__(self):
        self.calls = []
        self.response = {
            "ok": True,
            "issue_number": 12,
            "issue_url": "https://github.com/owner/ai-daily/issues/12",
            "duplicate": False,
        }

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return {"StatusCode": 200, "Payload": io.BytesIO(json.dumps(self.response).encode())}


@pytest.fixture
def watch(monkeypatch):
    monkeypatch.setenv("PROJECT", "ai-daily")
    monkeypatch.setenv("INTAKE_FUNCTION_NAME", "ai-daily-create-github-issue")
    logs, lam = FakeLogs(), FakeLambda()
    monkeypatch.setattr(boto3, "client", lambda name, *a, **kw: {"logs": logs, "lambda": lam}[name])
    return SimpleNamespace(mod=_load(), logs=logs, lam=lam)


def _events(lines):
    return [
        {"id": str(1000 + i), "timestamp": T0 + offset, "message": message}
        for i, (offset, message) in enumerate(lines)
    ]


def _subscription_event(hits, log_stream=LOG_STREAM, message_type="DATA_MESSAGE"):
    payload = {
        "messageType": message_type,
        "owner": "123456789012",
        "logGroup": LOG_GROUP,
        "logStream": log_stream,
        "subscriptionFilters": ["ai-daily-log-watch"],
        "logEvents": hits,
    }
    data = base64.b64encode(gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8")))
    return {"awslogs": {"data": data.decode("ascii")}}


def _fail(watch, lines=FETCH_FAILURE, hit_markers=("Traceback", "❌")):
    """日志流里有 lines；订阅只把含失败标记的行推给 watcher"""
    stream = _events(lines)
    watch.logs.events = stream
    hits = [e for e in stream if any(m in e["message"] for m in hit_markers)]
    return watch.mod.lambda_handler(_subscription_event(hits))


def _sent(watch):
    assert len(watch.lam.calls) == 1
    return json.loads(watch.lam.calls[0]["Payload"])


def test_failure_batch_creates_one_cloudwatch_issue_with_the_surrounding_log(watch):
    _fail(watch)

    call = watch.lam.calls[0]
    assert call["FunctionName"] == "ai-daily-create-github-issue"
    assert call["InvocationType"] == "RequestResponse"
    payload = _sent(watch)
    assert (payload["v"], payload["project"], payload["source"]) == (1, "ai-daily", "cloudwatch")
    assert payload["summary"] == "❌ Fetch 任务失败: boom"
    assert payload["text"] == "\n".join(message for _, message in FETCH_FAILURE)


@pytest.mark.parametrize(
    "lines, title",
    [
        (FETCH_FAILURE, "[故障] fetch 任务失败: boom"),
        (PUSH_FAILURE, "[故障] push 任务失败: webhook rejected"),
        (ENTRYPOINT_FAILURE, "[故障] unknown 任务失败: 拉取配置失败，终止本次任务"),
        ([(0, "❌ Fetch 任务失败: " + "x" * 80)], "[故障] fetch 任务失败: " + "x" * 50),
    ],
    ids=["fetch", "push", "job-unknown", "trimmed-to-50"],
)
def test_title_names_the_job_and_trims_the_fingerprint_line(watch, lines, title):
    _fail(watch, lines)

    assert _sent(watch)["title"] == title


def test_window_is_anchored_on_the_earliest_hit_and_reported_in_context(watch):
    stream = _events(FETCH_FAILURE)
    watch.logs.events = stream
    hits = [e for e in stream if e["message"].startswith(("Traceback", "❌"))][::-1]

    watch.mod.lambda_handler(_subscription_event(hits))

    (query,) = watch.logs.calls
    assert query["logGroupName"] == LOG_GROUP
    assert query["logStreamName"] == LOG_STREAM
    assert (query["startTime"], query["endTime"], query["limit"]) == (T0 - 120_000, T0 + 15_000, 50)
    assert query["startFromHead"] is False  # 窗口里超过 50 行时要最新的，也就是靠近失败的那些
    assert _sent(watch)["context"] == {
        "job": "fetch",
        "log_group": LOG_GROUP,
        "log_stream": LOG_STREAM,
        "window_start": "2026-12-14T07:58:03Z",
        "window_end": "2026-12-14T08:00:18Z",
        "fingerprint": "9cf941b85e37",
    }


@pytest.mark.parametrize(
    "response",
    [
        {"ok": False, "error": "github error 502"},
        {"errorMessage": "Task timed out after 10.00 seconds", "errorType": "Sandbox.Timedout"},
    ],
    ids=["intake-ok-false", "intake-crashed"],
)
def test_intake_failure_fails_the_invocation_so_lambda_retries(watch, response):
    watch.lam.response = response

    with pytest.raises(RuntimeError, match="intake"):
        _fail(watch)


def test_success_returns_the_intake_result(watch):
    result = _fail(watch)

    assert result["issue_url"] == "https://github.com/owner/ai-daily/issues/12"


def test_project_comes_from_the_environment(watch, monkeypatch):
    monkeypatch.setenv("PROJECT", "ai-daily-test")

    _fail(watch)

    assert _sent(watch)["project"] == "ai-daily-test"


@pytest.mark.parametrize(
    "lines, summary",
    [
        (
            [
                (-1000, "📡 开始抓取 412 个订阅源..."),
                (0, "Traceback (most recent call last):"),
                (1, '  File "/app/src/config.py", line 9, in load'),
                (1, "    return json.load(f)"),
                (2, "ValueError: bad config"),
            ],
            "ValueError: bad config",
        ),
        (
            [
                (0, "Traceback (most recent call last):"),
                (1, '  File "/app/src/a.py", line 1, in f'),
                (1, "KeyError: 'x'"),
                (2, "During handling of the above exception, another exception occurred:"),
                (3, "Traceback (most recent call last):"),
                (3, '  File "/app/src/b.py", line 2, in g'),
                (4, "RuntimeError: wrapped"),
            ],
            "RuntimeError: wrapped",
        ),
        ([(0, "worker crashed, Traceback follows")], "worker crashed, Traceback follows"),
    ],
    ids=["exception-line", "chained-uses-last-traceback", "marker-mid-line"],
)
def test_without_a_failure_line_the_traceback_names_the_failure(watch, lines, summary):
    _fail(watch, lines)

    payload = _sent(watch)
    assert payload["summary"] == summary
    assert payload["title"] == f"[故障] unknown 任务失败: {summary}"


def test_control_messages_are_ignored(watch):
    result = watch.mod.lambda_handler(_subscription_event([], message_type="CONTROL_MESSAGE"))

    assert result is None
    assert watch.lam.calls == [] and watch.logs.calls == []


def test_empty_window_falls_back_to_the_lines_the_subscription_delivered(watch):
    watch.logs.events = []
    hits = _events([(0, "Traceback (most recent call last):"), (3, "❌ Fetch 任务失败: boom")])

    watch.mod.lambda_handler(_subscription_event(hits))

    payload = _sent(watch)
    assert payload["text"] == "Traceback (most recent call last):\n❌ Fetch 任务失败: boom"
    assert payload["summary"] == "❌ Fetch 任务失败: boom"


def test_text_keeps_the_tail_nearest_the_failure_within_the_intake_limit(watch):
    noise = [(-50_000 + i * 100, f"line {i:02d} " + "x" * 200) for i in range(49)]
    lines = noise + [(0, "Traceback (most recent call last):"), (3, "❌ Fetch 任务失败: boom")]

    _fail(watch, lines)

    text = _sent(watch)["text"]
    full = "\n".join(message for _, message in lines)
    assert len(text) <= 4000
    assert full.endswith(text)
    assert text.endswith("❌ Fetch 任务失败: boom")
    assert "line 00" not in text


def test_summary_and_title_stay_within_the_intake_limits(watch):
    _fail(watch, [(0, "❌ Fetch 任务失败: " + "y" * 500)])

    payload = _sent(watch)
    assert len(payload["summary"]) <= 300
    assert len(payload["title"]) <= 80


@pytest.fixture
def mod():
    return _load()


def test_fingerprint_is_the_first_12_hex_of_sha1_over_the_normalized_line(mod):
    # 期望值来自 shell 里 `printf '%s' '<规范化后的行>' | shasum`，不是用被测代码算的
    assert mod.fingerprint("❌ Fetch 任务失败: boom") == "9cf941b85e37"
    assert mod.fingerprint("RuntimeError: 502 items from https://x.example/a?b=1") == "3dcf30fc18ca"


@pytest.mark.parametrize(
    "a, b",
    [
        ("RuntimeError: 502 items", "RuntimeError: 9 items"),
        ("GET https://a.example/v1/items?id=1 failed", "GET http://b.example/other failed"),
        ("conn reset (0x7f3a9c1d2e)", "conn reset (0x1b2c3d4e5f)"),
        ("request deadbeef12345678 rejected", "request cafebabe87654321 rejected"),
        ("task 3f2504e0-4f89-11d3-9a0c-0305e82c3301 died", "task 9b2d8c11-0a5e-4d77-8f3e-5c1a7e2b4d90 died"),
        ("❌ Fetch 任务失败: timeout at 2026-12-14T08:00:03Z", "❌ Fetch 任务失败: timeout at 2026-12-15T19:45:10.123+08:00"),
        ("took 1234567 ms", "took 12345678 ms"),
        ("a   b\t c", "a b c"),
        ("x" * 120 + "tail A", "x" * 120 + "tail B"),
    ],
    ids=["digits", "urls", "0x-hex", "long-hex", "uuid", "iso-time", "long-number-is-not-hex", "whitespace", "cut-at-120"],
)
def test_fingerprint_ignores_noise_that_varies_between_occurrences(mod, a, b):
    assert mod.fingerprint(a) == mod.fingerprint(b)


@pytest.mark.parametrize(
    "a, b",
    [
        ("❌ Fetch 任务失败: boom", "❌ Fetch 任务失败: bang"),
        ("RuntimeError: boom", "ValueError: boom"),
    ],
)
def test_fingerprint_tells_different_errors_apart(mod, a, b):
    assert mod.fingerprint(a) != mod.fingerprint(b)


def _utc_ms(*args):
    return int(datetime(*args, tzinfo=timezone.utc).timestamp() * 1000)


def test_dedupe_key_is_job_fingerprint_and_utc_date(mod):
    key = mod.dedupe_key("fetch", "❌ Fetch 任务失败: boom", _utc_ms(2026, 12, 14, 23, 30))

    assert key == "fetch:9cf941b85e37:20261214"


def test_dedupe_key_repeats_within_a_utc_day_and_changes_with_the_day_or_the_job(mod):
    line = "❌ Fetch 任务失败: boom"
    key = mod.dedupe_key("fetch", line, _utc_ms(2026, 12, 14, 0, 0))

    assert mod.dedupe_key("fetch", line, _utc_ms(2026, 12, 14, 23, 59, 59)) == key
    assert mod.dedupe_key("fetch", line, _utc_ms(2026, 12, 15, 0, 0)) != key
    assert mod.dedupe_key("push", line, _utc_ms(2026, 12, 14, 0, 0)) != key


def test_payload_carries_the_dedupe_key_and_fingerprint_of_the_failure(watch):
    _fail(watch)

    payload = _sent(watch)
    assert payload["dedupe_key"] == "fetch:9cf941b85e37:20261214"
    assert payload["context"]["fingerprint"] == "9cf941b85e37"


# (id, 带 {} 的日志行, {} 处的凭证, 必须消失的部分, 必须保留的诊断文字)
REDACT_CASES = [
    ("discord-webhook", "POST {} returned 429", "https://discord.com/api/webhooks/1234567890/AbCdEfGhIjKlMnOpQrStUv-_xyz", "AbCdEfGhIjKlMnOpQrStUv-_xyz", "returned 429"),
    ("discordapp-webhook", "POST {} timed out", "https://discordapp.com/api/webhooks/1234567890/QWErty_ASDfgh-zxcvbn1", "QWErty_ASDfgh-zxcvbn1", "timed out"),
    ("feishu-webhook", "POST {} -> 400", "https://open.feishu.cn/open-apis/bot/v2/hook/3f2504e0-4f89-11d3-9a0c-0305e82c3301", "3f2504e0-4f89-11d3-9a0c-0305e82c3301", "-> 400"),
    ("url-access-token", "GET {} failed", "https://api.example.com/v1/items?page=2&access_token=abc123SECRET", "abc123SECRET", "failed"),
    ("url-api-key", "GET {} failed", "https://api.example.com/v1/items?api_key=ZZtop99", "ZZtop99", "failed"),
    ("url-signature", "GET {} failed", "https://s3.example.com/f?X-Amz-Signature=0a1b2c3d4e5f6a7b8c9d", "0a1b2c3d4e5f6a7b8c9d", "failed"),
    ("url-password", "GET {} rejected", "https://api.example.com/login?user=bob&password=hunter2", "hunter2", "rejected"),
    ("url-userinfo", "clone {} failed", "https://deploy:p4ssw0rdValue@git.example.com/repo.git", "p4ssw0rdValue", "failed"),
    ("bearer", "Authorization: {} rejected", "Bearer eyJhbGciOiJIUzI1NiJ9.e30.sig-Value_1", "eyJhbGciOiJIUzI1NiJ9", "rejected"),
    ("sk-key", "401 invalid api key {}", "sk-1234567890abcdefghijklmnop", "sk-1234567890abcdefghijklmnop", "401 invalid api key"),
    ("sk-ant-key", "401 invalid api key {}", "sk-ant-api03-AbCdEf_123456789-xyz", "sk-ant-api03-AbCdEf_123456789-xyz", "401 invalid api key"),
    ("akia", "credentials {} invalid", "AKIAIOSFODNN7EXAMPLE", "AKIAIOSFODNN7EXAMPLE", "invalid"),
    ("asia", "credentials {} invalid", "ASIAIOSFODNN7EXAMPLE", "ASIAIOSFODNN7EXAMPLE", "invalid"),
    ("account-id", "account {} is not authorized", "123456789012", "123456789012", "is not authorized"),
    # 断言只看账号 ID 规则碰不到的尾巴：整串 ARN 会被账号 ID 规则改掉，ARN 规则坏了也测不出来
    ("arn", "User: {} is not authorized", "arn:aws:sts::123456789012:assumed-role/ai-daily-task/session", "assumed-role/ai-daily-task/session", "is not authorized"),
    ("assign-token", "login failed {} end", "token=abc123XYZ", "abc123XYZ", "login failed"),
    ("assign-secret-colon", "{} end", "secret: s3cr3tValue", "s3cr3tValue", "end"),
    ("assign-json-password", '{"password": "{}", "user": "bob"}', "hunter2", "hunter2", '"user": "bob"'),
    ("assign-env-api-key", "{} missing", "DEEPSEEK_API_KEY=xyz789", "xyz789", "missing"),
    ("ip-10", "connect to {}:443 refused", "10.0.3.17", "10.0.3.17", "refused"),
    ("ip-172-16", "connect to {} refused", "172.16.5.4", "172.16.5.4", "refused"),
    ("ip-172-31", "connect to {} refused", "172.31.0.9", "172.31.0.9", "refused"),
    ("ip-192-168", "connect to {} refused", "192.168.1.20", "192.168.1.20", "refused"),
    ("ip-link-local", "GET http://{}/v2/credentials failed", "169.254.170.2", "169.254.170.2", "failed"),
    ("host-ec2-internal", "lookup {} failed", "ip-10-0-3-17.ec2.internal", "ip-10-0-3-17.ec2.internal", "failed"),
    ("host-internal", "lookup {} failed", "db.corp.internal", "db.corp.internal", "failed"),
    ("host-local", "lookup {} failed", "printer.local", "printer.local", "failed"),
]
# 凭证紧挨着别的字符（日志拼接、变量名前缀）时也必须被替换
GLUED = {"x-before": ("x", ""), "_-before": ("_", ""), "x-after": ("", "x"), "x-both": ("x", "x")}
# 主机名后面粘了字符就不再是 .internal / .local 了，所以主机名只测"前面粘"
GLUED_CASES = [
    pytest.param(*case[1:], glue, id=f"{case[0]}:{glue}")
    for case in REDACT_CASES
    for glue, (_, after) in GLUED.items()
    if not (after and case[0].startswith("host-"))
]


def _fill(template, token):
    return template.replace("{}", token)


@pytest.mark.parametrize(
    "template, token, secret, keep",
    [pytest.param(*case[1:], id=case[0]) for case in REDACT_CASES],
)
def test_redact_removes_secrets_and_keeps_the_surrounding_diagnosis(mod, template, token, secret, keep):
    redacted = mod.redact(_fill(template, token))

    assert secret not in redacted
    assert keep in redacted


@pytest.mark.parametrize("template, token, secret, keep, glue", GLUED_CASES)
def test_redact_still_removes_a_secret_glued_to_neighbouring_characters(mod, template, token, secret, keep, glue):
    before, after = GLUED[glue]
    redacted = mod.redact(_fill(template, before + token + after))

    assert secret not in redacted
    assert keep in redacted


@pytest.mark.parametrize(
    "line",
    [
        "⚠️ [score_batch] 2 个错误: timeout",
        "KeyError: 'title'",
        "GET https://example.com/feed.xml?page=2 -> 200",
        "GET https://example.com/search?keyword=ai -> 200",
        "max_tokens: 4096",
        "connect to 8.8.8.8:53 ok",
        "connect to 172.32.0.1 ok",
        "connect to 110.0.3.17 ok",
        "connect to 210.10.1.5 ok",
        "Starting task-definition-name now",
        "risk-management feed updated",
        'File "/app/src/main.py", line 510, in cmd_fetch',
        "Traceback (most recent call last):",
    ],
)
def test_redact_leaves_ordinary_log_lines_alone(mod, line):
    assert mod.redact(line) == line


def test_secrets_in_the_log_never_reach_any_outbound_field(watch):
    secrets = [
        "AbCdEfGhIjKlMnOpQrStUv-_xyz", "eyJhbGciOiJIUzI1NiJ9", "sk-1234567890abcdefghijklmnop",
        "AKIAIOSFODNN7EXAMPLE", "10.0.3.17", "ip-10-0-3-17.ec2.internal", "123456789012",
        "arn:aws:iam::123456789012:role/ai-daily-task", "abc123XYZ",
    ]
    lines = [
        (-4000, "POST https://discord.com/api/webhooks/1234567890/AbCdEfGhIjKlMnOpQrStUv-_xyz returned 429"),
        (-3000, "Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.e30.sigValue"),
        (-2000, "api key sk-1234567890abcdefghijklmnop rejected for AKIAIOSFODNN7EXAMPLE"),
        (-1000, "connect to 10.0.3.17:443 via ip-10-0-3-17.ec2.internal as arn:aws:iam::123456789012:role/ai-daily-task"),
        (0, "Traceback (most recent call last):"),
        (3, "❌ Fetch 任务失败: account 123456789012 denied for token=abc123XYZ"),
    ]

    _fail(watch, lines)

    payload = _sent(watch)
    outbound = json.dumps(payload, ensure_ascii=False)
    assert [s for s in secrets if s in outbound] == []
    assert "returned 429" in payload["text"]
    assert payload["summary"].startswith("❌ Fetch 任务失败: account")


def _load_intake():
    spec = importlib.util.spec_from_file_location(
        "issue_intake_handler", DEPLOY_DIR.parent / "issue-intake" / "handler.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "lines",
    [
        FETCH_FAILURE,
        [(-50_000 + i * 100, f"line {i:02d} " + "x" * 300) for i in range(60)]
        + [(0, "Traceback (most recent call last):"), (3, "❌ Fetch 任务失败: " + "y" * 600)],
    ],
    ids=["typical", "worst-case-sizes"],
)
def test_payload_is_accepted_by_the_real_intake_and_renders_as_a_log_snippet(watch, lines):
    intake = _load_intake()

    _fail(watch, lines)

    accepted = intake.validate(_sent(watch))
    body = intake.build_body(accepted)
    assert "**日志片段**" in body
    assert f"dedupe-key: {accepted['dedupe_key']}" in body.splitlines()
