"""feedback 常驻服务单元渲染测试"""

import json
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import _gen_units  # noqa: E402


def _render(tmp_path, monkeypatch, feedback):
    project = tmp_path / "proj"
    shutil.copytree(REPO_ROOT / "systemd", project / "systemd")
    config = {
        "schedule": {
            "fetch_interval_minutes": 30,
            "push_cron": ["0 8 * * *"],
            "timezone_hours": 8,
        }
    }
    if feedback is not None:
        config["feedback"] = feedback
    (project / "config.json").write_text(json.dumps(config))
    out = tmp_path / "out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "_gen_units",
            "--project-dir", str(project),
            "--user", "u",
            "--group", "g",
            "--uv-bin", "/usr/bin/uv",
            "--output-dir", str(out),
        ],
    )
    assert _gen_units.main() == 0
    return out


def test_feedback_service_rendered_when_enabled(tmp_path, monkeypatch):
    out = _render(tmp_path, monkeypatch, {"enabled": True})
    text = (out / "dnews-feedback.service").read_text()
    assert "python -m src.main feedback" in text
    assert "Restart=always" in text
    assert "User=u" in text and "Group=g" in text
    assert "EnvironmentFile=" in text and "/.env" in text
    assert "LogNamespace=dnews" in text
    assert "WantedBy=multi-user.target" in text
    assert "{{" not in text


def test_feedback_service_absent_when_disabled_or_missing(tmp_path, monkeypatch):
    assert not (_render(tmp_path / "a", monkeypatch, {"enabled": False}) / "dnews-feedback.service").exists()
    assert not (_render(tmp_path / "b", monkeypatch, None) / "dnews-feedback.service").exists()
