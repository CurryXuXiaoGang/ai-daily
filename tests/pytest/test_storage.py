"""存储模块测试"""

import json
import pytest
import sys
from datetime import datetime, date, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from storage import (
    parse_time_to_local,
    get_fetch_file,
    get_push_file,
    get_last_push_file,
    extract_push_time,
    read_entries,
    read_fetch_data,
    save_fetch_file,
    append_entries,
    format_entry,
    json_to_md,
    save_push_file,
    load_existing_links,
    cleanup_old_files,
    append_source_health,
    load_source_health,
)


class TestGetFetchFile:
    """测试获取fetch文件路径"""

    def test_get_fetch_file_default(self):
        result = get_fetch_file()
        assert "fetch-" in result
        assert result.endswith(".json")

    def test_get_fetch_file_specific_date(self):
        result = get_fetch_file(date(2024, 1, 15))
        assert "fetch-2024-01-15.json" in result


class TestGetPushFile:
    """测试获取push文件路径"""

    def test_get_push_file_default(self):
        result = get_push_file()
        assert "push-" in result
        assert result.endswith(".md")

    def test_get_push_file_specific_time(self):
        dt = datetime(2024, 1, 15, 8, 30, 0)
        result = get_push_file(dt)
        assert "push-2024-01-15-08-30-00.md" in result


class TestExtractPushTime:
    """测试从文件名提取时间"""

    def test_extract_valid_time(self):
        result = extract_push_time("news-data/push-2024-01-15-08-30-00.md")
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 15

    def test_extract_invalid_filename(self):
        result = extract_push_time("invalid.md")
        assert result is None


class TestGetLastPushFile:
    """测试获取最新push文件"""

    def test_get_last_push_file_empty(self, temp_dir):
        result = get_last_push_file(str(temp_dir))
        assert result is None

    def test_get_last_push_file_exists(self, temp_dir):
        (temp_dir / "push-2024-01-14-10-00-00.md").touch()
        (temp_dir / "push-2024-01-15-10-00-00.md").touch()

        result = get_last_push_file(str(temp_dir))
        assert "2024-01-15" in result


class TestReadWriteEntries:
    """测试读写条目"""

    def test_read_entries(self, sample_fetch_json):
        entries = read_entries(sample_fetch_json)
        assert len(entries) == 3
        assert entries[0]["title"] == "Article 1"

    def test_read_entries_missing_file(self):
        entries = read_entries("nonexistent.json")
        assert entries == []

    def test_read_entries_empty_file(self, temp_dir):
        # 保存被打断可能留下 0 字节文件；和 read_fetch_data 一样按没有条目处理
        filepath = temp_dir / "fetch-2024-01-15.json"
        filepath.touch()

        assert read_entries(str(filepath)) == []

    def test_read_fetch_data(self, sample_fetch_json):
        data = read_fetch_data(sample_fetch_json)
        assert "meta" in data
        assert "entries" in data
        assert len(data["entries"]) == 3


class TestLoadSourceHealth:
    """读订阅源健康记录：最后写了一半的行跳过，前面完整的几轮照常读出来"""

    @pytest.mark.parametrize("cut", ["in-ascii", "mid-character"])
    def test_half_written_last_line_is_skipped(self, temp_dir, cut):
        day = date(2026, 12, 20)
        path = temp_dir / f"source-health-{day.isoformat()}.jsonl"
        tz = timezone(timedelta(hours=8))
        append_source_health(
            str(path),
            datetime(2026, 12, 20, 10, 0, tzinfo=tz),
            [{"title": "量子位", "ok": True, "entries": 1}],
        )
        # 用真实的写入函数写出第二轮，再截成"写到一半被打断"的样子
        scratch = temp_dir / "scratch.jsonl"
        append_source_health(
            str(scratch),
            datetime(2026, 12, 20, 11, 0, tzinfo=tz),
            [{"title": "机器之心", "ok": True, "entries": 2}],
        )
        full = scratch.read_bytes().rstrip(b"\n")
        # 汉字在 UTF-8 里是 3 个字节，停在"机"的第一个字节后面，这一行就以半个字符结尾
        cut_at = 20 if cut == "in-ascii" else full.index("机".encode()) + 1
        with open(path, "ab") as f:
            f.write(full[:cut_at])

        rounds = load_source_health(str(temp_dir))

        assert [r["feeds"][0]["title"] for r in rounds[day]] == ["量子位"]


