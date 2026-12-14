"""测试 cmd_fetch / cmd_push 失败时的输出：traceback 在 stderr，❌ 行在其后，返回码为 1"""

import io
import sys
from pathlib import Path
from unittest.mock import patch, AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import cmd_fetch, cmd_push

CASES = [
    pytest.param(cmd_fetch, "run_fetch_job", "❌ Fetch 任务失败", id="fetch"),
    pytest.param(cmd_push, "run_push_job", "❌ Push 任务失败", id="push"),
]


async def _boom(config):
    raise ValueError("kaboom")


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd, job, fail_line", CASES)
async def test_failure_prints_traceback_to_stderr(
    cmd, job, fail_line, sample_config, capsys
):
    with patch(f"src.main.{job}", new=_boom):
        rc = await cmd(sample_config)

    captured = capsys.readouterr()
    assert rc == 1
    assert "Traceback (most recent call last)" in captured.err
    assert "in _boom" in captured.err
    assert "ValueError: kaboom" in captured.err
    assert fail_line in captured.out


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd, job, fail_line", CASES)
async def test_failure_line_is_last_output_after_traceback(
    cmd, job, fail_line, sample_config, monkeypatch
):
    merged = io.StringIO()
    monkeypatch.setattr(sys, "stdout", merged)
    monkeypatch.setattr(sys, "stderr", merged)

    with patch(f"src.main.{job}", new=_boom):
        await cmd(sample_config)

    text = merged.getvalue()
    assert "Traceback (most recent call last)" in text
    assert text.index("Traceback (most recent call last)") < text.index(fail_line)
    assert text.splitlines()[-1].startswith(fail_line)


@pytest.mark.asyncio
@pytest.mark.parametrize("cmd, job, fail_line", CASES)
async def test_success_path_has_no_error_output(
    cmd, job, fail_line, sample_config, capsys
):
    with patch(f"src.main.{job}", new=AsyncMock(return_value=None)):
        rc = await cmd(sample_config)

    captured = capsys.readouterr()
    assert rc == 0
    assert captured.err == ""
    assert "❌" not in captured.out
