# Triage Labels

The skills speak in terms of five canonical triage roles. This file maps those roles to the actual label strings used in this repo's issue tracker.

| Label in mattpocock/skills | Label in our tracker | Meaning                                  |
| -------------------------- | -------------------- | ---------------------------------------- |
| `needs-triage`             | `needs-triage`       | Maintainer needs to evaluate this issue  |
| `needs-info`               | `needs-info`         | Waiting on reporter for more information |
| `ready-for-agent`          | `ready-for-agent`    | Fully specified, ready for an AFK agent  |
| `ready-for-human`          | `ready-for-human`    | Requires human implementation            |
| `wontfix`                  | `wontfix`            | Will not be actioned                     |

When a skill mentions a role (e.g. "apply the AFK-ready triage label"), use the corresponding label string from this table.

## 本仓库的补充

- **不要和 `status:needs-info` 混用**：`docs/agent-playbook.md` 里外部 agent 用的 `status:needs-info`（等仓库所有者回复）是另一套标签，属于 Discord 反馈链路。这里的 `needs-info` 是分诊角色，意思是等提问人补充信息，两者不互相替代。
- **`ready-for-agent` 是给 `/implement` 之类的 skill 看的**，不是给外部 DeepSeek harness agent 的；外部 agent 不看这个标签，改文件只看 `source:discord` / `source:cloudwatch`，见 `docs/agent-playbook.md`。
- `wontfix` 是 GitHub 默认标签，早就存在；其余四个是为 `/triage` 新建的。