class TestSaveFetchFile:
    """测试保存fetch文件"""

    def test_save_fetch_file(self, temp_dir):
        filepath = str(temp_dir / "test.json")
        meta = {"date": "2024-01-15"}
        entries = [{"title": "Test", "link": "https://example.com", "score": 80}]

        save_fetch_file(filepath, meta, entries)

        data = read_fetch_data(filepath)
        assert data["meta"]["date"] == "2024-01-15"
        assert len(data["entries"]) == 1


class TestSaveFetchFileInterrupted:
    """保存写到一半失败（进程被杀、磁盘写满、条目里有 JSON 写不出的值）时，目标文件要么是旧的完整内容，要么不存在"""

    # datetime 写不进 JSON：json.dump 已经往文件里写了一部分才抛 TypeError，和写到一半被打断同一个后果
    UNSERIALIZABLE = {"title": "B", "link": "https://a.test/2", "published": datetime(2024, 1, 15)}

    def test_failed_append_keeps_the_entries_already_saved(self, temp_dir):
        filepath = str(temp_dir / "fetch-2024-01-15.json")
        meta = {"date": "2024-01-15"}
        append_entries(
            filepath, [{"title": "A", "link": "https://a.test/1", "score": 80}], meta
        )

        with pytest.raises(TypeError):
            append_entries(filepath, [self.UNSERIALIZABLE], meta)

        assert [e["title"] for e in read_entries(filepath)] == ["A"]

    def test_failed_first_save_leaves_no_partial_file(self, temp_dir):
        filepath = temp_dir / "fetch-2024-01-15.json"

        with pytest.raises(TypeError):
            save_fetch_file(str(filepath), {"date": "2024-01-15"}, [self.UNSERIALIZABLE])

        assert not filepath.exists()
        assert read_entries(str(filepath)) == []

    def test_failed_save_leaves_nothing_else_in_the_directory(self, temp_dir):
        filepath = temp_dir / "fetch-2024-01-15.json"
        save_fetch_file(str(filepath), {}, [{"title": "A", "link": "https://a.test/1"}])

        with pytest.raises(TypeError):
            save_fetch_file(str(filepath), {}, [self.UNSERIALIZABLE])

        assert [p.name for p in temp_dir.iterdir()] == [filepath.name]

    def test_leftover_from_a_killed_save_is_replaced_by_the_next_save(self, temp_dir):
        filepath = temp_dir / "fetch-2024-01-15.json"
        (temp_dir / "fetch-2024-01-15.json.tmp").write_text('{"meta": {"da')

        save_fetch_file(str(filepath), {}, [{"title": "A", "link": "https://a.test/1"}])

        assert [p.name for p in temp_dir.iterdir()] == [filepath.name]
        assert [e["title"] for e in read_entries(str(filepath))] == ["A"]

    def test_successful_save_leaves_only_the_target_file(self, temp_dir):
        filepath = temp_dir / "fetch-2024-01-15.json"

        save_fetch_file(str(filepath), {}, [{"title": "A", "link": "https://a.test/1"}])
        save_fetch_file(str(filepath), {}, [{"title": "B", "link": "https://a.test/2"}])

        assert [p.name for p in temp_dir.iterdir()] == [filepath.name]
        assert [e["title"] for e in read_entries(str(filepath))] == ["B"]


class TestAppendEntries:
    """测试追加条目"""

    def test_append_new_entries(self, temp_dir):
        filepath = str(temp_dir / "test.json")
        meta = {"date": "2024-01-15"}

        entries1 = [{"title": "Entry1", "link": "https://example.com/1", "score": 80}]
        count1 = append_entries(filepath, entries1, meta)
        assert count1 == 1

        entries2 = [{"title": "Entry2", "link": "https://example.com/2", "score": 70}]
        count2 = append_entries(filepath, entries2, meta)
        assert count2 == 1

    def test_append_duplicate_entries(self, temp_dir):
        filepath = str(temp_dir / "test.json")
        meta = {"date": "2024-01-15"}

        entries = [{"title": "Entry1", "link": "https://example.com/1", "score": 80}]
        append_entries(filepath, entries, meta)

        all_entries = read_entries(filepath)
        assert len(all_entries) == 1

        count = append_entries(filepath, entries, meta)
        all_entries_after = read_entries(filepath)
        assert len(all_entries_after) == 1

    def test_append_to_existing_file(self, temp_dir):
        filepath = str(temp_dir / "test.json")

        data = {
            "meta": {"date": "2024-01-15"},
            "entries": [{"title": "Old", "link": "https://old.com", "score": 60}],
        }
        with open(filepath, "w") as f:
            json.dump(data, f)

        new_entries = [{"title": "New", "link": "https://new.com", "score": 70}]
        count = append_entries(filepath, new_entries)

        entries = read_entries(filepath)
        assert len(entries) == 2


