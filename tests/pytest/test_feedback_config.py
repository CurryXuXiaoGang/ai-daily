"""feedback 配置校验测试"""

import pytest

from src.config import validate_feedback_config


def _cfg(**overrides):
    feedback = {
        "enabled": True,
        "channel_id": "123",
        "allowed_user_id": "456",
        "intake": {"function_name": "curry-issue-intake"},
    }
    feedback.update(overrides)
    return {"feedback": feedback}


def test_valid_config_returns_token_env_name(monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "t")
    assert validate_feedback_config(_cfg()) == "DISCORD_BOT_TOKEN"


def test_custom_token_env_name(monkeypatch):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    monkeypatch.setenv("MY_TOKEN", "t")
    assert validate_feedback_config(_cfg(apiKeyName="MY_TOKEN")) == "MY_TOKEN"


def test_disabled_is_rejected():
    with pytest.raises(ValueError, match="enabled"):
        validate_feedback_config(_cfg(enabled=False))


def test_missing_section_is_rejected():
    with pytest.raises(ValueError, match="enabled"):
        validate_feedback_config({})


@pytest.mark.parametrize("key", ["channel_id", "allowed_user_id"])
@pytest.mark.parametrize("value", ["", "abc", None])
def test_ids_must_be_numeric_strings(key, value, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "t")
    with pytest.raises(ValueError, match=key):
        validate_feedback_config(_cfg(**{key: value}))


def test_missing_token_env_is_rejected(monkeypatch):
    monkeypatch.delenv("DISCORD_BOT_TOKEN", raising=False)
    with pytest.raises(ValueError, match="DISCORD_BOT_TOKEN"):
        validate_feedback_config(_cfg())


@pytest.mark.parametrize("intake", [None, {}, {"function_name": ""}, {"function_name": "  "}, {"project": "ai-daily"}])
def test_intake_function_name_is_required(intake, monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "t")
    cfg = _cfg()
    if intake is None:
        del cfg["feedback"]["intake"]
    else:
        cfg["feedback"]["intake"] = intake
    with pytest.raises(ValueError, match="intake.function_name"):
        validate_feedback_config(cfg)
