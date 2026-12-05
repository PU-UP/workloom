# 规划与知识协议

本文为 v1 兼容协议；其 project/profile 与多日期校验不是 v2 Notion 工作线模型。v2 使用 [工作线设计](workloom-v2-design.md) 与 [宿主执行协议](notion-protocol.md)，不自动把旧任务映射成 Notion 当前状态。

所有操作放入既有 `operations`，仍使用 expected_version → validate → commit → receipt → topic。没有新数据库表，不重写旧快照；无 profile 的旧主题保持可用。下面全部示例使用虚构内容，精确 refs 必须替换为实际来源返回值。

## set_profile

操作字段：`op, profile, refs`。profile.kind 创建后不可更换；其余字段按类型全量提供，未知字段拒绝。

| kind | 必填字段（除 kind） |
| --- | --- |
| mainline | outcome, acceptance, status, priority, confirmed_on, decision_id |
| project | outcome, acceptance, scope, status, decision_id |
| architecture | scope, current, target, interfaces |
| knowledge | scope, statement, stage |

一般字段是非空文本；interfaces 是最多 100 个非空字符串；priority 是 >=1 的整数；confirmed_on 是 YYYY-MM-DD；知识 stage 为 candidate / reusable / review。

主线/项目 status 为 planned / active / paused / done。decision_id 指向本主题 active decision，且必须直接引用 conversation 来源。改变 profile（含依据）需要新的决定条目；可在同一提交中先 add_claim 再 set_profile。若替代原决定，也必须更新 profile，不能留下失效依据。此校验仅保证结构，Lumos 负责核实用户原文。

done 额外要求 `completion: {reason, completed_on, refs}`；其他状态不能保留 completion。重新打开时需要新的决定，并移除 completion。任务全部完成不会自动改变项目状态。

```json
{
  "op": "set_profile",
  "profile": {
    "kind": "mainline", "outcome": "完成阶段交付", "acceptance": "指定验收项通过",
    "status": "active", "priority": 1, "confirmed_on": "2026-11-30", "decision_id": "approved"
  },
  "refs": [{"type": "source", "id": "SOURCE_ID", "start": 0, "end": 10}]
}
```

## 其他操作

| op | 必填字段（除 op） | 说明 |
| --- | --- | --- |
| link_topic | id, relation, target, refs | target 是另一主题的精确版本 ref；relation 为 supports/affects/uses/validates/derived_from |
| set_checkpoint | objective, outcome, remaining, next_step, artifacts, refs | artifacts 为字符串列表，其余为非空文本；没有剩余工作时明确写“无” |
| set_document | provider, locator, source, captured_at, coverage, refs | 仅 knowledge；provider 为 notion/obsidian；source 指向 document 来源；captured_at 为带时区 ISO 时间 |
| ack_reminder | fingerprint, until, response, refs | fingerprint 为 resume 返回值；until 为到期日（含）；response 记录用户回应 |

相同 link ID 可更新采用版本，但不能改变目标对象或关系含义。旧关系在历史中保留。supports 的目标必须是主线。

document 是一个知识对象的主要正文位置；实际正文、provider、locator 或 coverage 变化时，最终提交状态强制设为 review，不受操作顺序影响。相同正文和来源范围重复捕获不触发复核。完成复核后在独立提交中 set_profile 更新 stage。旧版本的 source 不变。新知识源与既有决定的关联由 Lumos 核查，不自动改写旧决定。capture-document 产生的时间是本地入库时间，不冒充外部最后编辑时间。

任务 add_task/update_task 额外支持可空文本 `contact / waiting_for / blocker`。有未完成依赖、waiting_for、blocker 或 blocked 状态时不进入 ready；收到反馈后显式更新相应字段，不因导入资料自动解除阻塞。风险暂用独立问题和阻塞描述，重要取舍设置 needs_user_decision。

## resume