class TestFormatEntry:
    """测试格式化条目"""

    def test_format_entry_basic(self, sample_entry):
        result = format_entry(sample_entry)
        assert "## Test Article Title" in result
        assert "source: Test Source" in result
        assert "score: 85" in result

    def test_format_entry_with_tags(self, sample_entry):
        result = format_entry(sample_entry)
        assert "AI" in result
        assert "Tech" in result


class TestJsonToMd:
    """测试JSON转Markdown"""

    def test_json_to_md_basic(self, sample_fetch_json):
        data = read_fetch_data(sample_fetch_json)
        result = json_to_md(data)

        assert "Article 1" in result
        assert "Article 2" in result
        assert "Article 3" in result

    def test_json_to_md_empty(self):
        data = {"meta": {}, "entries": []}
        result = json_to_md(data)
        assert result == ""


class TestSavePushFile:
    """测试保存推送文件"""

    def test_save_push_file(self, temp_dir):
        filepath = str(temp_dir / "push-test.md")
        content = "# Test Push\n\nContent here"

        save_push_file(filepath, content, 5, 10)

        with open(filepath, "r") as f:
            content = f.read()

        assert "pushDate:" in content
        assert "sourceCount: 5" in content
        assert "totalEntries: 10" in content
        assert "# Test Push" in content


class TestLoadExistingLinks:
    """测试加载已有链接"""

    def test_load_existing_links_json(self, sample_fetch_json):
        links = load_existing_links(sample_fetch_json)
        assert len(links) == 3
        assert "https://example.com/1" in links

    def test_load_existing_links_missing(self):
        links = load_existing_links("nonexistent.json")
        assert links == set()

    def test_load_existing_links_empty_string(self):
        links = load_existing_links("")
        assert links == set()


class TestCleanupOldFiles:
    """测试清理旧文件"""

    def test_cleanup_old_files(self, temp_dir):
        old_date = (datetime.now() - timedelta(days=10)).date()
        new_date = (datetime.now() - timedelta(days=1)).date()

        (temp_dir / f"fetch-{old_date}.json").touch()
        (temp_dir / f"fetch-{new_date}.json").touch()

        cleanup_old_files(days=7, data_dir=str(temp_dir))

        assert not (temp_dir / f"fetch-{old_date}.json").exists()
        assert (temp_dir / f"fetch-{new_date}.json").exists()

    def test_cleanup_push_files(self, temp_dir):
        old_time = datetime.now() - timedelta(days=10)
        new_time = datetime.now() - timedelta(days=1)

        (temp_dir / f"push-{old_time.strftime('%Y-%m-%d-%H-%M-%S')}.md").touch()
        (temp_dir / f"push-{new_time.strftime('%Y-%m-%d-%H-%M-%S')}.md").touch()

        cleanup_old_files(days=7, data_dir=str(temp_dir))

        files = list(temp_dir.glob("push-*.md"))
        assert len(files) == 1


class TestParseTimeToLocal:
    """测试时间解析"""

    def test_parse_iso_format(self, sample_config):
        result = parse_time_to_local("2024-01-15T10:30:00+00:00", sample_config)
        assert result is not None
        assert result.year == 2024
        assert result.month == 1
        assert result.day == 15

    def test_parse_with_z_suffix(self, sample_config):
        result = parse_time_to_local("2024-01-15T10:30:00Z", sample_config)
        assert result is not None
        assert result.year == 2024

    def test_parse_invalid_format(self, sample_config):
        result = parse_time_to_local("not-a-date", sample_config)
        assert result is None

    def test_parse_none(self, sample_config):
        result = parse_time_to_local("", sample_config)
        assert result is None
