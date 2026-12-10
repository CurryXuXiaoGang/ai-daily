"""markdown_utils 公共辅助测试"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.markdown_utils import parse_frontmatter, strip_outer_code_fence


class TestStripOuterCodeFence:
    def test_strips_markdown_fence(self):
        text = "```markdown\n---\ntitle: x\n---\n正文\n```"
        assert strip_outer_code_fence(text) == "---\ntitle: x\n---\n正文"

    def test_strips_bare_fence(self):
        assert strip_outer_code_fence("```\nhello\n```") == "hello"

    def test_tolerates_surrounding_whitespace(self):
        assert strip_outer_code_fence("\n```md\nhello\n```\n") == "hello"

    def test_plain_text_untouched(self):
        assert strip_outer_code_fence("hello\nworld") == "hello\nworld"

    def test_inner_code_block_not_unwrapped(self):
        text = "```python\nprint(1)\n```\n\n说明\n\n```bash\nls\n```"
        assert strip_outer_code_fence(text) == text

    def test_only_opening_fence_untouched(self):
        text = "```markdown\nhello"
        assert strip_outer_code_fence(text) == text

    def test_unwrapped_frontmatter_parses(self):
        text = strip_outer_code_fence("```markdown\n---\ntitle: 标题\n---\n正文\n```")
        meta, body = parse_frontmatter(text)
        assert meta["title"] == "标题"
        assert body.strip() == "正文"