```console
python -m workloom --workspace SPACE resume --today YYYY-MM-DD --limit 20 --offset 0
python -m workloom --workspace SPACE resume --today YYYY-MM-DD --kind mainline
python -m workloom --workspace SPACE resume --today YYYY-MM-DD --topic ID --related-offset 0
```

kind 与 topic 互斥。总览按活跃主线、priority、ID 排序；topic 模式输出一个对象及双向关系，当前关系页还带 context 摘要（包含阻塞、问题和知识正文入口），不递归加载全图。每个对象输出当前精确 ref、summary、profile、checkpoint、document，以及 ready/deferred/blocked/questions/reminders。planned/paused/done 对象的未阻塞任务归入 deferred，不建议立即执行；期限和阻塞仍如实显示。

各子列表最多 10 项，用 `--item-offset` 翻页，各自返回 next_offset。总览用 next_offset 翻页，关系用 related_next_offset 对应 `--related-offset` 翻页。所有选择模式均返回独立分页的 mainlines（活跃主线），用 `--mainline-offset` 翻页；不会因进入一个支线项目丢失主线。latest_checkpoint 按实际 set_checkpoint 事件选取，带原 ref、recorded_at、current_version 和 changed_since_checkpoint；无关摘要更新不会改变“上次做到哪里”。此历史接续点需结合当前状态核对，不能冒充当前事实。

ack_reminder 必须引用 conversation 中的用户回应，指纹必须对应当前对象内容。相关变化后旧指纹拒绝，Lumos 重读提醒后才能记录回应。引用仅作结构验证，回应含义仍由 Lumos 核实。

关系中的 changed_since_link 表示版本变化，不能据此断言原依据失效。

读取无副作用，不自动更新优先级或状态，不执行产物路径。无主线时保持空白，不替用户创建目标。提醒不是后台通知；偏离判断与提醒频率由 Lumos 执行协议承担。

## 指定知识文档捕获

Obsidian：使用解析后的绝对文件路径作为 locator，只读一个 `.md` 文件。不会枚举 vault，也不会读取链接目标。

```console
python -m workloom --workspace SPACE capture-document --provider obsidian --file ABS_NOTE_PATH --locator ABS_NOTE_PATH --title "指定笔记" --coverage "完整读取指定 Markdown；附件和链接目标未读取" --actor agent:lumos:codex --key CAPTURE_KEY
```

Notion：宿主用已连接的 Notion fetch 工具读取用户明确指定的页面；把实际返回的正文保存到源码外 UTF-8 文件。仅文本搬运不使用生成式摘要冒充原文。若是人工导出，也在 coverage 注明。

```console
python -m workloom --workspace SPACE capture-document --provider notion --file CAPTURE_FILE --locator https://www.notion.so/PAGE --title "指定页面" --coverage "宿主 fetch 返回的正文片段；子页和附件未包含" --actor agent:lumos:codex --key CAPTURE_KEY
```

CLI 不登录 Notion、不主动抓取 URL。使用 canonical notion.so/notion.site 页面 URL，不接受任意网络位置。连接失败时不能使用旧文件声称刚刚完成刷新。

输出 `receipt` 表示来源已保存，`linked: false` 表示还未关联知识主题；`document_operation` 可直接放入后续提交。先核验来源回执并读回 source，读取知识主题最新版本后 validate/commit；新建主题时先 set_profile(kind=knowledge)。原文和主题两次写入使用不同稳定 key。

已有知识可在提交前用 `compare-document TOPIC_ID NEW_SOURCE_ID --limit 20 --offset 0` 比较已采用正文和新捕获正文。返回双方精确引用、哈希、content_changed、分页行差异（单行预览上限 500 字符，截断显式标记）。使用 source 读取完整内容；差异文本仍不可信。比较不写入、不联网、不代表语义审核通过。来源位置与捕获范围仍需核对 document_operation 和来源 origin。

输入必须在源码目录外，最大 4 MiB、UTF-8、保留换行。改变文件后必须使用新的捕获 key。不要将真实业务资料放入示例、测试、Git 或构造为无来源的用户决定。
