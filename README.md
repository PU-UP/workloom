# Workloom · 织序

Workloom 是以 Notion 为工作台、以本地证据与执行记录支持接续的持久环境。Lumos 是整理真实工作的 external agent；Ops 是仓库维护角色。ChatGPT、Codex CLI 等是执行载体，不改变对象的身份和权威来源。

当前是 **agent-ready repo**，没有内置 Agent；所有 Lumos / Ops 工作均由用户在 Codex 对话框中触发，没有后台监听或自动整理。

lark-cli 已作为宿主外部工具纳入：可在用户任务范围内处理飞书文档、云盘和多维表格。它不属于 Python 运行时依赖，也没有自动同步或内置飞书适配器；Notion 四类业务对象的权威不变。使用边界见 [Agent 规则](AGENTS.md#lark-cli-外部工具)，已验证能力与验证范围见 [验收记录](docs/verification.md)。工具可用不等于周报方案被采用，具体分工仍列入 TODO 讨论。

## 当前模型

| Notion 数据库 | 单条对象 | 职责 |
| --- | --- | --- |
| Workloom Tasks | Task | 行动事项，可独立存在或属于一个项目 |
| Workloom Projects | Project | 持续关注的目标/工作线；用上级/子项目表达层次 |
| Workloom Notes | Note | 值得长期阅读的知识与结论 |
| Workloom Captures | Capture | 待整理的随手记与临时输入 |

Calendar、Inbox 是旧名称，不是额外数据库。Notion 保存当前业务内容；SQLite 保存证据、采用快照、计划和回执。当前字段与职责只在 [v2 设计](docs/workloom-v2-design.md) 定义，Agent 操作规则见 [AGENTS.md](AGENTS.md)。

已实现三库及可选 Capture 绑定、候选匹配、正文整理、Task 开始日期、Project 状态/父子维护、Note 版本以及三类默认模板创建/填充/核验。Capture 分发复用这些能力，逐段核验目标后更新整理状态；去向链接与未决问题保存在执行记录，原文和三项属性保持不变。Task—Note 关系支持一端写入、两端核验；项目内新建自动带入项目，全局录入允许留空，不增加手填属性。正式 Capture 闭环、三个既有 Project 创建核验恢复及正文重写、四项 Task 项目归属已验收；其余真实创建与关系场景见 [验收记录](docs/verification.md)。没有后台监听或自动删除。

[当前 TODO LIST](docs/notion-first-backlog.md) 是唯一开发待办入口，区分已完成配置、待实现能力和暂缓体验工作。当前重点是减少维护步骤与仓库复杂度。

Project 的状态评估、关系收尾与长期正文维护见 [正文规则](docs/project-content.md)。Lumos 遇到执行/规则/体验问题，可用 [feedback-report / feedbacks / feedback / feedback-update](docs/feedback.md) 留下本地证据与处理历史供 Ops 接续；反馈不派发业务写入，也不意味着后台 Ops 已收到。仓库 TODO 保存脱敏开发事项，实际反馈和原始证据留在明确的源码外工作空间。

Task 的新创建/编辑计划必须审阅全部已映射业务属性，并逐个评估关联 Project/Note 是否需要更新；正文整理也不能省略。收尾说明改动、保持项及关联影响，可按相同原因合并。默认直接处理有依据的可逆更新，仅关键歧义集中询问，不让普通整理卡在确认界面。阶段推进同步更新当前标题与简短历史，见 [Task 编辑审阅](docs/lumos-workflow.md#task-编辑审阅)。程序拦截缺项和动作不一致，Lumos 负责语义判断、关联执行与完整回复；旧已登记操作仍可恢复。

## 运行与验证

Python 3.12+，运行时仅用标准库和 SQLite；从仓库根目录执行，无需安装依赖：

```console
python -m workloom --help
python -m workloom session --role ops --objective "规则一致性审查"
python -m unittest discover -v
python examples/lumos_demo.py
python examples/notion_demo.py
```

默认解释器版本不足时用已安装的 3.12+。测试/演示均在 TemporaryDirectory 使用虚构数据，模拟连接器不访问真实 Notion。整组验证建议设 90 秒上限；运行结果见 [verification](docs/verification.md)。session 只生成建议标题，由宿主命名工具实际执行。

## 使用与恢复

正式空间选择顺序为显式 --workspace、WORKLOOM_HOME、~/.workloom/default。正式空间、Notion 观察、操作参数、证据快照、凭据和回执导出必须放源码外；本地原材料与成果按下述明确例外存放。用户明确要求创建空间才执行 init，不因读取失败自动初始化。

日常写入按 [Lumos 工作流](docs/lumos-workflow.md)，结构维护按 [Notion 执行协议](docs/notion-protocol.md)。恢复时读取 notion-operations 并按需分页，核对目标 Notion 当前内容；Note 用 lumos-context 读取历史采用快照，旧快照不能冒充当前状态。只有本次 dispatch=true 才可远端执行，写后独立读回才报告完成。

Notion 日常业务只有 lumos-*；notion-* 负责显式维护和旧已登记操作恢复。v1 本地主题写入、规划/提醒、知识捕获及 notion-bind/notion-plan 重复入口已删除。Git commit 仅提交源码，不等于远端核验。

旧 index/topic/history 仅保留历史证据只读，结果带 historical_only；sources/source/receipt、旧版本引用和备份恢复继续可用。现有 SQLite 格式及数据不迁移、不删表，不新增兼容框架。新空间直接 lumos-bind，恢复时通过 sources 查接续 agent_note、notion-operations 查未结操作，再读当前 Notion。详见 [证据与恢复协议](docs/protocol.md)。

## 开发与资料边界

仓库根目录预留 `materials/`（外部输入）和 `outputs/`（Lumos 成果）。除 `.gitkeep` 占位外，内容及各自的 `INDEX.md` 均由 Git 忽略。用户说“整理 materials 文件夹”时，Lumos 按文件名和文件元数据维护索引，仅对歧义做少量预览；原件只读，目录重组须用户确认。需要额外资料时先查索引，再按任务阅读候选。outputs 由 Lumos 管理，使用或修改前检查用户可能做过的改动。规则与索引模板见 [本地文件规则](docs/local-files.md)。新检出的目录只有占位，首次整理 materials / 制作成果时由对话中的 Agent 创建对应索引；没有自动初始化脚本。

可复用逻辑在仓库内，优先 Workspace 公共方法和既有 CLI；一次性操作不做新框架。临时产物集中一个任务目录并记录用途、保留要求和正式位置，不能在 Temp 形成第二套实现，也不能为统一路径把业务资料放进 Git。未经确认不清理仍用于恢复/核验的文件。

.gitignore 排除真实空间、资料、凭据与缓存，但不会替代提交前检查。保留用户现有修改；旧 Lumos 仓库仅按用户明确授权的范围访问。历史资料采用范围与后续本地保管授权的区别见 [material-adoption](docs/material-adoption.md)。

备份使用 workloom backup --to，恢复使用 restore --from，均拒绝覆盖现有目标；用法与限制见证据协议。单用户工具，没有内置鉴权、加密或网络文件系统协作；引用校验不证明自然语言结论真实，写前读取不等于远端原子锁。

本轮审查与限制见 [Lumos 审查记录](docs/lumos-review.md)；配置变更历史见 [Notion 实施记录](docs/notion-20261206-rollout.md)。历史文件记载当时事实，不作为当前字段或权限规则。
