# Workloom · 织序

Workloom 是以 Notion 为工作台、以本地证据与执行记录支持接续的持久环境。Lumos 是整理真实工作的 external agent；Ops 是仓库维护角色。ChatGPT、Codex CLI 等是执行载体，不改变对象的身份和权威来源。

## 当前模型

| Notion 数据库 | 单条对象 | 职责 |
| --- | --- | --- |
| Workloom Tasks | Task | 行动事项，可独立存在或属于一个项目 |
| Workloom Projects | Project | 持续关注的目标/工作线；用上级/子项目表达层次 |
| Workloom Notes | Note | 值得长期阅读的知识与结论 |
| Workloom Captures | Capture | 待整理的随手记与临时输入 |

Calendar、Inbox 是旧名称，不是额外数据库。Notion 保存当前业务内容；SQLite 保存证据、采用快照、计划和回执。当前字段与职责只在 [v2 设计](docs/workloom-v2-design.md) 定义，Agent 操作规则见 [AGENTS.md](AGENTS.md)。

已实现三库绑定、候选匹配、正文整理、Task 开始日期、Project 状态/父子维护、Note 版本以及三类默认模板创建/填充/核验。四库可在 Notion 手动使用；Capture 处理和 Task—Note 关系写入尚未接入业务接口。真实模板新建验收等待实际事项，不制造测试业务页。没有后台监听或自动删除。

[当前 TODO LIST](docs/notion-first-backlog.md) 是唯一开发待办入口，区分已完成配置、待实现能力和暂缓体验工作。当前重点是减少维护步骤与仓库复杂度。

## 运行与验证

Python 3.12+，运行时仅用标准库和 SQLite；从仓库根目录执行，无需安装依赖：

```console
python -m workloom --help
python -m workloom session --role ops --objective "规则一致性审查"
python -m unittest discover -v
python examples/session_demo.py
python examples/lumos_demo.py
```

默认解释器版本不足时用已安装的 3.12+。测试/演示均在 TemporaryDirectory 使用虚构数据，模拟连接器不访问真实 Notion。整组验证建议设 90 秒上限；运行结果见 [verification](docs/verification.md)。session 只生成建议标题，由宿主命名工具实际执行。

## 使用与恢复

正式空间选择顺序为显式 --workspace、WORKLOOM_HOME、~/.workloom/default。真实内容、操作参数、快照、凭据和回执导出必须放源码外；用户明确要求创建空间才执行 init，不因读取失败自动初始化。

日常写入按 [Lumos 工作流](docs/lumos-workflow.md)，结构维护按 [Notion 执行协议](docs/notion-protocol.md)。恢复时读取 notion-operations 并按需分页，核对目标 Notion 当前内容；Note 用 lumos-context 读取历史采用快照，旧快照不能冒充当前状态。只有本次 dispatch=true 才可远端执行，写后独立读回才报告完成。

Git commit 是源码提交；workloom commit 是 v1 本地主题事务；Notion verified 是一次远端观察匹配。三者互不替代。旧 v1 本地主题、规划与知识捕获仅兼容保留，不作为 Notion 当前状态。用到旧记录时再读 [v1 协议](docs/protocol.md)、[规划协议](docs/planning-protocol.md) 和 [演示说明](examples/README.md)。

## 开发与资料边界

可复用逻辑在仓库内，优先 Workspace 公共方法和既有 CLI；一次性操作不做新框架。临时产物集中一个任务目录并记录用途、保留要求和正式位置，不能在 Temp 形成第二套实现，也不能为统一路径把业务资料放进 Git。未经确认不清理仍用于恢复/核验的文件。

.gitignore 排除真实空间、资料、凭据与缓存，但不会替代提交前检查。保留用户现有修改；不访问旧 Lumos 仓库。历史资料采用范围见 [material-adoption](docs/material-adoption.md)。

备份使用 workloom backup --to，恢复使用 restore --from，均拒绝覆盖现有目标；完整用法见 v1 协议。单用户工具，没有内置鉴权、加密或网络文件系统协作；引用校验不证明自然语言结论真实，写前读取不等于远端原子锁。

本轮审查与限制见 [Lumos 审查记录](docs/lumos-review.md)；配置变更历史见 [Notion 实施记录](docs/notion-20261206-rollout.md)。历史文件记载当时事实，不作为当前字段或权限规则。
