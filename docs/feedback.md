# Lumos → Ops 问题反馈

反馈是 Workloom 的产品/执行问题记录，不是用户 Task、Project 或新的知识库。复用当前明确工作空间的 sources 和不可变 receipts，不建表、不迁移、不向 Notion 写入，不发送消息。由对话触发登记和处理，没有后台收件或自动修复。一次问题经历（episode）直接保存在同一反馈的事件历史中，不另建一套机制。

## 何时记录

执行报错、核验 unknown、规则与实际任务冲突、重复绕路或用户指出体验缺陷时，Lumos 先保留原证据，再登记反馈。已存在同一问题时读取原反馈并追加观察，不重复建单。原操作仍按 notion-operation 恢复；反馈不是解锁或绕过校验的入口。

先保存实际收到的输入/工具返回到源码外 UTF-8 文件并 ingest；用户反馈原文可用 kind=feedback，对用户授权仍单独保留 conversation。Lumos 的归纳、复现分析和恢复说明必须用 agent_note，不能冒充用户原话。精确引用使用 source 返回的 ref。截图只能支持“用户报告了这个现象”，不能冒充完整远端响应或复现证据。

## 入口与记录

全部命令前加 `python -m workloom --workspace <明确路径>`；不因要记录反馈自动初始化或猜测正式空间。

| 命令 | 用途 |
| --- | --- |
| feedback-report --file JSON --actor A --key K | 新问题；K 同时是稳定 feedback_key |
| feedbacks [--state open/in_progress/resolved/deferred] --limit N --offset N | 按最新事件倒序分页；next_offset=null 才读完 |
| feedback --key K | 最新状态、原报告、最新处理说明及 event_keys |
| feedback-update --file JSON --actor A --key EVENT_KEY | 带 expected_version 追加处理事件；可重新打开 |
| receipt --key EVENT_KEY | 核验某次事件；不等于反馈最新状态 |

新报告的 JSON 字段：

```json
{
  "title": "正文写入成功后，读回比较仍不一致",
  "expected": "独立读回后能区分展示差异与内容丢失",
  "actual": "操作保持 unknown；目前只有用户报告，尚未复现",
  "impact": "页面可见不等于完成核验；不能报告全部完成",
  "next_step": "读取原操作及写前/写后原始响应，比较最小差异；不重发",
  "refs": [{"type":"source","id":"实际来源 ID","start":0,"end":100}],
  "operation_key": "已存在的相关 Notion 操作键，可省略"
}
```

这是格式示例，引用与操作键必须替换成实际值；报告允许没有 Notion 操作（例如规则或使用体验反馈）。operation_key 一旦提供必须是本空间的现存操作。预期、实际、影响、下一步必须具体；不明信息直接写尚未确认，不编造错误栈、页面 ID 或成功记录。复现步骤和产物位置可放在 actual/next_step，详细原文保存在引用中。

处理事件：

```json
{
  "feedback_key": "原报告键",
  "expected_version": 1,
  "state": "in_progress",
  "note": "已定位触发条件；下一步补隔离回归测试。",
  "refs": [{"type":"source","id":"本次调查记录 ID","start":0,"end":100}]
}
```

状态：open 待处理；in_progress 处理中；resolved 已解决；deferred 暂缓。每次更改记录理由和证据，重新打开也用新事件，历史不删。resolved 必须说明已验证结果与未覆盖范围；deferred 写清原因和恢复条件。引用只证明证据存在，Ops 必须检查其内容是否真的支持结案，程序不会认证自然语言结论。

Lumos 默认 actor=agent:lumos:codex，Ops 用 agent:ops:codex；只是审计标签。稳定键、相同请求重试、独立读回沿用证据协议。版本冲突先重读；重放旧报告会返回旧 open 事件，因此接续必须再用 feedback 查最新状态。verified=true 仅表示本地记录保存并核验；remote_verified 始终 false，dispatch 始终 false。关闭反馈绝不改变 Notion 操作的 unknown/锁定状态，也不代表真实页面已修复。

## Ops 如何接续

在用户明确的空间读取反馈索引，按分页检查 open/in_progress，必要时查看 deferred；用 feedback 和 receipt/source 读取完整依据。有 operation_key 时还须读当前 notion-operation。技术归因与脱敏后的修复方案进入仓库设计/验收记录；真实业务正文、原始响应及页面 ID 保留在源码外。Ops 完成代码修复后记录实际测试，反馈可以注明“代码已修复，真实操作待核验”；若真实问题尚未解决，不把整项置 resolved。

没有明确正式空间时，Ops 可先把脱敏问题记入仓库 TODO 并开发，明确尚未登记到空间反馈。不能只在聊天说“已反馈”，也不能声称后台 Ops 已收到。向用户回报 feedback_key、当前状态、空间路径和下一步。
