"""pull_config 测试：从 S3 拉 config.json，从 common_secret 取 Discord bot token，写 config.json 与 .env"""

import json
import stat
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import pull_config  # noqa: E402


class TestRenderEnvDict:
    """render_env_dict(d) 把 dict 渲染成 KEY="value" 格式（取代旧的 parse_env_secret 文本解析）"""

    def test_renders_quoted_lines_in_order(self):
        text = pull_config.render_env_dict(
            {"DISCORD_BOT_TOKEN": "abc", "STATE_BUCKET": "b-1"}
        )
        assert text == 'DISCORD_BOT_TOKEN="abc"\nSTATE_BUCKET="b-1"\n'

    def test_quotes_and_backslashes_are_escaped(self):
        text = pull_config.render_env_dict({"K": 'a"b\\c'})
        assert text == 'K="a\\"b\\\\c"\n'

    @pytest.mark.parametrize(
        "data",
        [
            {"lower": "x"},
            {"1K": "x"},
            {"K": 1},
            {"K": "a\nb"},
        ],
    )
    def test_invalid_dict_is_rejected(self, data):
        with pytest.raises(ValueError):
            pull_config.render_env_dict(data)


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
    def _patch(self, monkeypatch, *, secret_data, config_text, bucket=None):
        """patch fetch_secret and fetch_s3_text and account_id."""
        monkeypatch.setattr(
            pull_config, "fetch_secret", lambda secret_id, region: json.dumps(secret_data)
        )
        monkeypatch.setattr(
            pull_config, "fetch_s3_text", lambda bkt, key, region: config_text
        )
        if bucket is None:
            monkeypatch.setattr(pull_config, "account_id", lambda region: "123456789012")

    def test_writes_config_and_env(self, tmp_path, monkeypatch):
        self._patch(
            monkeypatch,
            secret_data={"aidaily_discord_bot_token": "tok123"},
            config_text='{"feeds": []}',
            bucket="ai-daily-123456789012-ap-southeast-1",
        )
        code = pull_config.main(
            [
                "--secret-id", "common_secret",
                "--project-dir", str(tmp_path),
                "--region", "ap-southeast-1",
                "--bucket", "ai-daily-123456789012-ap-southeast-1",
            ]
        )
        assert code == 0
        assert json.loads((tmp_path / "config.json").read_text()) == {"feeds": []}
        env_text = (tmp_path / ".env").read_text()
        assert 'DISCORD_BOT_TOKEN="tok123"' in env_text
        assert 'STATE_BUCKET="ai-daily-123456789012-ap-southeast-1"' in env_text
        assert 'AWS_DEFAULT_REGION="ap-southeast-1"' in env_text
        for name in ("config.json", ".env"):
            assert stat.S_IMODE((tmp_path / name).stat().st_mode) == 0o600

    def test_missing_bot_token_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(
            monkeypatch,
            secret_data={"some_other_key": "value"},
            config_text='{"feeds": []}',
            bucket="b",
        )
        with pytest.raises((RuntimeError, KeyError, ValueError)):
            pull_config.main(
                [
                    "--secret-id", "common_secret",
                    "--project-dir", str(tmp_path),
                    "--region", "ap-southeast-1",
                    "--bucket", "b",
                ]
            )
        assert list(tmp_path.iterdir()) == []

    def test_non_object_config_writes_nothing(self, tmp_path, monkeypatch):
        self._patch(
            monkeypatch,
            secret_data={"aidaily_discord_bot_token": "tok"},
            config_text="[1, 2, 3]",
            bucket="b",
        )
        with pytest.raises((RuntimeError, ValueError)):
            pull_config.main(
                [
                    "--secret-id", "common_secret",
                    "--project-dir", str(tmp_path),
                    "--region", "ap-southeast-1",
                    "--bucket", "b",
                ]
            )
        assert list(tmp_path.iterdir()) == []

    def test_bucket_calculated_from_account_and_region(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            pull_config, "fetch_secret", lambda secret_id, region: json.dumps({"aidaily_discord_bot_token": "t"})
        )
        captured = {}
        def fake_fetch_s3(bkt, key, region):
            captured["bucket"] = bkt
            return '{}'
        monkeypatch.setattr(pull_config, "fetch_s3_text", fake_fetch_s3)
        monkeypatch.setattr(pull_config, "account_id", lambda region: "111222333444")
        pull_config.main(
            [
                "--secret-id", "common_secret",
                "--project-dir", str(tmp_path),
                "--region", "us-east-1",
            ]
        )
        assert captured["bucket"] == "ai-daily-111222333444-us-east-1"

    def test_missing_region_without_bucket_raises(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            pull_config, "fetch_secret", lambda secret_id, region: json.dumps({"aidaily_discord_bot_token": "t"})
        )
        monkeypatch.setattr(pull_config, "fetch_s3_text", lambda bkt, key, region: "{}")
        with pytest.raises(SystemExit):
            pull_config.main(
                [
                    "--secret-id", "common_secret",
                    "--project-dir", str(tmp_path),
                    # no --region, no --bucket
                ]
            )
