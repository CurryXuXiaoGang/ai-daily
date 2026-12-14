"""issue-intake Lambda 测试（mock GitHub 与 Secrets Manager，无网络）"""

import importlib.util
import json
import re
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

DEPLOY_DIR = Path(__file__).parent.parent.parent / "deploy" / "issue-intake"


def _load():
    spec = importlib.util.spec_from_file_location("issue_intake_handler", DEPLOY_DIR / "handler.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def mod(monkeypatch):
    module = _load()
    monkeypatch.setenv("ISSUE_REPO", "owner/curry-issue")
    monkeypatch.setattr(module, "_token", lambda: "secret-token")
    return module


VALID = {
    "v": 1,
    "project": "ai-daily",
    "source": "discord",
    "dedupe_key": "ai-daily/discord/42",
    "title": "对具身智能加分",
    "summary": "用户对具身智能感兴趣",
    "text": "我对具身智能感兴趣\n再多推一点",
    "created_at": "2026-12-11T10:00:00+00:00",
    "context": {
        "discord_message_id": "42",
        "reply": {
            "sources": [{"title": "Feed2", "xmlUrl": "http://feed2.com/rss"}],
            "links": ["https://e.com/a"],
        },
    },
}


class FakeGitHub:
    def __init__(self, search_items=None, error=None):
        self.calls = []
        self.search_items = search_items or []
        self.error = error

    def __call__(self, method, path, token, body=None):
        assert token == "secret-token"
        self.calls.append((method, path, body))
        if self.error:
            raise self.error
        if path.startswith("/search/issues"):
            return {"items": self.search_items}
        if method == "POST" and path == "/repos/owner/curry-issue/issues":
            return {"number": 12, "html_url": "https://github.com/owner/curry-issue/issues/12"}
        raise AssertionError(f"unexpected call {method} {path}")


@pytest.mark.parametrize(
    "mutate",
    [
        lambda p: "not a dict",
        lambda p: {**p, "v": 2},
        lambda p: {**p, "project": "AI Daily"},
        lambda p: {k: v for k, v in p.items() if k != "source"},
        lambda p: {**p, "dedupe_key": 'a"b'},
        lambda p: {**p, "dedupe_key": ""},
        lambda p: {**p, "title": "  "},
        lambda p: {**p, "title": "t" * 81},
        lambda p: {**p, "summary": 5},
        lambda p: {**p, "text": "x" * 4001},
        lambda p: {**p, "context": []},
        lambda p: {**p, "context": {"blob": "x" * 9000}},
    ],
)
def test_invalid_payloads_are_rejected_without_touching_github(mod, monkeypatch, mutate):
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(mutate(VALID))
    assert result["ok"] is False and result["error"].startswith("invalid payload")
    assert github.calls == []


def test_creates_issue_after_searching_for_duplicates(mod, monkeypatch):
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(VALID)
    assert result == {
        "ok": True,
        "issue_number": 12,
        "issue_url": "https://github.com/owner/curry-issue/issues/12",
        "duplicate": False,
    }
    (search_method, search_path, _), (post_method, post_path, body) = github.calls
    assert search_method == "GET" and "dedupe-key" in search_path and "owner%2Fcurry-issue" in search_path
    assert post_method == "POST"
    assert body["title"] == "[ai-daily] 对具身智能加分"
    assert body["labels"] == ["project:ai-daily", "source:discord"]


def test_issue_body_layout_and_machine_readable_metadata(mod, monkeypatch):
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    mod.lambda_handler(VALID)
    body = github.calls[1][2]["body"]
    assert "**摘要**：用户对具身智能感兴趣" in body
    assert "> 我对具身智能感兴趣\n> 再多推一点" in body
    assert "- Feed2 <http://feed2.com/rss>" in body
    assert "- https://e.com/a" in body
    assert "\ndedupe-key: ai-daily/discord/42\n" in body
    match = re.search(r"<!-- curry-issue:v1 (.*) -->", body)
    meta = json.loads(match.group(1))
    assert meta["v"] == 1 and meta["project"] == "ai-daily" and meta["source"] == "discord"
    assert meta["dedupe_key"] == "ai-daily/discord/42"
    assert meta["context"]["reply"]["links"] == ["https://e.com/a"]


def _created_body(mod, monkeypatch, payload):
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(payload)
    assert result["ok"] is True
    return github.calls[1][2]["body"]


def test_discord_body_is_byte_identical_to_the_pre_cloudwatch_rendering(mod, monkeypatch):
    # 期望值是改动前 build_body 的真实输出（逐字节），不是用新代码算出来的
    assert _created_body(mod, monkeypatch, VALID) == (
        "**摘要**：用户对具身智能感兴趣\n\n"
        "**原话**：\n> 我对具身智能感兴趣\n> 再多推一点\n\n"
        "**回复所涉订阅源**：\n- Feed2 <http://feed2.com/rss>\n\n"
        "**回复所涉链接**：\n- https://e.com/a\n\n"
        "dedupe-key: ai-daily/discord/42\n\n"
        '<!-- curry-issue:v1 {"v": 1, "project": "ai-daily", "source": "discord", '
        '"dedupe_key": "ai-daily/discord/42", "context": {"discord_message_id": "42", '
        '"reply": {"sources": [{"title": "Feed2", "xmlUrl": "http://feed2.com/rss"}], '
        '"links": ["https://e.com/a"]}}} -->'
    )
    bare = {**VALID, "dedupe_key": "ai-daily/discord/43", "summary": "", "text": "只有原话", "context": {}}
    assert _created_body(mod, monkeypatch, bare) == (
        "**原话**：\n> 只有原话\n\n"
        "dedupe-key: ai-daily/discord/43\n\n"
        '<!-- curry-issue:v1 {"v": 1, "project": "ai-daily", "source": "discord", '
        '"dedupe_key": "ai-daily/discord/43", "context": {}} -->'
    )


CLOUDWATCH = {
    **VALID,
    "source": "cloudwatch",
    "dedupe_key": "fetch:0123456789ab:20261214",
    "title": "[故障] fetch 任务失败: boom",
    "summary": "❌ Fetch 任务失败: boom",
    "text": 'Traceback (most recent call last):\n  File "<module>", line 1\nRuntimeError: boom\n❌ Fetch 任务失败: boom',
    "context": {"job": "fetch", "log_group": "/ecs/ai-daily"},
}


def test_cloudwatch_body_renders_the_text_as_a_log_snippet_in_a_code_fence(mod, monkeypatch):
    assert _created_body(mod, monkeypatch, CLOUDWATCH) == (
        "**摘要**：❌ Fetch 任务失败: boom\n\n"
        "**日志片段**：\n"
        "```\n"
        'Traceback (most recent call last):\n  File "<module>", line 1\nRuntimeError: boom\n❌ Fetch 任务失败: boom\n'
        "```\n\n"
        "dedupe-key: fetch:0123456789ab:20261214\n\n"
        '<!-- curry-issue:v1 {"v": 1, "project": "ai-daily", "source": "cloudwatch", '
        '"dedupe_key": "fetch:0123456789ab:20261214", '
        '"context": {"job": "fetch", "log_group": "/ecs/ai-daily"}} -->'
    )


@pytest.mark.parametrize(
    "text, fence",
    [
        ("没有反引号", "```"),
        ("一个 ` 反引号", "```"),
        ("两个 `` 反引号", "```"),
        ("先 ``` 再继续", "````"),
        ("日志里自带围栏\n```python\nx = 1\n```", "````"),
        ("五个 ````` 连着", "``````"),
    ],
)
def test_cloudwatch_fence_is_longer_than_any_backtick_run_in_the_text(mod, monkeypatch, text, fence):
    body = _created_body(mod, monkeypatch, {**CLOUDWATCH, "text": text})
    assert f"**日志片段**：\n{fence}\n{text}\n{fence}\n\ndedupe-key: " in body


def test_metadata_comment_cannot_be_broken_out_of(mod, monkeypatch):
    payload = {
        **VALID,
        "context": {"reply": {"sources": [{"title": "evil --> <b>x</b>", "xmlUrl": "http://x/rss"}], "links": []}},
    }
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    mod.lambda_handler(payload)
    body = github.calls[1][2]["body"]
    last_line = body.splitlines()[-1]
    assert last_line.startswith("<!-- curry-issue:v1 ") and last_line.endswith(" -->")
    assert last_line.count("-->") == 1
    comment = re.search(r"<!-- curry-issue:v1 (.*) -->", last_line).group(1)
    assert "<" not in comment and ">" not in comment
    assert json.loads(comment)["context"]["reply"]["sources"][0]["title"] == "evil --> <b>x</b>"


def test_newlines_in_title_are_flattened(mod, monkeypatch):
    github = FakeGitHub()
    monkeypatch.setattr(mod, "_github", github)
    mod.lambda_handler({**VALID, "title": "a\nb"})
    assert github.calls[1][2]["title"] == "[ai-daily] a b"


def test_existing_issue_is_returned_as_duplicate(mod, monkeypatch):
    existing = {
        "number": 7,
        "html_url": "https://github.com/owner/curry-issue/issues/7",
        "body": "摘要\n\ndedupe-key: ai-daily/discord/42\n<!-- curry-issue:v1 {} -->",
    }
    github = FakeGitHub(search_items=[existing])
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(VALID)
    assert result == {"ok": True, "issue_number": 7, "issue_url": existing["html_url"], "duplicate": True}
    assert [c[0] for c in github.calls] == ["GET"]


def test_fuzzy_search_hit_inside_a_quote_is_not_a_duplicate(mod, monkeypatch):
    fuzzy = {"number": 9, "html_url": "u", "body": "> dedupe-key: ai-daily/discord/42\n别的内容"}
    github = FakeGitHub(search_items=[fuzzy])
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(VALID)
    assert result["duplicate"] is False and result["issue_number"] == 12


def test_github_errors_do_not_leak_the_token(mod, monkeypatch):
    github = FakeGitHub(error=mod.GitHubError(403, "Forbidden"))
    monkeypatch.setattr(mod, "_github", github)
    result = mod.lambda_handler(VALID)
    assert result == {"ok": False, "error": "github error 403"}
    assert "secret-token" not in json.dumps(result)


def test_unexpected_errors_become_internal_error(mod, monkeypatch):
    def boom():
        raise RuntimeError("secrets manager down")

    monkeypatch.setattr(mod, "_token", boom)
    assert mod.lambda_handler(VALID) == {"ok": False, "error": "internal error"}


def test_github_helper_sends_auth_header_and_maps_http_errors():
    module = _load()
    response = MagicMock()
    response.__enter__.return_value.read.return_value = b'{"number": 1}'
    with patch.object(module.urllib.request, "urlopen", return_value=response) as urlopen:
        assert module._github("GET", "/x", "tok") == {"number": 1}
    request = urlopen.call_args.args[0]
    assert request.get_header("Authorization") == "Bearer tok"
    assert request.full_url == "https://api.github.com/x"

    error = urllib.error.HTTPError("u", 401, "Unauthorized", {}, None)
    with patch.object(module.urllib.request, "urlopen", side_effect=error):
        with pytest.raises(module.GitHubError) as excinfo:
            module._github("GET", "/x", "tok")
    assert excinfo.value.status == 401


class _CfnLoader(yaml.SafeLoader):
    pass


_CfnLoader.add_multi_constructor("!", lambda loader, suffix, node: None)


def test_cloudformation_template_matches_the_handler():
    template = yaml.load((DEPLOY_DIR / "template.yaml").read_text(encoding="utf-8"), Loader=_CfnLoader)
    assert template["Transform"] == "AWS::Serverless-2016-10-31"
    assert set(template["Parameters"]) == {"FunctionName", "IssueRepo", "GitHubTokenSecretArn"}
    function = template["Resources"]["IntakeFunction"]
    assert function["Type"] == "AWS::Serverless::Function"
    props = function["Properties"]
    assert props["Handler"] == "handler.lambda_handler" and props["Runtime"] == "python3.12"
    assert props["Timeout"] == 10 and props["MemorySize"] == 128
    assert set(props["Environment"]["Variables"]) == {"ISSUE_REPO", "GITHUB_TOKEN_SECRET_ID"}
    statements = props["Policies"][0]["Statement"]
    assert [s["Action"] for s in statements] == ["secretsmanager:GetSecretValue"]
    assert "*" not in json.dumps(template)
    assert "FunctionArn" in template["Outputs"]
