# Workloom · 织序

面向 Agent 的持久工作空间，保存目标、资料、决策、任务、问题和成果，让下一次会话从真实记录继续。

**Workloom 是产品与工作环境；Lumos 是其中的核心 Agent 角色。** ChatGPT、Codex CLI、其他外部 Agent，以及未来内置 Codex 都可以承担同一个角色。身份和连续性由仓库规则、持久记录和操作协议承载，不绑定模型或聊天会话。

**v2 开发（2026-12-05）**：[工作替身设计与 review](docs/workloom-v2-design.md) 采用稳定汇报工作线、并列的产品/平台总览、Task 单选分类与 Note 语义版本。Notion 是当前业务工作台，本地保留证据和执行记录。[Lumos 闭环](docs/lumos-workflow.md) 已实现候选匹配、内容整理计划、版本维护、默认模板创建/填充和失败恢复，通过宿主连接器执行。真实三库已增加默认隐藏标记并正式绑定，已有真实 Task 已完成匹配、整理和独立读回；见 [启用记录](docs/notion-lumos-rollout.md)。未制造测试业务记录，真实模板创建等待实际新事项验收。

仓库开发使用 **Ops**，真实工作整理使用 **Lumos**。`python -m workloom session --role ops --objective "工作线与更新闭环"` 输出 actor 和聊天标题，由宿主标题工具执行改名；无工具时只提供建议，不伪装已改名。见 [角色与自动命名规则](AGENTS.md)。

v2 的自然语言理解由 Lumos external agent 完成；程序负责确定性检查和回执，不内置模型。运行 `python examples/lumos_demo.py` 可在临时空间验证跨 CLI 进程的模板创建、内容更新与版本接续，不连接真实 Notion。

以下为兼容保留的 **v1 本地工作空间** 使用说明，其主题不能作为当前 Notion 状态直接写回。v2 可在授权范围按规则更新/创建对象；真实结构变更另审具体范围，无后台同步。

首版是 **Agent-ready repo**：本地 CLI、SQLite 和统一业务工具，无需内置模型服务。围绕主线、项目、算法架构和知识提供恢复总览、会话接续与提醒候选。支持指定 Obsidian 笔记及宿主连接器捕获的 Notion 页面快照；不包含网页、多 Agent 编排、自动调度、向量检索或双向同步。

产品关系、Lumos 工作循环与首版边界见 [整体设计](docs/product-design.md)。新增操作字段与接入步骤见 [规划与知识协议](docs/planning-protocol.md)。

```console
python -m workloom --workspace /path/to/my-work resume --today 2026-11-30
python -m workloom --workspace /path/to/my-work resume --today 2026-11-30 --kind mainline
python -m workloom --workspace /path/to/my-work resume --today 2026-11-30 --topic product-a
python examples/planning_demo.py
```

`--today` 使用用户所在时区的实际日期；示例日期仅为演示。默认 Python 不满足 3.12 时，使用已安装的 3.12+ 解释器运行全部命令。

## 安装与运行

需要 Python 3.12+。运行时只使用标准库，从仓库根目录即可运行，不必安装依赖：

```console
python --version
python -m workloom --help
```

可选安装：`python -m pip install -e .`，然后使用 `workloom` 命令。安装时使用 setuptools 构建；直接模块运行无需它。

正式空间默认是 `~/.workloom/default`，可以通过 `WORKLOOM_HOME` 或每次显式 `--workspace` 指定，后者优先。正式资料和输入文件应位于代码仓库之外。

Git 只保存源码、虚构测试/演示、协议与设计文档。`.gitignore` 排除业务空间、原始资料、执行证据、凭据和本机缓存；不会排除所有 JSON、Markdown 或锁文件。`.env.example` 只能含无秘密的占位值，共享 Agent 技能可放 `.agents/skills`。忽略规则不能移除已跟踪的文件，提交前仍需检查暂存区。首次提交的范围、修复与验证见 [整仓审查记录](docs/repository-review.md)。

```console
python -m workloom --workspace /path/to/my-work init
python -m workloom --workspace /path/to/my-work status
python -m workloom --workspace /path/to/my-work index
```

Windows 可用 `D:\Workspaces\my-work` 等有写权限的目录替换示例路径。重复初始化拒绝覆盖已有数据。

## 最短使用流程

