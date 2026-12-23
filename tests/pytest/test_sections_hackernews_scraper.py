"""测试 HN 首页 HTML 解析"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from src.sections.hackernews.frontpage_scraper import parse_frontpage_html


def test_parse_frontpage_returns_stories():
    fixture = (Path(__file__).parent / "fixtures" / "hn_frontpage.html").read_text(
        encoding="utf-8"
    )

    stories = parse_frontpage_html(fixture)
    assert len(stories) >= 25
    s = stories[0]
    print(json.dumps(stories[:5], indent=4, ensure_ascii=False))

    assert s["id"]
    assert s["title"]
    assert s["url"]
    assert isinstance(s["points"], int)
    assert isinstance(s["comments"], int)
    assert s["comments_url"].startswith("https://news.ycombinator.com/item?id=")


def test_parse_frontpage_detects_show_hn_internal_url():
    html = """
    <table>
      <tr class="athing" id="111">
        <td class="title">
          <span class="titleline">
            <a href="item?id=111">Ask HN: what's new?</a>
          </span>
        </td>
      </tr>
      <tr>
        <td class="subtext">
          <span class="subline">
            <span class="score">50 points</span>
            by <a href="user?id=alice">alice</a>
            <span class="age"><a href="item?id=111">2 hours ago</a></span>
            | <a href="item?id=111">5&nbsp;comments</a>
          </span>
        </td>
      </tr>
    </table>
    """
    stories = parse_frontpage_html(html)
    assert len(stories) == 1
    s = stories[0]
    assert s["id"] == "111"
    assert s["url"].startswith("https://news.ycombinator.com/item?id=")
    assert s["site"] == ""
    assert s["points"] == 50
    assert s["comments"] == 5


JOB_AND_DISCUSS_HTML = """
<table>
  <tr class="athing" id="222">
    <td class="title">
      <span class="titleline">
        <a href="https://example.com/jobs">Acme (YC S21) Is Hiring ML Engineers</a>
        <span class="sitebit comhead"> (<a href="from?site=example.com"><span class="sitestr">example.com</span></a>)</span>
      </span>
    </td>
  </tr>
  <tr>
    <td colspan="2"></td>
    <td class="subtext">
      <span class="subline">
        <span class="age"><a href="item?id=222">3 hours ago</a></span>
      </span>
    </td>
  </tr>
  <tr class="athing" id="333">
    <td class="title">
      <span class="titleline"><a href="https://example.com/new">A story nobody has commented on</a></span>
    </td>
  </tr>
  <tr>
    <td class="subtext">
      <span class="subline">
        <span class="score">5 points</span>
        by <a href="user?id=bob">bob</a>
        <span class="age"><a href="item?id=333">1 hour ago</a></span>
        | <a href="item?id=333">discuss</a>
      </span>
    </td>
  </tr>
</table>
"""


def test_parse_frontpage_job_post_has_no_comments():
    """招聘帖的副标题行只有"N hours ago"这一个 item 链接，它不是评论数"""
    stories = {s["id"]: s for s in parse_frontpage_html(JOB_AND_DISCUSS_HTML)}

    job = stories["222"]
    assert job["comments"] == 0
    assert job["points"] == 0
    assert job["comments_url"] == "https://news.ycombinator.com/item?id=222"


def test_parse_frontpage_discuss_link_means_zero_comments():
    stories = {s["id"]: s for s in parse_frontpage_html(JOB_AND_DISCUSS_HTML)}

    story = stories["333"]
    assert story["comments"] == 0
    assert story["points"] == 5
    assert story["comments_url"] == "https://news.ycombinator.com/item?id=333"


def test_parse_frontpage_real_job_post_has_no_comments():
    """真实首页快照里的招聘帖（Kyber Is Hiring，发布于"13 hours ago"）评论数应为 0"""
    fixture = (Path(__file__).parent / "fixtures" / "hn_frontpage.html").read_text(
        encoding="utf-8"
    )

    stories = {s["id"]: s for s in parse_frontpage_html(fixture)}

    job = stories["48159405"]
    assert "Is Hiring" in job["title"]
    assert job["points"] == 0
    assert job["comments"] == 0
