# 当前验收记录

## 2026-12-06：P0 Task—Note 关联与项目上下文创建

主代理实现并最终验收；sol medium 子代理仅只读审查，未改仓库或操作正式数据。复用 lumos.py 和 notion.py，补充 tests/test_relations.py，同步 AGENTS、README、当前设计、业务/维护协议、TODO 和审查记录。没有新增 CLI 命令、表、依赖或 Notion 属性。

### 已验证行为

- Task.note_ids / Note.task_ids 可从任一端建立、解除关联；只发一个主端属性更新，不覆盖反向页面的其他关系。
- 验证实际绑定库及双向属性配对，要求完整主端/模板/反向关系分页；缺失、截断、单向冒充或重复 ID 拒绝。
- 关系顺序变化不触发额外写入或错误 unknown；规范排序不改原始请求，同键重试仍幂等；关系变化不自行调整项目或递增 Note 版本。
- 只在关系变更、关联创建或 Capture 无写入采用时要求额外关系读取，普通正文整理仍轻量。
- 计划占用涉及的两端页面，Lumos/维护共用检查；同一空间内交叉整列更新被阻止，结案释放。
- 反向新增/解除未同步时不能 verified；独立读回可恢复，不能重复派发。repair 保留原始受影响目标；派发前证据不一致不会进入没有远端请求的 unknown。
- Task/Note 项目内创建自动带入 project_id；全局 Task/Note/Project 无明确归属时留空，即使模板残留项目也不沿用。上下文冲突、无已读项目或把创建上下文用于编辑均拒绝。
- 默认模板创建/填充、旧观察格式、Capture 闭环、Note 版本、证据、幂等与备份测试继续通过。

### 主代理最终执行

Windows / Python 3.13.11，外部统一 90 秒上限：

- `python -m unittest discover -v`：**108 项通过，31.759 秒**，含 12 项关联专项测试。
- `python examples/lumos_demo.py` 和 `python examples/notion_demo.py`：均通过。
- 整组 **37.641 秒**，退出码 0。`git diff --check` 与本地 Markdown 链接检查通过。

### 产物与限制

全部为仓库内可复用能力；无一次性业务操作、无持久临时脚本/JSON。测试在 TemporaryDirectory 生成并清理合成空间及输入，Python 缓存由 Git 忽略；未读取正式空间、未改真实 Notion、未动旧恢复材料。

当前 P0 代码项已完成。真实双向 schema/同步、正式 Capture 补绑和原生 Notion 快速入口仍属 P1 实际使用验收；本轮项目上下文自动归属是 Lumos 接口能力，未修改 Dashboard 按钮或过滤视图。完整读取、语义归属及用户授权由宿主/Lumos 核实；本地在途保护不能消除人工及跨空间远端竞争，不声称跨页事务。

## 2026-12-06：Capture 处理闭环

实现复用 workloom/lumos.py 的绑定、观察、计划、派发、核验及回执，不增加 CLI 命令、数据库表、框架或 Notion 属性。测试集中于 tests/test_capture.py；README、AGENTS、当前设计、业务/恢复协议和 TODO 同步更新。

### 主代理验收范围

在隔离空间使用真实 Workspace/CLI 与 fake connector，验证：

- 原三库可原样补绑 Capture；拒绝换绑、重复数据源和未绑定空 ID 绕过。
- 支持只有标题或无标题有正文的输入；按 Unicode 字符区间覆盖完整输入，拒绝遗漏、无去向无问题、未核验或无关目标回执。
- 分发到 Task/Project/Note 的既有编辑或默认模板创建流程；模板 ready 不算业务完成，丢回复不重复创建。
- 已有内容可独立读回采用；所有映射字段均须相符，人工修改日期、优先级、完成或正文则冲突且不派发。
- 多片段可归同一目标；部分已整理与待澄清可继续接续，已成功目标不必重做。
- 收尾只派发原生 status 属性，保留标题与正文；写前完整比对、写后独立核验，状态相等不能掩盖新增输入。
- 重放不派发；后续目标操作不阻断已派发状态读回。Capture 确定终态后可结案，保留并发输入及人工第三种状态，再重新计划；unknown 不可盲目重试。
- 回执保存目标链接、核验引用和问题；lumos-context 可跨 Workspace 实例恢复相关操作；旧三库接口、维护、证据与备份测试继续通过。

独立 sol medium 子代理执行只读审查，指出并帮助定位范围绕过、同目标多段、并发编辑恢复与空写采用问题；主代理审阅并修改实现及回归测试，执行最终整套验收。子代理未提交代码，未接触正式空间。

### 最终执行结果

Windows / Python 3.13.11，主代理使用外部统一 90 秒上限：

- `python -m unittest discover -v`：**96 项通过，25.566 秒**，含 20 项新增 Capture 测试。
- `python examples/lumos_demo.py`：通过，跨进程默认模板/版本/恢复，fake connector。
- `python examples/notion_demo.py`：通过，显式维护/核验/不重复派发，simulated remote。
- 整组 **30.919 秒**，退出码 0；本地文档链接与 `git diff --check` 检查通过。

