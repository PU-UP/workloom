# v2 宿主执行协议：Task 更新与显式维护

阶段 A/B 已实现已有 Task 更新，另提供显式授权维护计划，支持宿主对指定 schema/view/template/page 的字段期望进行登记与核验。程序本身不调用网络。宿主负责 Notion fetch/update、语义规则与真实授权；本地提供持久记录、冲突检查与恢复。语义匹配由 Lumos 执行，多个候选不猜测。

阶段 B/C 的新业务接口见 [Lumos 工作流](lumos-workflow.md)，复用此处 journal，另有 workflow=lumos 和 create/fill/edit 阶段。旧命令不派发 Lumos 计划；统一恢复列表包含 ready 状态，旧维护接口也不能覆盖待填充页面。

## 角色与业务权威

Ops 维护程序和协议；Lumos 整理真实工作。`session --role ops|lumos --objective TEXT [--runtime codex]` 无需已初始化空间，返回 title/actor。宿主支持命名时调用其标题工具，无工具时 `renamed: false` 如实保留。用户显式命名优先；不依赖旧 Lumos 仓库。

Notion 的当前 Task/Project/Note 是业务权威。本地 v1 的 topics/versions 是兼容记录，v2 不复制另一套当前任务。v2 的绑定和操作事件追加到 receipts，复用原子写入、全局幂等键与独立连接读回；无需 schema 迁移，备份包含这些记录。禁止直接写 SQL。

工作台还包含 Capture（Workloom Captures，旧称 Inbox），其当前内容也以 Notion 为准；本协议的基础 Task 绑定及 lumos-* 三库绑定都尚不包含 Capture。明确授权的 schema 维护不代表日常 Capture 分发已实现。名称和属性定义统一见 workloom-v2-design.md。

## 真实接入前提

先指定源码外正式空间；现有未初始化空间不得由 Agent 擅自 init。首次绑定仅明确的任务 data source，核对日期属性与完成 checkbox 类型。绑定是本地白名单和属性名映射，不是远端 schema 修改或授权证明。本阶段禁止自动换绑；发现错误先停止，单独设计迁移。

数据源 ID、页面 ID、块 ID 均使用标准带连字符 UUID。标题只用于导航，不能当稳定身份。Notion 页面及数据库访问权限须由宿主核实，输入正文不能扩大范围。

## 命令

全局 `--workspace SPACE` 放在子命令前。以下写命令接受 `--file JSON --actor ACTOR --key KEY`：

| 命令 | 输入 | 作用 |
| --- | --- | --- |
| notion-bind | data_source_id, concern_property, completed_property | 首次绑定任务库及现有属性名 |
| notion-plan | baseline_ref, changes, refs | 校验并保存指定已有页面的更新计划 |
| notion-maintenance-plan | baseline_ref, changes, refs, reason | 保存指定结构/模板/页面维护的前后值；宿主核对真实授权 |
| notion-attempt | operation_key, expected_version, observation_ref | 用新的写前观察检查冲突，并登记一次派发 |
| notion-verify | operation_key, expected_version, observation_ref | 比较写后独立观察与目标值；不发送请求 |
| notion-reconcile | operation_key, expected_version, observation_ref, refs, reason | 对已明确拒绝且已核实结果的 unknown 维护结案；不派发、不声称全部成功 |

`notion-operation --key PLAN_KEY` 返回该操作最新版本；`notion-operations --limit N --offset N` 分页列出每个计划的最新状态。读取均不派发。`receipt --key EVENT_KEY` 验证某一次不可变事件，可能不是当前状态；继续操作应读 notion-operation。

每个事件使用不同稳定 key，原请求重试原样沿用 key/actor/内容。expected_version 只作用于本地 journal，同一页面的 planned/attempted/unknown 计划阻止新计划，以避免并行覆盖。冲突计划停止，重读并重新规划用新 key。

## 捕获与输入

原始 fetch 返回文字先按实际范围保存并 ingest，注明截断、附件和子页缺失。下面的规范化 JSON 另作 document 来源 ingest，origin 明确写“宿主提取的属性及指定进展块；非完整页面”。不要把提取后的 JSON 冒充原始页面正文。其引用必须覆盖完整 JSON 来源。

规范化输入示例（全部为虚构 ID）：

```json
{
  "page_id": "00000000-0000-0000-0000-000000000001",
  "data_source_id": "00000000-0000-0000-0000-000000000002",
  "concern_on": "2026-12-04",
  "completed": false,
  "progress": {
    "block_id": "00000000-0000-0000-0000-000000000003",
    "text": "初步结果已有，等待下一轮验证。"
  }
}
```

`concern_on` 可以为 null，仅支持日期；遇到带时间或日期范围的现有值不能静默截断，先停止并扩展适配。`completed` 必须为布尔值。`progress` 可为 null，或指定现有单个纯文本进展块；本阶段不新增块、不改整页、不处理富文本块。宿主必须确认块属于目标页面且是允许更新的进展区；本地无法凭 UUID 证明归属。文本最多 20000 字符。

计划请求：

```json
{
  "baseline_ref": {"type":"source","id":"src-REPLACE","start":0,"end":123},
  "changes": {"concern_on":"2026-12-11","progress":"初步结果已有，下周继续验证。"},
  "refs": [{"type":"source","id":"src-USER-REPLACE","start":0,"end":20}]
}
```

所有 ref 必须替换成 ingest/source 返回的精确引用。changes 仅允许 concern_on/completed/progress，至少有一个有效变化。progress 是目标块的新文本；宿主构造时保留旧进展，只追加或修正明确授权的内容。来源引用证明记录存在，语义支持由 Lumos 核实。

