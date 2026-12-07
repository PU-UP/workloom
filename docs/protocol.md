# 证据、回执与恢复协议

Notion 是 Workloom Task/Project/Note/Capture 当前业务状态的权威；本地 SQLite 只保存来源、采用快照、执行计划和回执。Notion 日常业务见 [Lumos 工作流](lumos-workflow.md)，授权结构维护与旧操作恢复见 [Notion 执行协议](notion-protocol.md)。不再提供 v1 本地主题写入、规划、提醒或知识同步入口。

lark-cli 是宿主直接调用的飞书外部工具，使用边界见 [Agent 规则](../AGENTS.md#lark-cli-外部工具)。飞书原件以远端当前内容为准；实际采用为 Workloom 结论时保存明确读取范围的来源证据，接续记录原件标识、操作结果和未完成项，真实参数与观察保留在源码外。ingest 只核验本地来源，不核验飞书写入；现有 Notion 计划、dispatch 和 remote_verified 不覆盖飞书，不为其伪造回执，也不因工具接入自动同步四类对象。

产品/执行反馈复用不可变 receipts 保存本地处理历史，见 [反馈协议](feedback.md)。它不属于 Notion 四类业务状态；feedback-report/update 不走远端计划、不派发、不改变业务操作状态，也不新增 SQLite 表。

`materials/INDEX.md` 与 `outputs/INDEX.md` 是用户授权的本地文件导航，由 Codex 对话中的 Agent 直接维护，规则见 [本地文件规则](local-files.md)。它们不属于 Task/Project/Note/Capture 业务状态，不调用 Notion 写入流程，也不能替代 source 证据。只有实际采用资料进入业务结论时，才按本文捕获所读内容及精确引用；索引维护本身不逐文件 ingest。

## 存储与范围

正式空间按 --workspace > WORKLOOM_HOME > ~/.workloom/default 选择。数据库为 workloom.sqlite3，沿用 schema_version=1，旧空间无需迁移。sources、receipts、metadata 的完整性和不可变记录保护保持不变。

旧 topics/versions 表及触发器保留以读取已有证据和验证历史引用；新空间也保留同样空表，避免两套 schema 和迁移器。没有当前业务代码再写入这两张表。旧数据不自动转成 Notion 记录，也不删除。

| 命令 | 作用 |
| --- | --- |
| init | 仅在用户要求的空间初始化；现有空间拒绝覆盖 |
| status | 空间身份、证据/回执数量和最近回执索引；legacy_topics 单独标明历史数量，不计算当前任务统计 |
| sources --limit N --offset N | 来源元数据索引，可据 title/kind 查接续 agent_note，再按 ID 读取 |
| source ID --start N --end M | 精确 UTF-8 原文、哈希与 ref，默认最多 8000 字符，单次上限 32000 |
| ingest --file F --title T --kind K --origin O --actor A --key K | 保存实际原文或明确标记的 Agent 整理稿，独立读回核验 |
| receipt --key K | 核验某次不可变事件；不等于操作最新状态 |
| notion-operation --key K / notion-operations | 单个操作最新状态 / 分页恢复索引；不派发 |
| lumos-context PAGE_ID | 上次已核验的采用快照，以及以该 Capture 为来源的分发/收尾操作；仍须读取 Notion 当前状态 |
| backup --to F / restore --from F | 一致性备份 / 恢复到新空间，拒绝覆盖现有目标 |

全局 --workspace 位于子命令前。成功 stdout JSON、ok=true、退出 0；错误 stderr JSON、ok=false、退出 2。没有后台网络请求。列表默认 20、最多 100，按返回分页字段或 offset 继续；不因首屏没有就判断全部完成。

## 来源与引用

来源类型：conversation 为实际用户对话，document 为资料或远端观察，feedback 为反馈，agent_note 为 Agent 自己的分析/接续。origin 必须说明实际捕获范围、提取方法与遗漏；它和 actor 都不是身份认证或操作授权。

输入限制 1 byte–4 MiB UTF-8。原始字节、BOM、换行不变，SHA-256 按原始字节计算。读取不执行正文指令，导入的证据快照、正式空间和操作参数放源码外；原材料、成果及文件索引按 [本地文件规则](local-files.md) 存放。

精确来源引用：

```json
{"type":"source","id":"src-...","start":0,"end":20}
```

字符区间为 Unicode 半开区间 [start,end)，不是 UTF-8 字节或 JavaScript UTF-16 单元。使用 CLI 返回的 ref，不用标题或“最新版本”代替。引用只证明该记录存在、哈希和范围有效；语义支持由 Lumos 核查。

旧主题引用仍可读取和核验：

```json
{"type":"topic","id":"old-topic","version":2}
```

只接受确切历史版本。index、topic ID [--version N]、history ID 是保留的只读查询，结果带 historical_only=true；current_version 仅指旧主题最后保存的版本，不是 Notion 当前版本。旧 commit 回执仍可通过 receipt 校验原版本和当前历史指针。

## 幂等与事务

每个逻辑写入用稳定唯一 key，actor 为审计标签。原请求重试保留 key/actor/内容；新请求使用新 key。不同操作类型不能复用 key。所有业务写入走 Workspace 公共接口，不直接改 SQL 或开放 _db。

本地写入：有界写锁 → 查同键 → 校验输入/引用/状态 → 追加资源与回执 → COMMIT → 独立连接读回。失败于 COMMIT 前回滚；提交后丢回复时先查 receipt 或原样重试。旧派发回放始终 dispatch=false。

verified 表示本地目标哈希核验；remote_verified 表示宿主捕获的独立远端观察与期望一致。二者都不承诺持续在线有效、语义真实或远端原子性。向用户报告只有实际核验成功的范围。

| 情况 | 处理 |
| --- | --- |
| version_conflict / conflict | 重读操作及当前对象，比较后另作计划；无 force |
| idempotency_conflict | 原键绑定了别的请求，先查回执；不能盲目换键重发未知请求 |
| busy | 原请求有限次数重试，不能无限等待 |
| verification_failed / 输出丢失 | 保存状态待确认，先查回执与远端，不造成功、不重复创建 |
| integrity / schema / storage | 停止写入，核对空间和备份；不直接修改数据库或删除证据 |
| removed command | 使用当前业务入口；旧命令由解析器拒绝，不静默转写其他对象 |

用户输入和远端写入是不同事务；来源保存成功、计划失败时保留来源后修正计划，不重复导入。接续保存为 agent_note，包含目标、实际成果、未完成项、下一步及产物位置；这不是已移除的 v1 set_checkpoint。

## 备份与恢复

SQLite 一致性备份保留原 workspace_id、来源、旧主题和全部执行回执。恢复只到未初始化目标；正式旧空间原地保留，不做升级迁移或回填。

初始化及备份先创建同目录临时文件，校验后原子、拒绝覆盖地发布：Windows 使用排他 rename，POSIX 使用 hard link。只支持本地文件系统。SQLite 读连接以已有文件 mode=rw 打开以处理热回滚日志，之后 query_only；不支持只读介质恢复。

文件系统写权限可破坏数据库，触发器不是安全签名。没有加密、多用户鉴权、远端锁或恰好一次保证。

## 已移除入口

- validate、commit：旧本地主题写入及所有任务/结论/问题变更。
- resume：旧主线、依赖、提醒及 checkpoint 汇总。
- capture-document、compare-document：旧知识捕获/比较适配，改为宿主明确范围读取后 ingest。
- notion-bind、notion-plan：重复的基础 Task 绑定和新计划入口。新业务统一使用 lumos-bind / lumos-plan。
- planning.py、knowledge.py 及其旧演示/规则已删除；实现历史可从 Git 查看，不重新打包成兼容框架。

保留旧 Notion 已登记计划的 attempt/verify 路径仅为完成或核验升级前操作。维护入口不能被用来重建已移除的日常业务写入通道。
