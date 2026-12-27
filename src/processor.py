"""内容处理模块 - HTML转Markdown"""

import re
from urllib.parse import urljoin

from markdownify import markdownify as md


def html_to_markdown(html: str, base_url: str = "") -> str:
    """
    将HTML转换为Markdown，保留链接和图片
    使用markdownify库，并进行后处理优化
    """
    # markdownify会自动处理<img>为![](url)，<a>为[text](url)
    markdown = md(html, heading_style="ATX")

    # 处理相对链接
    if base_url:

        def replace_rel_link(m):
            prefix, path = m.groups()
            if path.startswith(("http://", "https://", "data:")):
                return m.group(0)
            try:
                return f"{prefix}{urljoin(base_url, path)}"
            except ValueError:
                # base_url 或链接本身不是合法 URL（如 https://[SITE]/x）：补不了域名就原样留着，别让一条坏链接带崩整轮抓取
                return m.group(0)

        # 只认 `](目标`：外层链接包着图片（`[![](img)](url)`）或链接文字跨行时，
        # 带上 `[文字` 一起匹配会把外层链接漏掉
        markdown = re.sub(r"(\]\()([^)\s]*)", replace_rel_link, markdown)

    # 后处理优化
    # 1. 直接匹配移除 xgo.ing 推广链接
    markdown = markdown.replace("[⚡ Powered by xgo.ing](https://xgo.ing)", "")
    markdown = markdown.replace("[⚡ Powered by xgo.ing](https://xgo.ing/)", "")

    # 2. 清理多余空行
    markdown = re.sub(r"\n{3,}", "\n\n", markdown)

    return markdown.strip()
