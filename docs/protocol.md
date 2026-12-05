# 数据与操作协议 v1

本文件只描述兼容保留的 v1 本地主题接口。v2 的 Notion 当前业务权威、Ops/Lumos 区分与宿主执行记录见 [Notion 执行协议](notion-protocol.md) 和 [v2 设计](workloom-v2-design.md)。下文“唯一正式存储”仅针对这些本地对象；不得用旧主题覆盖 Notion。v2 执行记录追加到现有 receipts，不迁改旧来源、版本或回执。

规划模型与知识捕获在原有事务协议上扩展，字段和命令见 [规划与知识协议](planning-protocol.md)。SQLite 管理正式工作状态和证据快照；外部知识正文由其指定编辑位置管理，不改变已采用引用。

## 存储与接口

唯一正式存储：工作空间目录下 `workloom.sqlite3`。默认空间由 `--workspace > WORKLOOM_HOME > ~/.workloom/default` 选择。CLI 只传递请求，所有运行载体共用 `workloom.service.Workspace` 的业务 API；不得将底层 `_db` 等私有方法暴露为 Agent 工具。

| 表 | 权威内容 | 修改方式 |
| --- | --- | --- |
| metadata | schema 版本、workspace_id、创建时间 | 初始化一次 |
| sources | 原始 UTF-8 字节、哈希、标题、类型、来源描述、操作者、创建时间 | 只追加 |
| versions | 完整主题快照、版本号、快照哈希、本次操作列表、操作者、创建时间 | 只追加 |
| topics | 当前版本指针及摘要预览/计数 | 提交时原子更新，属于派生索引 |
| receipts | 幂等键、原请求及哈希、目标与回执、操作者、创建时间 | 与业务数据同事务追加 |

原文、版本、回执、元数据带防误更新/删除触发器。它们不能阻止拥有文件写权限的人移除触发器，因此不是安全签名或防篡改系统。时间戳是 UTC ISO 8601；业务日期是明确的 `YYYY-MM-DD`，没有时区含义，不能由系统时间推断实际完成。

## CLI 约定

全局 `--workspace` 放在子命令前。成功输出 stdout JSON，`ok: true`，退出码 0；业务、输入和存储错误输出 stderr JSON，`ok: false`，退出码 2；帮助和版本输出普通文本。进程崩溃或被终止可能没有 JSON，必须通过幂等键恢复。没有自动网络请求或后台 Agent。

| 命令 | 作用 |
| --- | --- |
| init | 初始化新空间；现有空间拒绝覆盖 |
| status | 身份、数量、待处理计数、最近十个回执的索引 |
| index [--limit N --offset N] | 当前主题索引；不返回全量来源和历史 |
| sources [--limit N --offset N] | 来源元数据列表，不返回原文 |
| topic ID [--version N] | 当前或指定不可变快照及哈希 |
| history ID [--limit N --offset N] | 版本元数据，最新优先 |
| source ID [--start N --end N] | 精确原文区间、来源哈希和可直接引用的 ref |
| ingest --file F --title T --kind K --origin O --actor A --key K | 原文固定保存；返回可验证回执 |
| validate --file F | 只预检变更，不产生版本或回执 |
| commit --file F --actor A --key K | 重新验证并原子写入单个主题 |
| receipt --key K | 独立读取回执并核验不可变目标哈希 |
| backup --to F | 一致性备份到新文件，拒绝覆盖 |
| restore --from F | 恢复至未初始化空间，保留原空间身份 |

actor 是 1–200 字符的审计标签，不是鉴权凭据。key 是工作空间内全局唯一、区分大小写的 1–200 字符字符串；建议 UUID 或带稳定业务前缀的 UUID。成功记录永久保留，不设幂等过期窗口。不同写入类型也不能共用同一个 key。

列表每页默认 20、上限 100；分页是每次读取时的视图，其他写入可能改变下一页，首版不提供跨页快照游标。source 默认读取 8000 字符、单次上限 32000，返回 `next_start`。来源 ID 和条目 ID 由 ASCII 字母数字及 `_.-` 组成，最长 80，首字符必须是字母或数字。

## 原文与引用

来源 kind：`conversation` 用户可见对话捕获、`document` 资料、`feedback` 新反馈、`agent_note` Agent 自己生成的记录。`origin` 如实描述捕获范围和出处，是审计信息，不证明作者身份。原始 UTF-8 BOM 和 CRLF 也保留在字节与字符计数中，UTF-8 文本最多 4 MiB。不自动抓取链接，不执行正文命令。

引用只有两种形式，字段不得增减：

```json
{"type": "source", "id": "src-...", "start": 0, "end": 20}
```

`start/end` 是解码后的 Unicode 字符半开区间 `[start,end)`，不是 UTF-8 字节、UTF-16 单元或行号；必须非空且在原文范围内。建议直接使用 source 返回的 ref，或用 Python `len` 计算，避免 JavaScript 对 emoji 的长度差异。

```json
{"type": "topic", "id": "release", "version": 2}
```

主题版本必须已经存在，不能写 `latest`，不能指向尚待提交的自身新版本。此引用指向整个不可变版本；引用原话优先使用 source 区间。引用校验仅保证形式、存在性、区间和哈希；语义支持程度与真实性由 Lumos 核查，不会从模型断言生成“已认证事实”。

## 提交结构

```json
{
  "topic_id": "release",
  "expected_version": 0,
  "title": "首版",
  "operations": [
    {"op": "set_summary", "text": "当前摘要", "refs": [{"type":"source","id":"src-...","start":0,"end":20}]}
  ]
}
```

