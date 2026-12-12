"""Lightsail 周期同步脚本测试：用桩 runner，不跑真实 git / uv / systemctl"""

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import feedback_sync  # noqa: E402
from src import state_sync  # noqa: E402
from tests.pytest.s3_fake import FakeS3  # noqa: E402


class GitRunner:
    def __init__(self, heads, changed=(), pull_rc=0, sync_rc=0, second_rev_parse_rc=0, diff_rc=0):
        self.heads = list(heads)
        self.changed = list(changed)
        self.pull_rc = pull_rc
        self.sync_rc = sync_rc
        self.second_rev_parse_rc = second_rev_parse_rc
        self.diff_rc = diff_rc
        self.calls = []
        self._rev_parse_count = 0

    def __call__(self, cmd, **kwargs):
        self.calls.append(tuple(cmd))
        done = lambda rc=0, out="": subprocess.CompletedProcess(cmd, rc, stdout=out, stderr="boom")
        if cmd[:2] == ["git", "rev-parse"]:
            self._rev_parse_count += 1
            if self._rev_parse_count == 2:
                if self.second_rev_parse_rc != 0:
                    return done(self.second_rev_parse_rc)
            return done(0, self.heads.pop(0) + "\n")
        if cmd[:2] == ["git", "pull"]:
            return done(self.pull_rc)
        if cmd[:2] == ["git", "diff"]:
            return done(self.diff_rc, "\n".join(self.changed) + "\n")
        if cmd[-1] == "sync":
            return done(self.sync_rc)
        return done()


@pytest.mark.parametrize(
    "path",
    ["src/feedback/handler.py", "prompts/feedback_classify.md", "pyproject.toml", "requirements.txt", "uv.lock"],
)
def test_code_and_dependency_paths_need_restart(path):
    assert feedback_sync.needs_restart([path])


@pytest.mark.parametrize(
    "path",
    ["preferences/rules/r-1.json", "docs/plan.md", "tests/pytest/test_x.py", "scripts/feedback_sync.py", "deploy/fargate/template.yaml"],
)
def test_other_paths_do_not_need_restart(path):
    assert not feedback_sync.needs_restart([path])


def test_dependency_files_need_a_sync():
    assert feedback_sync.needs_dep_sync(["uv.lock"])
    assert not feedback_sync.needs_dep_sync(["src/a.py"])


def test_unchanged_head_does_nothing(tmp_path):
    runner = GitRunner(["a", "a"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert not (tmp_path / ".restart-needed").exists()
    assert not any(call[:2] == ("git", "diff") for call in runner.calls)


def test_code_change_marks_restart_without_dependency_sync(tmp_path):
    runner = GitRunner(["a", "b"], changed=["src/feedback/handler.py"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert (tmp_path / ".restart-needed").exists()
    assert not any(call[-1] == "sync" for call in runner.calls)


def test_dependency_change_runs_uv_sync_then_marks_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_BIN", "/x/uv")
    runner = GitRunner(["a", "b"], changed=["uv.lock"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert ("/x/uv", "sync") in runner.calls
    assert (tmp_path / ".restart-needed").exists()


def test_preferences_only_change_needs_no_restart(tmp_path):
    runner = GitRunner(["a", "b"], changed=["preferences/rules/r-1.json", "docs/plan.md"])
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 0
    assert not (tmp_path / ".restart-needed").exists()


def test_pull_failure_fails_and_does_not_mark_restart(tmp_path):
    runner = GitRunner(["a"], pull_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_uv_sync_failure_fails_and_does_not_mark_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("UV_BIN", "/x/uv")
    runner = GitRunner(["a", "b"], changed=["uv.lock"], sync_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_fetch_files_skipped_without_bucket(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STATE_BUCKET", raising=False)
    assert feedback_sync.sync_fetch_files(tmp_path) == 0
    assert "STATE_BUCKET" in capsys.readouterr().out


def test_fetch_files_downloads_only_fetch_json(tmp_path, monkeypatch):
    s3 = FakeS3({"news-data/fetch-a.json": b"[]", "news-data/push-a.md": b"p"})
    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
    assert feedback_sync.sync_fetch_files(tmp_path) == 0
    assert [p.name for p in (tmp_path / "news-data").iterdir()] == ["fetch-a.json"]


def test_fetch_files_failure_returns_one(tmp_path, monkeypatch):
    class Boom(FakeS3):
        def list_objects_v2(self, **kwargs):
            raise RuntimeError("down")

    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: Boom())
    assert feedback_sync.sync_fetch_files(tmp_path) == 1


def test_second_rev_parse_failure_returns_one_without_restart(tmp_path):
    runner = GitRunner(["a"], second_rev_parse_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_diff_failure_returns_one_without_restart(tmp_path):
    runner = GitRunner(["a", "b"], diff_rc=1)
    assert feedback_sync.sync_git(tmp_path, runner=runner) == 1
    assert not (tmp_path / ".restart-needed").exists()


def test_main_runs_both_steps_even_if_the_first_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(feedback_sync, "sync_fetch_files", lambda p: calls.append("fetch") or 1)
    monkeypatch.setattr(feedback_sync, "sync_git", lambda p: calls.append("git") or 0)
    assert feedback_sync.main() == 1
    assert calls == ["fetch", "git"]
