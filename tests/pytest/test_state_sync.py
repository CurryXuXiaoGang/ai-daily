"""S3 状态同步测试：全部用内存桩，无网络、无真实 AWS"""

import json
import stat

import pytest

from src import state_sync
from tests.pytest.s3_fake import FakeS3

BUCKET = "bkt"
CURSOR = "feedback/cursor.json"
CONFIG_KEY = "config/config.json"


class TestStateBucket:
    def test_unset_is_none(self, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        assert state_sync.state_bucket() is None

    def test_blank_is_none(self, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", "   ")
        assert state_sync.state_bucket() is None

    def test_value_is_stripped(self, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", " my-bucket ")
        assert state_sync.state_bucket() == "my-bucket"


class TestIsFetchFile:
    def test_matches_only_fetch_json(self):
        assert state_sync.is_fetch_file("fetch-2026-12-10.json")
        assert not state_sync.is_fetch_file("push-2026-12-10.md")
        assert not state_sync.is_fetch_file("fetch-2026-12-10.json.tmp")


class TestPull:
    def test_downloads_missing_files(self, tmp_path):
        s3 = FakeS3({"news-data/fetch-a.json": b"[1]", "news-data/push-a.md": b"x"})
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 2
        assert (tmp_path / "fetch-a.json").read_bytes() == b"[1]"
        assert (tmp_path / "push-a.md").read_bytes() == b"x"

    def test_creates_target_directory(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1"})
        target = tmp_path / "deep" / "news-data"
        state_sync.pull(BUCKET, "news-data/", target, client=s3)
        assert (target / "a.json").read_bytes() == b"1"

    def test_skips_identical_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"same"})
        (tmp_path / "a.json").write_bytes(b"same")
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 0
        assert s3.get_calls == []

    def test_overwrites_changed_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"remote"})
        (tmp_path / "a.json").write_bytes(b"local")
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert (tmp_path / "a.json").read_bytes() == b"remote"

    def test_never_deletes_local_files(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1"})
        (tmp_path / "local-only.md").write_bytes(b"keep")
        state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3)
        assert (tmp_path / "local-only.md").read_bytes() == b"keep"

    def test_ignores_nested_keys_and_folder_marker(self, tmp_path):
        s3 = FakeS3(
            {
                "news-data/": b"",
                "news-data/sub/x.json": b"1",
                "news-data/ok.json": b"2",
            }
        )
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert sorted(p.name for p in tmp_path.iterdir()) == ["ok.json"]

    def test_only_filter(self, tmp_path):
        s3 = FakeS3({"news-data/fetch-a.json": b"1", "news-data/push-a.md": b"2"})
        count = state_sync.pull(
            BUCKET, "news-data/", tmp_path, client=s3, only=state_sync.is_fetch_file
        )
        assert count == 1
        assert [p.name for p in tmp_path.iterdir()] == ["fetch-a.json"]

    def test_paginates(self, tmp_path):
        s3 = FakeS3({f"news-data/f{i}.json": str(i).encode() for i in range(5)})
        assert state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3) == 5


class TestPush:
    def test_uploads_new_and_changed_files_only(self, tmp_path):
        s3 = FakeS3({"news-data/same.json": b"s", "news-data/old.json": b"old"})
        (tmp_path / "same.json").write_bytes(b"s")
        (tmp_path / "old.json").write_bytes(b"new")
        (tmp_path / "fresh.md").write_bytes(b"f")
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 2
        assert sorted(s3.put_calls) == ["news-data/fresh.md", "news-data/old.json"]
        assert s3.objects["news-data/old.json"] == b"new"

    def test_ignores_tmp_files_and_directories(self, tmp_path):
        s3 = FakeS3()
        (tmp_path / "a.json.tmp").write_bytes(b"partial")
        (tmp_path / "sub").mkdir()
        (tmp_path / "ok.json").write_bytes(b"1")
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 1
        assert s3.put_calls == ["news-data/ok.json"]

    def test_never_deletes_remote_objects(self, tmp_path):
        s3 = FakeS3({"news-data/remote-only.json": b"keep"})
        (tmp_path / "a.json").write_bytes(b"1")
        state_sync.push(BUCKET, "news-data/", tmp_path, client=s3)
        assert s3.objects["news-data/remote-only.json"] == b"keep"

    def test_missing_directory_uploads_nothing(self, tmp_path):
        s3 = FakeS3()
        assert state_sync.push(BUCKET, "news-data/", tmp_path / "nope", client=s3) == 0

    def test_pull_then_push_uploads_nothing(self, tmp_path):
        s3 = FakeS3({"news-data/a.json": b"1", "news-data/b.md": b"2"})
        state_sync.pull(BUCKET, "news-data/", tmp_path, client=s3)
        assert state_sync.push(BUCKET, "news-data/", tmp_path, client=s3) == 0
        assert s3.put_calls == []


