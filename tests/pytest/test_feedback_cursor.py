"""消息游标测试"""

import json

import pytest

from src import state_sync
from src.feedback.cursor import DEFAULT_CURSOR_FILE, load_cursor, save_cursor
from tests.pytest.s3_fake import FakeS3


def test_default_path():
    assert DEFAULT_CURSOR_FILE == "news-data/feedback-cursor.json"


def test_missing_file_is_none(tmp_path):
    assert load_cursor(tmp_path / "nope.json") is None


def test_save_creates_directory_and_roundtrips(tmp_path):
    path = tmp_path / "sub" / "cursor.json"
    save_cursor(path, "1234")
    assert load_cursor(path) == 1234
    assert json.loads(path.read_text(encoding="utf-8")) == {"last_msg_id": "1234"}
    assert [p.name for p in path.parent.iterdir()] == ["cursor.json"]


def test_cursor_only_moves_forward(tmp_path):
    path = tmp_path / "cursor.json"
    save_cursor(path, "100")
    save_cursor(path, "50")
    assert load_cursor(path) == 100
    save_cursor(path, "200")
    assert load_cursor(path) == 200


def test_corrupt_file_reads_as_none_and_is_recoverable(tmp_path, capsys):
    path = tmp_path / "cursor.json"
    path.write_text("garbage", encoding="utf-8")
    assert load_cursor(path) is None
    assert "按首次启动处理" in capsys.readouterr().out
    save_cursor(path, "7")
    assert load_cursor(path) == 7


def test_null_or_wrong_shape_reads_as_none(tmp_path):
    path = tmp_path / "cursor.json"
    path.write_text('{"last_msg_id": null}', encoding="utf-8")
    assert load_cursor(path) is None
    path.write_text("[]", encoding="utf-8")
    assert load_cursor(path) is None
    # unexpected value types (list, dict) must also return None, not raise TypeError
    path.write_text('{"last_msg_id": [1, 2]}', encoding="utf-8")
    assert load_cursor(path) is None
    path.write_text('{"last_msg_id": {}}', encoding="utf-8")
    assert load_cursor(path) is None


@pytest.fixture
def fake_s3(monkeypatch):
    s3 = FakeS3()
    monkeypatch.setenv("STATE_BUCKET", "bkt")
    monkeypatch.setattr(state_sync, "_client", lambda **kw: s3)
    return s3


def test_save_mirrors_cursor_to_s3(fake_s3, tmp_path):
    path = tmp_path / "cursor.json"
    save_cursor(path, "1234")
    state_sync.flush_cursor_uploads()
    assert fake_s3.objects["feedback/cursor.json"] == path.read_bytes()


def test_backwards_save_is_not_mirrored(fake_s3, tmp_path):
    path = tmp_path / "cursor.json"
    save_cursor(path, "100")
    save_cursor(path, "50")
    state_sync.flush_cursor_uploads()
    assert fake_s3.put_calls == ["feedback/cursor.json"]


def test_without_bucket_s3_is_never_touched(monkeypatch, tmp_path):
    monkeypatch.delenv("STATE_BUCKET", raising=False)
    monkeypatch.setattr(
        state_sync, "_client", lambda **kw: pytest.fail("不应创建 S3 客户端")
    )
    path = tmp_path / "cursor.json"
    save_cursor(path, "7")
    state_sync.flush_cursor_uploads()
    assert load_cursor(path) == 7


def test_upload_failure_is_only_a_warning(fake_s3, tmp_path, capsys):
    def boom(**kwargs):
        raise RuntimeError("s3 down")

    fake_s3.put_object = boom
    path = tmp_path / "cursor.json"
    save_cursor(path, "7")
    state_sync.flush_cursor_uploads()
    assert load_cursor(path) == 7
    assert "游标上传 S3 失败" in capsys.readouterr().out
