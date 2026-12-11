"""pull_config 测试：把 Secrets Manager 的内容写成 config.json 与 .env"""

import json
import stat
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import pull_config  # noqa: E402


class TestParseEnvSecret:
    def test_renders_quoted_lines_in_order(self):
        text = pull_config.parse_env_secret(
            json.dumps({"DISCORD_BOT_TOKEN": "abc", "STATE_BUCKET": "b-1"})
        )
        assert text == 'DISCORD_BOT_TOKEN="abc"\nSTATE_BUCKET="b-1"\n'

    def test_quotes_and_backslashes_are_escaped(self):
        text = pull_config.parse_env_secret(json.dumps({"K": 'a"b\\c'}))
        assert text == 'K="a\\"b\\\\c"\n'

    @pytest.mark.parametrize(
        "secret",
        ["not json", "[]", "{}", '{"lower": "x"}', '{"1K": "x"}', '{"K": 1}', '{"K": "a\\nb"}'],
    )
    def test_invalid_secret_is_rejected(self, secret):
        with pytest.raises(ValueError):
            pull_config.parse_env_secret(secret)


class TestWritePrivateFile:
    def test_mode_is_600(self, tmp_path):
        path = tmp_path / ".env"
        pull_config.write_private_file(path, "A=1\n")
        assert path.read_text() == "A=1\n"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def test_existing_world_readable_file_becomes_private(self, tmp_path):
        path = tmp_path / ".env"
        path.write_text("old")
        path.chmod(0o644)
        pull_config.write_private_file(path, "new")
        assert path.read_text() == "new"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert [p.name for p in tmp_path.iterdir()] == [".env"]


class TestMain:
    def _patch(self, monkeypatch, secrets):
        monkeypatch.setattr(pull_config, "fetch_secret", lambda secret_id, region: secrets[secret_id])

    def test_writes_config_and_env(self, tmp_path, monkeypatch):
        self._patch(
            monkeypatch,
            {"cfg": '{"feedback": {"enabled": true}}', "env": '{"STATE_BUCKET": "b"}'},
        )
        code = pull_config.main(
            ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
        )
        assert code == 0
        assert json.loads((tmp_path / "config.json").read_text()) == {"feedback": {"enabled": True}}
        assert (tmp_path / ".env").read_text() == 'STATE_BUCKET="b"\n'
        for name in ("config.json", ".env"):
            assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600

    def test_non_object_config_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(monkeypatch, {"cfg": "[]", "env": '{"A": "1"}'})
        with pytest.raises(ValueError):
            pull_config.main(
                ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
            )
        assert list(tmp_path.iterdir()) == []

    def test_bad_env_secret_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(monkeypatch, {"cfg": "{}", "env": "not json"})
        with pytest.raises(ValueError):
            pull_config.main(
                ["--config-secret", "cfg", "--env-secret", "env", "--project-dir", str(tmp_path)]
            )
        assert list(tmp_path.iterdir()) == []