class TestCursor:
    def test_upload_is_noop_without_bucket(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        path = tmp_path / "c.json"
        path.write_text("{}")
        s3 = FakeS3()
        state_sync.upload_cursor(path, client=s3)
        assert s3.put_calls == []

    def test_upload_puts_file_content(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        path = tmp_path / "c.json"
        path.write_bytes(b'{"last_msg_id": "5"}')
        s3 = FakeS3()
        state_sync.upload_cursor(path, client=s3)
        assert s3.objects[CURSOR] == b'{"last_msg_id": "5"}'

    def test_restore_writes_when_local_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CURSOR: b'{"last_msg_id": "9"}'})
        path = tmp_path / "sub" / "c.json"
        assert state_sync.restore_cursor(path, client=s3) is True
        assert path.read_bytes() == b'{"last_msg_id": "9"}'

    def test_restore_keeps_existing_local_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CURSOR: b"remote"})
        path = tmp_path / "c.json"
        path.write_bytes(b"local")
        assert state_sync.restore_cursor(path, client=s3) is False
        assert path.read_bytes() == b"local"
        assert s3.get_calls == []

    def test_restore_returns_false_when_remote_missing(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        path = tmp_path / "c.json"
        assert state_sync.restore_cursor(path, client=FakeS3()) is False
        assert not path.exists()

    def test_restore_is_noop_without_bucket(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        s3 = FakeS3({CURSOR: b"x"})
        assert state_sync.restore_cursor(tmp_path / "c.json", client=s3) is False
        assert s3.get_calls == []


class TestFetchConfig:
    def test_success_writes_file_with_600_permissions(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CONFIG_KEY: b'{"feeds": []}'})
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        dest = tmp_path / "config.json"
        assert state_sync.fetch_config(str(dest), client=s3) is True
        assert dest.read_text() == '{"feeds": []}'
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600

    def test_missing_object_raises_runtime_error_and_no_file(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3()
        dest = tmp_path / "config.json"
        with pytest.raises(RuntimeError, match="config/config.json"):
            state_sync.fetch_config(str(dest), client=s3)
        assert not dest.exists()

    def test_non_object_json_raises_runtime_error(self, tmp_path, monkeypatch):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        s3 = FakeS3({CONFIG_KEY: b"[1, 2, 3]"})
        dest = tmp_path / "config.json"
        with pytest.raises(RuntimeError):
            state_sync.fetch_config(str(dest), client=s3)
        assert not dest.exists()

    def test_no_bucket_returns_false_without_touching_s3(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        s3 = FakeS3({CONFIG_KEY: b"{}"})
        dest = tmp_path / "config.json"
        assert state_sync.fetch_config(str(dest), client=s3) is False
        assert not dest.exists()
        assert s3.get_calls == []

    def test_no_bucket_does_not_create_client(self, tmp_path, monkeypatch):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端"))
        assert state_sync.fetch_config(str(tmp_path / "config.json")) is False


class TestFetchConfigCli:
    def test_success(self, tmp_path, monkeypatch, capsys):
        s3 = FakeS3({CONFIG_KEY: b'{"feeds": []}'})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["fetch-config", "--out", str(tmp_path / "config.json")]) == 0

    def test_failure_returns_one_and_reports_on_stderr(self, tmp_path, monkeypatch, capsys):
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: FakeS3())
        assert state_sync.main(["fetch-config", "--out", str(tmp_path / "config.json")]) == 1
        assert capsys.readouterr().err != ""

    def test_no_bucket_skips_without_touching_aws(self, tmp_path, monkeypatch, capsys):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端"))
        assert state_sync.main(["fetch-config", "--out", str(tmp_path / "config.json")]) == 0
        assert "STATE_BUCKET" in capsys.readouterr().out


class TestCli:
    def test_unset_bucket_skips_without_touching_aws(self, monkeypatch, capsys):
        monkeypatch.delenv("STATE_BUCKET", raising=False)
        monkeypatch.setattr(
            state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端")
        )
        assert state_sync.main(["pull"]) == 0
        assert "STATE_BUCKET" in capsys.readouterr().out

    def test_pull_then_push(self, tmp_path, monkeypatch):
        s3 = FakeS3({"news-data/fetch-2026-12-10.json": b"[]", "news-data/push-x.md": b"p"})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["pull", "--dir", str(tmp_path)]) == 0
        assert (tmp_path / "push-x.md").read_bytes() == b"p"
        (tmp_path / "notify-1.md").write_text("n")
        assert state_sync.main(["push", "--dir", str(tmp_path)]) == 0
        assert s3.objects["news-data/notify-1.md"] == b"n"

    def test_only_fetch_flag(self, tmp_path, monkeypatch):
        s3 = FakeS3({"news-data/fetch-a.json": b"1", "news-data/push-a.md": b"2"})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["pull", "--dir", str(tmp_path), "--only-fetch"]) == 0
        assert [p.name for p in tmp_path.iterdir()] == ["fetch-a.json"]

    def test_failure_returns_one_and_reports_on_stderr(self, tmp_path, monkeypatch, capsys):
        class Boom(FakeS3):
            def list_objects_v2(self, **kwargs):
                raise RuntimeError("s3 down")

        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: Boom())
        assert state_sync.main(["pull", "--dir", str(tmp_path)]) == 1
        assert "s3 down" in capsys.readouterr().err

    def test_restore_cursor_uses_configured_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "config.json").write_text(
            json.dumps({"feedback": {"cursor_file": "state/cur.json"}})
        )
        s3 = FakeS3({CURSOR: b'{"last_msg_id": "9"}'})
        monkeypatch.setenv("STATE_BUCKET", BUCKET)
        monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
        assert state_sync.main(["restore-cursor"]) == 0
        assert (tmp_path / "state" / "cur.json").read_bytes() == b'{"last_msg_id": "9"}'


