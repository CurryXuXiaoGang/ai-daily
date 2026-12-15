# Issue tracker: GitHub

Issues for this repo live as GitHub issues. Use the `gh` CLI for all operations. Two exceptions: full specs, and the tickets `/to-tickets` breaks a spec into (these are local files, not issues). See **本仓库的补充**.

## Conventions

- **Create an issue**: `gh issue create --title "..." --body "..."`. Use a heredoc for multi-line bodies.
- **Read an issue**: `gh issue view <number> --json number,title,body,labels,comments`.
- **List issues**: `gh issue list --state open --json number,title,body,labels,comments --jq '[.[] | {number, title, body, labels: [.labels[].name], comments: [.comments[].body]}]'` with appropriate `--label` and `--state` filters.
- **Make an issue a sub-issue of a parent**: `gh issue create --parent <parent> ...`, or `gh issue edit <parent> --add-sub-issue <child>` afterwards (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<parent>/sub_issues -F sub_issue_id=<child-db-id>` (database id, as in **Blocking** below). Without sub-issues, put `Part of #<parent>` at the top of the child body.
- **Blocking**: GitHub's **native issue dependencies**, the canonical, UI-visible representation. Add an edge with `gh issue create --blocked-by <n>,<n> ...` or `gh issue edit <child> --add-blocked-by <blocker>` (`gh` 2.94+). Older `gh`: `gh api --method POST repos/<owner>/<repo>/issues/<child>/dependencies/blocked_by -F issue_id=<blocker-db-id>`, where `<blocker-db-id>` is the blocker's numeric **database id** (`gh api repos/<owner>/<repo>/issues/<n> --jq .id`, _not_ the `#number` or `node_id`). Where dependencies aren't available, fall back to a `Blocked by: #<n>, #<n>` line at the top of the child body. A ticket is unblocked when every blocker is closed.
- **Count open blockers**: `gh api repos/<owner>/<repo>/issues/<n> --jq .issue_dependencies_summary.blocked_by` (open blockers only; 0 means startable). `gh issue view <n> --json blockedBy` also lists closed blockers, so filter it: `--jq '[.blockedBy.nodes[] | select(.state == "OPEN")] | length'`.
- **Comment on an issue**: `gh issue comment <number> --body "..."`
- **Apply / remove labels**: `gh issue edit <number> --add-label "..."` / `--remove-label "..."`
- **Close**: post the explanation with `gh issue comment <number> --body "..."`, then `gh issue close <number>`. On an already-closed issue, `gh issue close --comment` drops the comment and still exits 0.

Infer the repo from `git remote -v`; `gh` does this automatically when run inside a clone.

File issues only into the user's own repo. Never file into `mattpocock/skills` (the repo these skills come from) unless the user owns it. In a fork, `gh` can default to the upstream parent, so before the first `gh issue create` of a session, check the target with `gh repo view --json nameWithOwner` and confirm it with the user if it is not their repo.

## 本仓库的补充

- **公开仓库**：issue、评论、标签都人人可见，不要写密钥、内部地址或公司内部信息。
- **`project:ai-daily`、`source:discord`、`source:cloudwatch` 不要加**：它们由 issue-intake Lambda 建 issue 时打上，属于两条链路——Discord 反馈（`source:discord`，agent 改 `preferences/`）和云端任务失败的故障 issue（`source:cloudwatch`，由 CloudWatch 日志触发的 watcher 调用 intake 建出，agent 改 `src/`、`tests/`），见 `docs/agent-playbook.md`。外部 DeepSeek harness agent 会拉取所有 issue，只处理仓库所有者建的（`gh` 建的实现工单作者也是所有者，所以会被它读到），但**只有带 `source:discord` / `source:cloudwatch` 的才会改文件**，其余至多评论一条。所以 skill 建的实现工单（包括拆 PR 用的子 issue）不带这些标签，agent 就不会为它们开 PR；一旦手动加上 `source:*`，agent 就会按偏好 / 故障流程去改文件。
- **`gh` 版本**：当前是 2.92.0，低于原生 `--parent`、`--blocked-by` 所需的 2.94。设置子 issue 和阻塞关系时用上面 "Older `gh`" 的 `gh api` 写法；升级到 2.94 以上后可以改用原生参数。
- **完整 spec 例外**：`AGENTS.md` 规定新功能等需要完整规格的改动，写成 `docs/specs/NNN-<name>.md`，**等用户批准后再写代码**。所以 `/to-spec` 产出的 spec 写成这个文件，不用 `gh issue create`，也不打 `ready-for-agent` 标签。
- **ticket 写本地文件，不发 GitHub issue**：`/to-tickets` 拆出的 ticket 按 skill 的本地模式写到 `.scratch/<feature-slug>/issues/<NN>-<slug>.md`，`NN` 从 `01` 起按依赖顺序编号，"Blocked by" 写被依赖的 ticket 编号和标题，`Status` 沿用 `ready-for-agent`。`.scratch/` 在 `.gitignore` 里，不入库：ticket 只是进度状态，拆分与依赖顺序记在 spec 的"拆分与顺序"里，做了什么留在 PR 描述和 `docs/plan.md` 的开发进度里。`/implement` 读这些本地文件，不去 GitHub 找。`/triage` 处理的仍是 GitHub issue（Discord 反馈与故障 issue）。
  - 因为 ticket 不进 GitHub，上面"不要加 `source:*`"那条只剩 `/triage` 与手动建 issue 的情形需要留意；子 issue 与 `blocked_by` 的 `gh api` 写法也只在手动建 issue 时才用到。

## Pull requests as a triage surface

**PRs as a request surface: no.** _(Set to `yes` if this repo treats external PRs as feature requests; `/triage` reads this flag.)_

When set to `yes`, PRs run through the same labels and states as issues, using the `gh pr` equivalents:

- **Read a PR**: `gh pr view <number>`, then `gh pr view <number> --comments` (off a TTY, `--comments` prints only the comments, not the body), and `gh pr diff <number>` for the diff.
- **List external PRs for triage**: `gh api --paginate 'repos/{owner}/{repo}/pulls?state=open' --jq '.[] | select(.author_association | IN("OWNER","MEMBER","COLLABORATOR") | not) | {number, title, author: .user.login, author_association, labels: [.labels[].name]}'`.
- **Comment / label / close**: `gh pr comment`, `gh pr edit --add-label`/`--remove-label`, `gh pr close`.

GitHub shares one number space across issues and PRs, so a bare `#42` may be either: resolve with `gh pr view 42` and fall back to `gh issue view 42`.

## When a skill says "publish to the issue tracker"

Create a GitHub issue. A full spec is the exception: write it to `docs/specs/NNN-<name>.md` (see **本仓库的补充**).

## When a skill says "fetch the relevant ticket"

Read it as in **Read an issue** above.

## Wayfinding operations

Used by `/wayfinder`. The **map** is a single issue with **child** issues as tickets.

- **Map**: a single issue labelled `wayfinder:map`, holding the Notes / Decisions-so-far / Fog body. `gh issue create --label wayfinder:map`.
- **Child ticket**: an issue linked to the map as a GitHub sub-issue (see **Make an issue a sub-issue of a parent**). Where sub-issues aren't enabled, add the child to a task list in the map body and put `Part of #<map>` at the top of the child body. Labels: `wayfinder:<type>` (`research`/`prototype`/`grilling`/`task`). Once claimed, the ticket is assigned to the driving dev.
- **Blocking**: see **Blocking** under Conventions.
- **Frontier query**: list the map's open sub-issues with no assignee and no open blocker, in map order; the first wins. `gh api --paginate repos/{owner}/{repo}/issues/<map>/sub_issues --jq '.[] | select(.state == "open" and (.assignees | length) == 0 and .issue_dependencies_summary.blocked_by == 0) | "#\(.number) \(.title)"'`. Without sub-issues, read the children from the map's task list instead, and drop any with an assignee or an open issue in its `Blocked by` line.
- **Claim**: `gh issue edit <n> --add-assignee @me`, the session's first write.
- **Resolve**: `gh issue comment <n> --body "<answer>"`, then `gh issue close <n>`, then add a context pointer (gist + link) under the map's `## Decisions so far` heading.