创建时预期版本为 0，title 必填；已有主题的 title 不在首版更新范围，请省略。未知字段会拒绝，不默默忽略拼写错误。每次 1–200 个操作，每处 refs 必须有 1–100 条精确引用；空操作不能产生版本。全部操作成功才能提交。主题内条目 ID 稳定且不复用，引用关系以 ID 为准。

| op | 必填业务字段 | 可选字段/规则 |
| --- | --- | --- |
| set_summary | text, refs | 替换当前摘要，旧摘要在旧版本中保留 |
| add_claim | id, kind, text, refs | kind 为 fact/paraphrase/inference/suggestion/decision |
| supersede_claim | id, kind, text, refs, supersedes | 新 ID 替代一个 active 旧结论；旧条目变 superseded 并记录 superseded_by |
| add_task | id, title, refs | status, depends_on, original_due_on, planned_for, follow_up_on, completed_on, completion |
| update_task | id, changes | changes 必须含 refs；可改任务字段，但不能改 id 和 original_due_on |
| add_question | id, text, refs | needs_user_decision 默认为 false；初始状态 open |
| answer_question | id, text, refs | 仅 open 问题，显式变 answered，保留原问题 |
| reopen_question | id, reason, refs | 仅 answered 问题；旧答案保留在历史版本 |

任务默认 `status: todo`、`depends_on: []`，日期与 completion 默认 null。状态为 `todo / doing / blocked / done`；依赖必须存在于同一主题、不能自依赖或成环。允许在同一提交中新建依赖目标。依赖是规划关系，**不会自动推进或阻止完成状态**；完成必须由明确证据判断。

| 日期字段 | 含义 |
| --- | --- |
| original_due_on | 初次记录的明确约定截止日期；无明确约定填 null，不用内部计划猜测 |
| planned_for | 内部计划日期，可随安排调整 |
| follow_up_on | 跟进/复核日期，不等于完成 |
| completed_on | 实际完成日期，只允许 done 状态有值 |

首版不原地重写 original_due_on。后续约定变化用带来源的新决定记录，并更新计划；原约定与历史仍保留。若原始录入本身有误，保留更正依据并新建正确任务，首版暂不提供删除/作废任务入口。

完成任务示例：

```json
{
  "op": "update_task",
  "id": "build-cli",
  "changes": {
    "status": "done",
    "completed_on": "2026-12-02",
    "refs": [{"type":"source","id":"src-...","start":0,"end":20}],
    "completion": {
      "reason": "用户确认验收完成",
      "refs": [{"type":"source","id":"src-...","start":0,"end":20}]
    }
  }
}
```

从 done 重开任务必须显式改状态，并将 completed_on 与 completion 一起设为 null；旧完成信息仍在历史版本中。新增反馈只增加来源，绝不自动关闭问题或完成任务。

## 回执、冲突和失败恢复

回执包含 `receipt_id / key / workspace_id / request_hash / actor / created_at / operation / sha256 / ref`，以及来源 ID 或主题 ID 和版本。`verified: true` 只在用独立连接核验持久目标后添加，不存成永久“已验证”旗标。提交回执还带查询时的 current_version。重试返回 `replayed: true`，其目标版本可能已经不是当前版本。

写事务顺序：取得有限等待的写锁 → 查幂等键 → 检查 expected_version → 校验所有操作与引用 → 写不可变版本和当前索引 → 写回执 → COMMIT → 关闭连接 → 新连接核验回执与目标。不同主题也通过 SQLite 写锁串行提交，默认锁等待 5 秒。

| 错误 code / 情况 | 恢复方式 |
| --- | --- |
| version_conflict | 读取 actual_version 对应主题和历史，重新讨论/合并后使用新 key；没有 force 模式 |
| idempotency_conflict | 原 key 已绑定另一请求，先查原回执；新操作选新 key |
| validation / forbidden | 修改输入；未产生业务版本或成功回执 |
| busy | 等竞争写入结束后，有限次数原样重试同一 key |
| verification_failed / 输出丢失 / 进程终止 | 可能已提交，先 receipt --key 或原样重试；确认前不得声称已保存 |
| not_found（查回执） | 当前没有此成功记录；确认空间正确后可以原样重试 |
| integrity / schema / storage | 停止写入，核查空间与备份，不直接修数据库或删除记录 |

失败发生在 COMMIT 前：SQLite 回滚整个事务；失败发生在 COMMIT 后：写入与回执都保留。没有部分主题快照。原文固定和主题提交分别独立，故可能存在尚未被主题引用的原文，这是可恢复状态。

备份和初始化使用同目录临时文件，验证后原子、拒绝覆盖地发布：Windows 使用其原生排他重命名，POSIX 使用硬链接，不使用可能覆盖目标的 POSIX rename。只支持本地文件系统，POSIX 文件系统必须支持硬链接。遗留 `.workloom-*.sqlite3` 临时文件不是正式工作空间，不应由 Agent 自动当成已提交数据。恢复检查 SQLite 完整性、外键和 schema；业务目标哈希在读取回执时再核验。备份与恢复没有业务幂等回执，成功返回 verified 表示快照检查完成，若输出丢失先检查目标，勿盲目覆盖。

读取连接也以已有文件的读写模式打开，以便 SQLite 在进程异常退出后恢复热回滚日志；恢复和格式检查后设置 query_only，只允许业务读取。工作目录因此需要写权限，首版不提供只读介质模式。

## 未来适配边界

外部 Agent 当前通过 CLI 访问；未来内置 Codex 可以调用同一 Workspace API，或由很薄的工具服务包装这些方法。适配器负责执行载体身份、用户授权传递、输入捕获和展示；不能另建任务库、跳过 expected_version/refs/key，或向模型开放 SQL。高影响操作目前全部拒绝，将来必须先设计业务层授权检查再添加入口，不用 actor 字符串代替授权。