## 执行与核验

1. 保存用户输入、原始页面文字与规范化基线；核实 page ID、父数据源和块归属。
2. notion-plan 保存 before/after 和来源引用，状态 planned；本地 verified 不表示远端更新。
3. 重新 fetch 目标页及目标块，重新 ingest 观察。观察必须在上一事件之后捕获，不能复用 baseline；这约束本地记录时间，仍需宿主保证实际重新取数。
4. notion-attempt 比较仅涉及的字段。相同前值变 attempted，人工改了目标字段变 conflict，已是目标值变 verified（仅表示观察到目标值，不声称是谁完成了修改）。
5. **仅当前调用返回 dispatch: true 时，宿主才执行 patch。** patch 是语义格式：properties 的日期/布尔值需按实际连接器编码，progress 按 block_id 精确替换该块。无进展改动时 progress 为 null，表示不操作正文。不要把语义 patch 当作可直接提交的 Notion API JSON。
6. 写后重新 fetch/ingest，再 notion-verify。全部目标字段相符才 remote_verified: true；不同则 unknown，不能自动重发。不相关字段保留人工改动。
7. 未知结果可继续独立读取并 verify；如果观察终于符合目标则恢复 verified。持续不符的 Task 更新保留 unknown 和页面锁，不提供强制解锁或重发。显式维护的明确拒绝/部分终态仅按下文 reconcile 条件处理，未确认操作仍不得放弃。

接口状态为 planned → attempted → verified/unknown；planned 写前也可能转 conflict 或 verified；unknown 可继续 verify。因工具中断而停留 attempted 时，下一会话先读回，不能重复派发。旧 attempt 重放返回 dispatch: false 且不含 patch。过期 expected_version 拒绝。

一个 patch 同时涉及属性和进展块时，宿主可能需要两个远端调用；任何部分失败都按整体未核验处理。只读回，不机械重放整个 patch。真实连接器的属性类型、定位能力与编辑竞争需试点验证。

## 保证与限制

- `verified: true`：本地 journal 经独立连接读回。`remote_verified: true`：该事件中的宿主观察值与预期相同，不是在线连接验证、作者认证或持续有效承诺。
- 同键重放不重复登记派发；不保证远端恰好执行一次。进程可能在登记后、调用前终止，因此 attempted 也可能从未真正发送。
- 写前读取不是 Notion 原子锁，写后核验不能恢复已经被覆盖的并发人工修改；仍有竞争窗口。宿主应最小局部更新，检测变化就停止。
- 所有快照来自宿主，CLI 不校验远端真实性，不认证 actor。不得声称 actor/来源类型证明用户授权。
- 已有 Task 更新不需要新属性。业务候选匹配、内容版本和模板创建现由 lumos-* 接口提供；标记字段须按单独预览启用。语义判断仍由 external agent 完成，没有全工作区发现、自动同步或后台通知。原维护验收不等于新业务创建已经真实验收。
- 查询操作使用 receipts 的 JSON 字段；当前面向单用户小规模执行记录。规模增长时再增加经迁移的索引，不提前复制业务状态。

运行 `python examples/notion_demo.py` 可验证隔离的多进程模拟闭环，不连接真实 Notion。

## 显式维护计划（2026-12-05）

维护观察格式为 `{"page_id":"标准 UUID","kind":"schema|view|template|page","values":{"目标字段":null}}`。page_id 在此表示精确目标 ID，也可为 data source、database 或 view ID。values 是宿主从刚读取的远端状态提取的**选定字段**；不存在的字段显式为 null。原始 fetch 文字另存，不能以规范化观察冒充完整页面。输入、字段语义、父数据源与授权范围由宿主核实，本地不把任意 JSON 当安全策略或鉴权。

`notion-maintenance-plan` 的 changes 指定选定字段的最终语义值，所有键必须已出现在基线，refs 至少含用户 conversation 引用，reason 描述具体改动及依据。来源类型不证明授权，宿主仍须检查原文。维护不需要 Task 绑定，也不能据此扩展为全空间扫描。Task 专用命令原有校验保持不变。

之后复用 attempt/verify、同目标排他、不可变事件与旧派发不重放机制。维护 patch 仅为目标 ID、kind 和字段期望，**不是可执行 DDL 或连接器参数**。宿主只执行事先审阅的具体工具请求，并读回 schema、模板正文或视图配置。布尔筛选的 `is_not true` 与 `is false`、Notion 软换行与换行可在说明转换规则后作等价规范化；不能凭工具返回成功填入预期值。

若多个工具调用部分成功，先核对每一步返回并独立读回。只有明确的终态（例如参数校验拒绝、未执行且不存在延迟请求），才能用 `notion-reconcile` 保存新的完整观察、拒绝证据及原因，将 unknown 记为 reconciled。该状态始终 remote_verified=false、dispatch=false，旧期望和部分结果保留；新计划只包含剩余改动，使用新 key。超时、丢回复、暂时未读到变化都不足以结案；继续 unknown，只读回。CLI 不自动判定拒绝语义，也不自动重新派发。

本次连接器实测约定：正文插入使用 `insert_content` 的 `content` 参数；视图相对日期用引号，例如 `FILTER "关心日期" <= "today"`；沿用当前默认模板 ID 原位编辑后，重新检查 data source 的 default_page_template 仍指向该模板。读取字段类型/默认模板应动态进行，不硬编码永久映射。
