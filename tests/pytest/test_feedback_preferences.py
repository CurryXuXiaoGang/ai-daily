"""偏好 schema、扫描与加载器测试"""

import json
from urllib.parse import urlparse

import pytest
from yarl import URL

from src.feedback.preferences import (
    MAX_PREFERENCES,
    MAX_RULES,
    PreferenceError,
    Preferences,
    load_preferences,
    scan_preferences,
    validate_item,
)
from tests.pytest.feedback_helpers import rule, write_preferences


def test_rule_is_normalised():
    item = validate_item(
        "rule", {"keywords": [" 具身智能 ", "robot"], "delta": 10, "note": " 感兴趣 "}
    )
    assert item == {
        "keywords": ["具身智能", "robot"],
        "delta": 10,
        "source": None,
        "note": "感兴趣",
    }


def test_rule_block_source_and_issue_reference():
    item = validate_item(
        "rule",
        {"keywords": ["a"], "delta": "block", "source": " InfoQ ", "source_issue": 12},
    )
    assert item["delta"] == "block"
    assert item["source"] == "InfoQ"
    assert item["source_issue"] == 12


@pytest.mark.parametrize(
    "bad",
    [
        {"delta": 10},
        {"keywords": [], "delta": 10},
        {"keywords": ["k"] * 11, "delta": 10},
        {"keywords": ["x" * 31], "delta": 10},
        {"keywords": [""], "delta": 10},
        {"keywords": [1], "delta": 10},
        {"keywords": ["a"], "delta": 7},
        {"keywords": ["a"], "delta": True},
        {"keywords": ["a"], "delta": "10"},
        {"keywords": ["a"], "delta": None},
        {"keywords": ["a"], "delta": 10, "source": "x" * 61},
        {"keywords": ["a"], "delta": 10, "note": "x" * 61},
        {"keywords": ["a"], "delta": 10, "extra": 1},
        {"keywords": ["a"], "delta": 10, "source_issue": 0},
        {"keywords": ["a"], "delta": 10, "source_issue": True},
        ["not", "an", "object"],
    ],
)
def test_invalid_rules_rejected(bad):
    with pytest.raises(PreferenceError):
        validate_item("rule", bad)


def test_pref_validation():
    assert validate_item("pref", {"text": " 偏工程落地 "}) == {"text": "偏工程落地"}
    for bad in ({"text": ""}, {"text": "x" * 201}, {}, {"text": 1}, {"text": "a", "k": 1}):
        with pytest.raises(PreferenceError):
            validate_item("pref", bad)


def test_source_add_defaults_category_and_checks_url():
    item = validate_item(
        "source_add", {"title": "Karpathy", "xmlUrl": "https://xcancel.com/karpathy/rss"}
    )
    assert item["category"] == "用户添加"
    for bad in (
        {"xmlUrl": "https://a.com/rss"},
        {"title": "t", "xmlUrl": "ftp://a.com/rss"},
        {"title": "t", "xmlUrl": "javascript:alert(1)"},
        {"title": "t", "xmlUrl": "https://" + "a" * 500 + ".com"},
        {"title": "t"},
    ):
        with pytest.raises(PreferenceError):
            validate_item("source_add", bad)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/rss",
        "http://10.0.0.5/feed",
        "http://172.16.0.1/rss",
        "http://192.168.1.1:8080/rss",
        "http://169.254.169.254/latest/meta-data/",
        "http://0.0.0.0/rss",
        "http://100.64.0.1/rss",
        "http://user@127.0.0.1/rss",
    ],
)
def test_source_add_rejects_local_and_private_ipv4(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost/rss",
        "http://LOCALHOST:8000/rss",
        "http://localhost./rss",
        "http://app.localhost/rss",
        "http://printer.local/rss",
        "http://metadata.internal/computeMetadata/v1/",
        "http://db.corp.INTERNAL./rss",
    ],
)
def test_source_add_rejects_local_hostnames(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "http://[::1]/rss",
        "http://[::]/rss",
        "http://[fd00::1]:8080/rss",
        "http://[fe80::1]/rss",
        "http://[fe80::1%25eth0]/rss",
        "http://[::ffff:10.0.0.1]/rss",
        "http://[::ffff:127.0.0.1]/rss",
        "http://[::ffff:a9fe:a9fe]/rss",
    ],
)
def test_source_add_rejects_local_and_private_ipv6(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "http://2130706433/rss",
        "http://0x7f000001/rss",
        "http://0x7f.1/rss",
        "http://127.1/rss",
        "http://169.254.43518/latest/meta-data/",
        "http://0177.0.0.1/rss",
        "http://010.0.0.1/rss",
    ],
)
def test_source_add_rejects_ambiguous_numeric_hosts(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "http://１２７.０.０.１/rss",
        "http://127。0。0。1/rss",
        "http://ⓛocalhost/rss",
        "http://127.0.0.1\\@evil.com/rss",
        "http://evil.com\\@127.0.0.1/rss",
        "http://127.0.0.1:80\\@xcancel.com/rss",
        "http://%31%32%37.0.0.1/xcancel.com",
        "http://user:pw@example.com/rss",
        "http://exa mple.com/rss",
    ],
)
def test_source_add_rejects_hosts_that_parsers_could_read_differently(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "http://:80/rss",
        "http://redis/rss",
        "http://metadata:8080/computeMetadata/v1/",
        "http://0/rss",
        "http://[::127.0.0.1]/rss",
        "http://[64:ff9b::7f00:1]/rss",
        "http://[2002:7f00:1::]/rss",
        "http://[2606:4700:4700::1111]/rss",
    ],
)
def test_source_add_rejects_hosts_without_a_dot_and_ipv6_literals(url):
    with pytest.raises(PreferenceError):
        validate_item("source_add", {"title": "t", "xmlUrl": url})


