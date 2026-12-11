"""消息游标测试"""

import json

from src.feedback.cursor import DEFAULT_CURSOR_FILE, load_cursor, save_cursor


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
