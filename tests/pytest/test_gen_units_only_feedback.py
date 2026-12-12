"""Lightsail 只装反馈服务：--only-feedback 的单元渲染测试"""

import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_units  # noqa: E402

UV = "/home/aidaily/.local/bin/uv"


def _render(tmp_path, monkeypatch, config):
    project = tmp_path / "proj"
    shutil.copytree(REPO_ROOT / "systemd", project / "systemd")
    (project / "config.json").write_text(json.dumps(config))
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "_gen_units",
            "--project-dir", str(project),
            "--user", "aidaily",
            "--group", "aidaily",
            "--uv-bin", UV,
            "--output-dir", str(out),
            "--only-feedback",
        ],
    )
    return _gen_units.main(), out


def test_renders_exactly_the_feedback_units(tmp_path, monkeypatch):
    code, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    assert code == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "dnews-feedback-sync.service",
        "dnews-feedback-sync.timer",
        "dnews-feedback.service",
        "journald-dnews.conf",
    ]


def test_does_not_require_fetch_or_push_schedule(tmp_path, monkeypatch):
    code, _ = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    assert code == 0


def test_feedback_service_restores_cursor_before_starting(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback.service").read_text()
    # 前缀 - 让 S3 暂时不可用时服务仍能启动
    assert f"ExecStartPre=-{UV} run --project" in text
    assert "python -m src.state_sync restore-cursor" in text
    assert "User=aidaily" in text and "{{" not in text


def test_feedback_service_stdout_is_unbuffered(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback.service").read_text()
    # 常驻进程输出到 journald 时 print 是块缓冲，不设这个变量就看不到机器人的日志
    assert "Environment=PYTHONUNBUFFERED=1" in text


def test_sync_service_runs_as_the_app_user_and_restarts_via_flag(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback-sync.service").read_text()
    assert "Type=oneshot" in text
    assert "User=aidaily" in text and "Group=aidaily" in text
    assert f"Environment=UV_BIN={UV}" in text
    assert "EnvironmentFile=" in text and "/.env" in text
    assert "python scripts/feedback_sync.py" in text
    # + 前缀让重启以 root 身份执行，不需要给 aidaily 配 sudo
    assert "ExecStartPost=+/bin/sh -c" in text
    assert ".restart-needed" in text and "systemctl restart dnews-feedback.service" in text
    assert "LogNamespace=dnews" in text and "{{" not in text


def test_sync_timer_fires_at_start_then_every_ten_minutes(tmp_path, monkeypatch):
    _, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": True}})
    text = (out / "dnews-feedback-sync.timer").read_text()
    assert "OnActiveSec=1s" in text
    assert "OnUnitActiveSec=10min" in text
    assert "Unit=dnews-feedback-sync.service" in text
    assert "WantedBy=timers.target" in text


def test_requires_feedback_to_be_enabled(tmp_path, monkeypatch):
    code, out = _render(tmp_path, monkeypatch, {"feedback": {"enabled": False}})
    assert code == 2
    assert not out.exists()
