# preferences/

用户的评分规则、偏好和订阅源增删，**每项一个 JSON 文件**，文件名（去掉 `.json`）就是 id。fetch/push 运行时只读这个目录，它随镜像一起发布。

变更只通过 PR 进入：Discord 里的请求 → 私有仓库 `curry-issue` 的 issue → agent 按 [`docs/agent-playbook.md`](../docs/agent-playbook.md) 修改这里并开 PR → 你审核合并。PR 上会自动运行 `python scripts/validate_preferences.py`。

```
preferences/
  rules/<id>.json          {"keywords": ["具身智能", "embodied"], "delta": 10, "source": null, "note": "对具身智能感兴趣"}
  prefs/<id>.json          {"text": "偏好工程落地，少看观点评论"}
  sources/add/<id>.json    {"title": "karpathy", "xmlUrl": "https://xcancel.com/karpathy/rss", "category": "X"}
  sources/block/<id>.json  {"title": "Infoq(en)", "xmlUrl": "http://www.infoq.com/rss/rss.action"}
```

- 新增一项 = 新增一个文件；删除一项 = 删除文件；屏蔽基础订阅源 = 在 `sources/block/` 新增文件（不要改 `resources/rss.opml`）。
- id 只能是小写字母、数字和连字符，3–41 个字符，例如 `r-20261211-ab12`。
- 每个文件可带可选字段 `"source_issue": 12`，记录来自哪个 issue（只写编号）。
- 字段约束和上限见 `docs/superpowers/specs/2026-12-11-issue-driven-preferences-design.md` 第 4 节。