@pytest.mark.parametrize(
    "url",
    [
        "https://xcancel.com/karpathy/rss",
        "https://example.com./rss",
        "https://example.com/订阅.xml?next=%E8%AE%A2",
        "https://xn--fiq228c.cn/rss",
        "https://bad.cafe/rss",
        "https://123.example.com/rss",
        "https://1password.com/rss",
        "https://localhost.example.com/rss",
        "https://internal.example.com/rss",
        "https://mylocal.com/rss",
        "http://1.1.1.1/rss",
        "http://8.8.8.8:8080/feed",
        "https://rsshub.bestblogs.dev/youtube/channel/UCswG6FSbgZjbWtdf_hMLaow",
    ],
)
def test_source_add_still_accepts_public_hosts(url):
    assert validate_item("source_add", {"title": "t", "xmlUrl": url})["xmlUrl"] == url


@pytest.mark.parametrize(
    "url",
    [
        "https://xcancel.com/karpathy/rss",
        "http://8.8.8.8:8080/feed",
        "https://example.com/订阅.xml?next=%E8%AE%A2",
        "https://rsshub.bestblogs.dev/youtube/channel/UCswG6FSbgZjbWtdf_hMLaow",
    ],
)
def test_accepted_source_url_has_the_same_host_for_the_validator_and_aiohttp(url):
    validate_item("source_add", {"title": "t", "xmlUrl": url})
    assert urlparse(url).hostname == URL(url).host


@pytest.mark.parametrize("kind", ["source_add", "source_block"])
@pytest.mark.parametrize("url", ["http://[::1/rss", "http://[::g]/rss", "http://[/rss"])
def test_unparseable_url_is_a_preference_error_not_a_crash(kind, url):
    with pytest.raises(PreferenceError):
        validate_item(kind, {"title": "t", "xmlUrl": url})


def test_source_block_needs_only_url():
    item = validate_item("source_block", {"xmlUrl": "http://x.com/rss"})
    assert item == {"title": "", "xmlUrl": "http://x.com/rss"}


def test_source_block_may_name_a_local_address_because_it_is_never_fetched():
    item = validate_item("source_block", {"xmlUrl": "http://10.0.0.5/rss"})
    assert item["xmlUrl"] == "http://10.0.0.5/rss"


def test_missing_directory_is_empty(tmp_path):
    prefs = load_preferences(tmp_path / "nope")
    assert prefs == Preferences()
    assert prefs.data == {"sources_add": [], "sources_block": []}


def test_load_reads_every_kind_sorted_by_id(tmp_path):
    root = write_preferences(
        tmp_path,
        rules=[rule(["a"], 10)],
        prefs=[{"text": "偏好"}],
        add=[{"title": "S", "xmlUrl": "http://s.com/rss"}],
        block=[{"title": "B", "xmlUrl": "http://b.com/rss"}],
    )
    (tmp_path / "rules" / "r-aaa.json").write_text(
        json.dumps(rule(["z"], -5)), encoding="utf-8"
    )
    prefs = load_preferences(root)
    assert [r["id"] for r in prefs.score_rules] == ["r-aaa", "r-test-1"]
    assert prefs.preferences == [{"id": "p-test-1", "text": "偏好"}]
    assert prefs.sources_add[0]["xmlUrl"] == "http://s.com/rss"
    assert prefs.sources_block[0]["id"] == "b-test-1"
    assert prefs.data["sources_add"] == prefs.sources_add