在工作空间目录外准备原文 `meeting.txt`（UTF-8），例如：`先完成 CLI；预算尚待确定。`。导入并记录返回的 `ref`：

```console
python -m workloom --workspace /path/to/my-work ingest --file /path/to/meeting.txt --title "首次讨论" --kind conversation --origin "用户本次提供的讨论原文" --actor agent:lumos --key meeting-001
```

在源码外创建 `change.json`，把下面 `SOURCE_ID` 和 `end` 换成导入返回的确切值；字符区间是 Unicode 字符位置，含 start、不含 end：

```json
{
  "topic_id": "first-release",
  "title": "首版计划",
  "expected_version": 0,
  "operations": [
    {"op": "set_summary", "text": "先完成 CLI；预算待决定。", "refs": [{"type": "source", "id": "SOURCE_ID", "start": 0, "end": 15}]},
    {"op": "add_claim", "id": "cli-first", "kind": "decision", "text": "先完成 CLI", "refs": [{"type": "source", "id": "SOURCE_ID", "start": 0, "end": 15}]},
    {"op": "add_task", "id": "build-cli", "title": "完成 CLI", "refs": [{"type": "source", "id": "SOURCE_ID", "start": 0, "end": 15}]},
    {"op": "add_question", "id": "budget", "text": "预算是多少？", "needs_user_decision": true, "refs": [{"type": "source", "id": "SOURCE_ID", "start": 0, "end": 15}]}
  ]
}
```

```console
python -m workloom --workspace /path/to/my-work validate --file /path/to/change.json
python -m workloom --workspace /path/to/my-work commit --file /path/to/change.json --actor agent:lumos --key plan-001
python -m workloom --workspace /path/to/my-work receipt --key plan-001
python -m workloom --workspace /path/to/my-work topic first-release
```

成功写入返回回执 ID、目标版本或来源 ID、SHA-256、工作空间 ID 和 `verified: true`。`validate` 只预检，不代表已保存。下一次修改先读取主题，用返回的版本作为 `expected_version`，已有主题不再传 `title`。

## 新会话接续

让新 Agent 阅读 [AGENTS.md](AGENTS.md)，并提供工作空间路径。它依次读 `status → resume / index → 相关 topic → 确切来源或历史版本`，核验最近操作后继续。resume 在聚焦项目时仍保留活跃主线，返回最近接续点和一层关联摘要；提醒及相关条目支持分页。不要让它依赖聊天记忆、直接修改数据库，或维护另一套 Markdown 工作记录。

```console
python -m workloom --workspace /path/to/my-work history first-release
python -m workloom --workspace /path/to/my-work topic first-release --version 1
python -m workloom --workspace /path/to/my-work source SOURCE_ID --start 0 --end 15
```

`index` 和 `sources` 默认每页 20 项，使用 `--limit` / `--offset` 翻页。`source` 默认最多返回 8000 字符，按 `next_start` 继续读取。

## 隔离演示与测试

```console
python examples/session_demo.py
python -m unittest discover -v
```

演示在临时目录中创建虚构资料，通过多个独立 CLI 进程完成首次输入、来源固定、计划提交、新会话恢复、方案替代、问题回答、任务完成及回执确认；退出后自动清理，不触碰默认工作空间。详见 [示例说明](examples/README.md)。

## 备份与限制

```console
python -m workloom --workspace /path/to/my-work backup --to /path/to/backups/work-001.sqlite3
python -m workloom --workspace /path/to/restored-work restore --from /path/to/backups/work-001.sqlite3
```

备份使用 SQLite 一致性备份接口；备份文件与恢复目录都不得覆盖已有数据库。恢复保留工作空间身份，只用于恢复，不支持分支自动合并。不要把正在写入的数据库当普通文件随意复制。

这是本地单用户工具：依赖操作系统文件权限，无内置鉴权或加密，不支持网络文件系统协作。仅支持 4 MiB 以内 UTF-8 原文，单次提交只修改一个主题。删除、归档和外部发送未开放。引用校验能证明记录和版本存在，不能自动证明结论真实或资料含有有效授权。

架构见 [docs/design.md](docs/design.md)，完整 CLI / 数据协议及错误恢复见 [docs/protocol.md](docs/protocol.md)，本次实际验证记录见 [docs/verification.md](docs/verification.md)。