class TestSourceHealthSync:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "first_run, rounds_per_day",
        [
            pytest.param((12, 0), [[1, 1]], id="same-day"),
            # 第二轮落在次日：健康记录按配置时区的日期分文件
            pytest.param((23, 55), [[1], [1]], id="across-midnight"),
        ],
    )
    async def test_health_records_survive_across_fetch_tasks_through_s3(
        self, tmp_path, monkeypatch, sample_config, first_run, rounds_per_day
    ):
        import copy
        from datetime import datetime, timedelta, timezone

        from tests.pytest.fetch_job_helpers import FetchJobHarness

        s3 = FakeS3()
        # 固定钟点，日期取昨天：抓取任务按真实时间清理过期文件，写死日期迟早会被删掉
        tz = timezone(timedelta(hours=sample_config["schedule"]["timezone_hours"]))
        hour, minute = first_run
        now = (datetime.now(tz) - timedelta(days=1)).replace(hour=hour, minute=minute)
        sample_config["schedule"]["fetch_interval_minutes"] = 60

        # 每个抓取任务是一个全新的容器：拉状态 → 跑一轮 → 回传
        for task, run_at in enumerate([now, now + timedelta(minutes=10)]):
            workdir = tmp_path / f"task{task}"
            workdir.mkdir()
            h = FetchJobHarness(workdir, monkeypatch, copy.deepcopy(sample_config))
            h.feed("Blog", [(f"news {task}", f"https://a.test/{task}", now - timedelta(hours=1))])
            state_sync.pull(BUCKET, "news-data/", h.data_dir, client=s3)
            await h.run(now=run_at)
            state_sync.push(BUCKET, "news-data/", h.data_dir, client=s3)

        keys = sorted(k for k in s3.objects if "source-health-" in k)
        assert [
            [json.loads(line)["feeds"][0]["entries"] for line in s3.objects[k].decode().splitlines()]
            for k in keys
        ] == rounds_per_day
