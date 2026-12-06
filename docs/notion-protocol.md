# Notion 维护与执行恢复协议

日常 Task/Project/Note 匹配、整理、新建只走 [Lumos 工作流](lumos-workflow.md)。本模块保留显式授权维护、统一 journal 读取，以及已登记旧 Task 操作的恢复；不再提供 notion-bind / notion-plan。

Notion 的 Task/Project/Note/Capture 是当前内容权威；本地 sources/receipts 保存证据与执行过程。Capture 分发及状态收尾使用 lumos-*，维护工具不能绕过其逐段目标核验。当前对象定义见 [v2 设计](workloom-v2-design.md)，来源、备份与幂等规则见 [证据协议](protocol.md)。

Task—Note 关联也使用 lumos-*；本地未结关系操作同时占用主页面和受影响的反向页面。维护计划共用这一检查，不能与关系写入交叉覆盖；这只是同一工作空间内的保护，不是远端事务或跨空间锁。

## 命令与职责

全局 --workspace 在子命令前。写命令接受 --file JSON --actor A --key K：

| 命令 | 输入与作用 |
| --- | --- |
| notion-maintenance-plan | baseline_ref、changes、refs、reason；记录指定 schema/view/template/page 的具体维护期望 |
| notion-attempt | operation_key、expected_version、observation_ref；新观察校验后登记一次派发 |
| notion-verify | 同上；独立读回判断结果，不发送远端调用 |
| notion-reconcile | 再加 refs、reason；明确拒绝且独立核实的 unknown 维护结案，不派发、不表示原请求成功 |
| notion-operation --key K | 读取一个计划的最新状态，不派发 |
| notion-operations --limit N --offset N | 分页列出每个计划最新状态，包含 Lumos 及旧 Task 计划 |

Lumos 计划只能经 lumos-attempt/verify/repair；旧维护入口不能派发或修复它。两类入口共享目标排他，不能越过对方的 planned/ready/attempted/unknown。各事件有自己的稳定 key，原请求原样重试；expected_version 约束本地操作版本，不是 Notion 条件写锁。

## 维护观察与流程

先保存实际原始工具返回，再单独保存宿主规范化观察。后者引用必须覆盖完整 document 来源：

```json
{
  "page_id":"00000000-0000-0000-0000-000000000001",
  "kind":"schema",
  "values":{"schema":{}}
}
```

page_id 为精确目标 UUID，也可表示 data source/database/view；kind 为 schema/view/template/page。values 是本次选定的完整字段期望，缺失值显式 null；不得以规范化 JSON 冒充完整原始页面。标题不用于稳定身份，不扫描全工作区。

计划 changes 的键必须存在于基线，refs 至少有实际 conversation 来源；reason 说明具体范围。来源存在不证明授权，宿主核实用户原意和目标。真实 schema、view、template 维护须已展示具体方案并在用户授权内。

流程：维护计划 → 新 fetch/捕获 → attempt → 仅本次 dispatch=true 时执行审阅过的远端调用 → 保存原始返回 → 独立 fetch/捕获 → verify。patch 是维护期望，不是可直接运行的 DDL；宿主承担实际工具参数及语义正确性。

- 写前只比较计划涉及字段，第三种值为 conflict，不覆盖用户更新。
- 同键重放、receipt、operation、verify 不派发。
- 部分成功/超时/未知先保持 unknown，只核对实际远端，不能盲目换键重复写。
- reconcile 仅处理有明确终态证据的 unknown 维护；结案后剩余改动另建计划。超时和暂时查不到内容不满足条件。
- 日期/软换行等等价规范化需说明真实依据，不允许拿期望值替换观察值。

verified=true 是本地回执核验；remote_verified=true 是本次宿主观察匹配。写前重读与写后核验不能消除两次请求间的人工编辑竞争，不保证远端原子性。

## 升级前旧 Task 操作恢复

旧 notion_bind 和 notion_plan 回执不改写、不删除。旧绑定仍用于约束首次 lumos-bind 的 Task 范围；已有绑定不可自动换绑。新空间直接 lumos-bind，不需旧 Task 绑定。

已经登记的旧 Task planned 操作可经 notion-attempt 校验后派发一次；attempted/unknown 只能继续核验，重放不会再次派发。旧请求哈希、键和记录格式保持不变，避免升级造成重复执行或卡住同目标的新计划。新操作不再有旧 plan/bind 创建入口。

旧操作 readback 仍使用它原先的完整格式：page_id、data_source_id、concern_on、completed、progress；progress 为 null 或包含 block_id/text。原绑定限定数据源，旧 plan 的字段名映射和目标不猜测。优先用 notion-operation 读取实际记录，再构造新观察。

不能把旧 planned 改写为新 Lumos 计划后直接重试。结果不明继续查远端；没有证据时说明阻塞，不强行解锁。旧终态可通过 receipt/operation 查询，旧 topic 引用仍可精确核验。

## 验收与边界

运行 python examples/notion_demo.py 验证维护计划、冲突、核验和重放；使用隔离空间与模拟远端。真实凭据、参数和快照留源码外。本协议无后台监听、全工作区发现或跨库原子事务；actor 是审计标签而非鉴权。