def test_invalid_files_are_skipped_with_warning(tmp_path, capsys):
    root = write_preferences(tmp_path, rules=[rule(["ok"], 10)])
    (tmp_path / "rules" / "r-bad.json").write_text("{not json", encoding="utf-8")
    (tmp_path / "rules" / "r-worse.json").write_text(
        json.dumps({"keywords": [], "delta": 10}), encoding="utf-8"
    )
    prefs = load_preferences(root)
    assert [r["id"] for r in prefs.score_rules] == ["r-test-1"]
    out = capsys.readouterr().out
    assert "⚠️ 偏好文件问题:" in out and "r-bad.json" in out and "r-worse.json" in out


# 5000 位超过 Python 默认的 4300 位整数转换上限，10 万层嵌套超过默认递归深度
@pytest.mark.parametrize(
    "content",
    [
        '{"title": "t", "xmlUrl": "https://a.com/rss"}'.encode("utf-16"),
        b"\xff\xfe\x00",
        b'{"title": "t", "xmlUrl": "https://a.com/rss", "source_issue": ' + b"9" * 5000 + b"}",
        b"[" * 100000,
    ],
    ids=["utf16", "garbage-bytes", "huge-integer", "deep-nesting"],
)
def test_unreadable_files_are_skipped_with_warning(tmp_path, capsys, content):
    root = write_preferences(tmp_path, add=[{"title": "S", "xmlUrl": "http://s.com/rss"}])
    (tmp_path / "sources" / "add" / "s-bad.json").write_bytes(content)
    prefs = load_preferences(root)
    assert [s["id"] for s in prefs.sources_add] == ["s-test-1"]
    out = capsys.readouterr().out
    assert "⚠️ 偏好文件问题:" in out and "s-bad.json" in out


def test_warning_about_unencodable_content_does_not_crash_the_loader(tmp_path, capsys):
    root = write_preferences(tmp_path, rules=[rule(["ok"], 10)])
    (tmp_path / "rules" / "r-bad.json").write_bytes(
        b'{"keywords": ["a"], "delta": 10, "\\ud800bad": 1}'
    )
    prefs = load_preferences(root)
    assert [r["id"] for r in prefs.score_rules] == ["r-test-1"]
    assert "r-bad.json" in capsys.readouterr().out


def test_block_wins_over_add_for_same_url(tmp_path, capsys):
    root = write_preferences(
        tmp_path,
        add=[{"title": "S", "xmlUrl": "http://s.com/rss"}],
        block=[{"title": "S", "xmlUrl": "http://s.com/rss"}],
    )
    prefs = load_preferences(root)
    assert prefs.sources_add == []
    assert prefs.sources_block[0]["xmlUrl"] == "http://s.com/rss"
    assert "同时出现" in capsys.readouterr().out


def test_scan_reports_layout_problems(tmp_path):
    write_preferences(tmp_path, rules=[rule(["a"], 10)])
    (tmp_path / "README.md").write_text("ok", encoding="utf-8")
    (tmp_path / "rules" / ".gitkeep").write_text("", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("x", encoding="utf-8")
    (tmp_path / "misc").mkdir()
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "other").mkdir()
    (tmp_path / "rules" / "BAD.json").write_text("{}", encoding="utf-8")
    (tmp_path / "rules" / "r-readme.md").write_text("x", encoding="utf-8")
    (tmp_path / "rules" / "r-dir").mkdir()
    _, errors = scan_preferences(tmp_path)
    joined = "\n".join(errors)
    for needle in ("notes.txt", "misc", "sources/other", "BAD.json", "r-readme.md", "r-dir"):
        assert needle in joined
    assert "README.md" not in joined and ".gitkeep" not in joined


def test_scan_rejects_conflicting_urls_and_over_limit(tmp_path):
    write_preferences(
        tmp_path,
        rules=[rule(["a"], 5)] * (MAX_RULES + 1),
        prefs=[{"text": "p"}] * (MAX_PREFERENCES + 1),
        add=[{"title": "S", "xmlUrl": "http://s.com/rss"}],
        block=[{"xmlUrl": "http://s.com/rss"}],
    )
    _, errors = scan_preferences(tmp_path)
    joined = "\n".join(errors)
    assert "规则数量" in joined and "偏好数量" in joined and "同时出现" in joined