### 范围与产物

本轮实现的是可复用业务能力，未执行真实 Capture 整理、正式空间补绑、Notion 写入或视觉验收；这些实际使用检查留在 TODO。无一次性业务脚本，无新增持久临时 Python/JSON。测试在 TemporaryDirectory 生成并自动清理合成输入与空间，忽略 Python 缓存；旧临时恢复材料未动。正式开发记录为本文件、工作流文档、TODO 与 Git 提交。

远端没有跨页面事务；历史目标回执证明当时的分发，语义涵盖、后续内容是否被撤销和实际终态证据仍由 Lumos/宿主核实。未实现后台整理或自动清理，也未增加用户手动填写项。

## 2026-12-06：Notion 核心仓库精简

主代理完成最终验收；两个 sol medium 子代理分别检查旧机制依赖、Notion 重复入口并执行指定代码/测试工作，其中一名交叉复核另一路改动。子代理结论仅作为审查依据，最终取舍、整体验证和提交由主代理负责。

### 删除与保留

| 范围 | 结果 |
| --- | --- |
| v1 本地业务 | 删除主题 validate/commit、任务/问题/结论状态变更、profile/mainline/依赖/提醒/checkpoint 引擎 |
| 旧知识适配 | 删除 planning.py、knowledge.py 与 resume/capture-document/compare-document |
| 重复 Notion 入口 | 删除 notion-bind/notion-plan 的 CLI、Workspace 方法和生产实现；新业务仅 lumos-* |
| 旧演示与文档 | 删除 session/planning 演示、旧规划测试、v1 产品/规划/设计文档；历史实现可查 Git 1277f0c |
| 证据与恢复 | 保留来源精确字节与引用、回执、幂等、并发保护、读回、备份恢复；保留旧主题只读及已登记旧 Task 操作恢复 |
| 数据格式 | schema_version=1、旧表及不可变触发器不变；不迁移或删除正式数据，不增加兼容框架 |

旧 index/topic/history 明确返回 historical_only；status 不再把旧任务/问题计数作为当前工作状态。旧来源/版本/回执引用不改写，旧 commit 命令不可继续写入，但其回执可读取。Notion 的已登记旧计划保留原请求哈希与派发规则，以免升级卡住未结操作。

### 主代理实际运行

Windows / Python 3.13.11，外部统一 90 秒上限：

- python -m unittest discover -v：**76 项全部通过，19.154 秒**。
- python examples/lumos_demo.py：通过；跨进程业务模板创建/填充/版本接续，fake connector。
- python examples/notion_demo.py：通过；跨进程显式维护、独立核验、旧派发不重放，simulated remote。
- 整组耗时 **24.634 秒**，退出码 0。
- 本地 Markdown 链接、git diff --check 及退役命令/调用残留检查通过。

测试减少源于移除旧业务功能及对应测试，并将持久性测试移到保留的 ingest/Notion 路径，非删除失败测试以通过验收。所有测试/演示用 TemporaryDirectory；虚构旧格式直接种入隔离测试库，不保留生产旧写入器。

### 关键保留能力

- UTF-8 BOM、CRLF、Unicode 精确捕获与字符区间；来源/版本/回执哈希核验。
- 同键相同请求重放、异请求或 actor 冲突、并发同键只保存一次。
- 资源后/提交前故障回滚、进程提交前后退出、独立读回失败不报告成功。
- 初始化、备份、恢复拒绝覆盖，恢复完整旧主题和执行记录。
- 旧精确 topic 版本引用仍可作为新 Notion 维护证据；旧回执 version/current_version 不混淆。
- 旧 Task planned 可继续一次派发，unknown 可读回核验，重放/查询不派发；未结旧计划仍阻止同目标新写入。
- 新空间直接 lumos-bind；旧绑定约束范围仍生效；旧写入命令/方法不存在。
- Lumos 匹配、人工修改保护、默认模板、异步等待、语义版本和部分失败修复继续通过。

### 范围与限制

本轮没有读取或写入正式工作空间、真实 Notion 或旧 Lumos 仓库，没有新增持久临时脚本/JSON 或业务材料。测试自行产生并清理隔离临时数据，Python 缓存由 Git 忽略。旧临时文件未清理。Ops 接续记录即本文件、当前 TODO 与提交。

未做真实远端新建、UI 验收、生产空间升级演练或大规模多用户测试；无 schema 迁移，仅以合成旧数据验证格式兼容。遗留基本 Task 恢复代码和旧表有明确保留理由，本轮不将其包装为新框架。跨请求远端竞争窗口仍存在。

## 历史记录

此前 109 项测试与四个演示对应精简前功能；完整输出结论与旧实现见 Git 1277f0c 的本文件。真实 Notion 配置核验历史保留在 notion-20261206-rollout.md、notion-lumos-rollout.md；那些记录不代表本轮重新操作了远端。
