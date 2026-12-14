"""测试 cmd_fetch / cmd_push 失败时输出 traceback 与 ❌ 行"""

import contextlib
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.main import cmd_fetch, cmd_push


class _Recorder:
    """记录写入内容，并把写入片段记录到共享的事件列表以保留跨流顺序"""

    def __init__(self, events):
        self.events = events
        self.chunks = []

    def write(self, text):
        self.events.append(text)
        self.chunks.append(text)
        return len(text)

    def flush(self):
        pass

    def getvalue(self):
        return "".join(self.chunks)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cmd, job_name, kind",
    [
        (cmd_fetch, "run_fetch_job", "Fetch"),
        (cmd_push, "run_push_job", "Push"),
    ],
)
async def test_failure_prints_traceback_then_error_line(
    cmd, job_name, kind, sample_config
):
    events = []
    stdout = _Recorder(events)
    stderr = _Recorder(events)
    message = f"{kind} boom"

    async def failing_job(_config):
        raise RuntimeError(message)

    with patch(f"src.main.{job_name}", new=failing_job):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = await cmd(sample_config)

    stderr_text = stderr.getvalue()
    stdout_text = stdout.getvalue()
    combined = "".join(events)
    expected_line = f"❌ {kind} 任务失败: {message}"

    assert exit_code == 1
    assert "Traceback (most recent call last):" in stderr_text
    assert "in failing_job" in stderr_text
    assert f"RuntimeError: {message}" in stderr_text
    assert stderr_text.rstrip().splitlines()[-1] == f"RuntimeError: {message}"
    assert stdout_text.rstrip().splitlines()[-1] == expected_line
    assert combined.rstrip().splitlines()[-1] == expected_line
    assert combined.index("Traceback (most recent call last):") < combined.index(
        expected_line
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cmd, job_name",
    [
        (cmd_fetch, "run_fetch_job"),
        (cmd_push, "run_push_job"),
    ],
)
async def test_success_path_unchanged(cmd, job_name, sample_config):
    events = []
    stdout = _Recorder(events)
    stderr = _Recorder(events)
    job = AsyncMock(return_value=None)

    with patch(f"src.main.{job_name}", new=job):
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = await cmd(sample_config)

    assert exit_code == 0
    job.assert_awaited_once_with(sample_config)
    assert stdout.getvalue() == ""
    assert stderr.getvalue() == ""
