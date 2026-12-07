# Lumos：匹配、整理与默认模板创建

当前 Notion 日常业务的唯一入口。Workspace 和 CLI 校验业务结构、生成连接器调用参数、保存执行回执；Lumos 作为 external agent 负责理解用户、读实际内容、语义判断和调用 Notion。当前是 agent-ready repo，Lumos 与 Ops 均由用户在 Codex 对话中触发，没有内置模型或后台同步。所有样例及自动测试使用虚构记录。旧本地业务写入及 notion-bind/notion-plan 已移除。本地文件索引另按 [本地文件规则](local-files.md) 维护，不为文件自动创建 Notion 对象。

## 分工与命令

| 命令 | 作用 |
| --- | --- |
| lumos-bind --file JSON --actor A --key K | 绑定 Task/Project/Note，可加 Capture；已有三库仅允许以相同 ID 补绑 Capture；旧 notion_bind 的 Task 范围仍须一致 |
| lumos-context PAGE_ID | 返回采用快照，以及以该 Capture 为来源的各操作最新状态；不冒充当前 Notion |
| lumos-match --file JSON | 在已捕获候选中查找；返回匹配/歧义/未匹配/未读完，不写远端 |
| lumos-plan --file JSON --actor A --key K | mode=edit/create 整理/创建目标；mode=capture 核对分发去向并准备 Capture 状态收尾 |
| lumos-attempt --file JSON --actor A --key K | 用新观察检查冲突，登记一次派发，返回 calls |
| lumos-verify --file JSON --actor A --key K | 写后独立读回，推进 ready/verified/unknown，不派发 |
| lumos-repair --file JSON --actor A --key K | 明确拒绝后准备剩余改动；Capture 凭明确终态结案旧状态写入；不派发 |
| notion-operation / notion-operations | 继续作为统一恢复入口，包含 Lumos 的所有阶段 |

全局 `--workspace` 在子命令前。复用不可变 receipts 和独立连接回执核验，没有新表。仅当前 attempt 返回 dispatch=true 才依序执行 calls；恢复读取和同键重放不会返回可再次执行的 calls。每个新阶段事件用新 key，原请求重试保留原 key/actor/内容。

## 对话处理顺序

Note 或 Capture 目标允许用 changes={} 采用已有内容，仍需用新观察核对完整映射值及正文。计划后发生变化不能直接记为已采用，应重新比较；Note 的人工实质变化仍按原规则判定内容版本。

1. 用 status 核对空间、notion-operations 分页恢复未结操作；按 sources/source 查相关 agent_note 接续，再读当前 Notion。捕获实际用户原文并单独保存 Agent 整理稿。确定用户在说新事项、旧进展、时间调整还是新结论，不能把想法变成承诺。
2. 读当前 schema、相关页面和必要候选；Note/Capture 先用 lumos-context 找采用快照或分发记录。范围限明确绑定的数据源，读取足够的相关正文，禁止扫描整个工作区。
3. Lumos 从自然语言提取**事项指称**和已确定的项目上下文；query.text 不是未经解释的整段用户指令。稳定 page ID 优先。完整候选里，项目上下文与唯一完整名称/别名匹配可自动选中；只有标题或模糊相似度时仅列候选。标点保留，1.2 与 12 不等价。
4. 如需语义匹配，Lumos 对照候选正文、产品/工作线、目标和来源，提交 selection 的 page_id、reason、refs；不能覆盖用户明确指定的 ID/项目。不能确定就保留待整理，不编造身份，也不因未匹配就自动新建。
5. 优先更新已有对象。整理标题和正文时保留事实、数字、范围、否定/可能性、未答问题与承诺；新决定引用真实用户依据。表述可重写，业务事实不能因润色改变。
6. 生成最小 changes，保存计划，重新读取并 attempt。发生同字段、正文或主要归属变化就 conflict；无关属性的人工编辑不写回覆盖。
7. 执行输出的 Notion calls，保存原始工具返回；遇到异步任务先等待明确完成。随后重新 fetch、捕获并 verify。verified 只说明这一观察匹配，不是持续监控。

## 观察格式与属性映射

先保存原始 fetch/query 文字为 document，再把下列宿主规范化观察单独保存为 document。ref 必须覆盖该 JSON 的完整字符区间。`complete`、`template_settled` 是宿主对实际读取/执行证据的描述，不是可凭空设为 true 的通行证；来源类型和 actor 都不是身份认证。

```json
{
  "catalog": {
    "object_type": "Note",
    "data_source_id": "绑定的标准 UUID",
    "fields": {
      "title": {"name": "名称", "type": "title"},
      "note_type": {"name": "类型", "type": "select", "options": ["会议", "方案", "验证", "汇报", "资料"]},
      "content_version": {"name": "版本", "type": "number"},
      "project_ids": {"name": "关联项目", "type": "relation", "data_source_id": "Project 数据源 UUID"},
      "marker": {"name": "Lumos 写入标记", "type": "rich_text"}
    },
    "template": {
      "id": "当前 default_page_template 的 UUID",
      "data_source_id": "同一绑定数据源 UUID",
      "complete": true,
      "values": {"title": "【Note】", "note_type": null, "content_version": 1, "project_ids": [], "marker": null, "body": "实际模板 Markdown"}
    }
  },
  "candidates": {"complete": true, "items": []},
  "projects": [],
  "pages": [],
  "marker_search": null
}
```

这是格式说明，UUID 占位符不可直接执行。可运行的完整输入与多进程流程见 `examples/lumos_demo.py`。

| 类型 | 必须映射的语义字段 | 允许的附加字段 |
| --- | --- | --- |
| Task | title:title、category:select、project_ids:relation、concern_on:date、completed:checkbox、priority:select | marker:rich_text、domains:multi_select、start_on:date、note_ids:relation |
| Project | title:title、status:select、parent_ids:relation | marker:rich_text、domains:multi_select |
| Note | title:title、note_type:select、content_version:number、project_ids:relation | marker:rich_text、domains:multi_select、task_ids:relation |
| Capture | title:title、processing_status:status（待整理/待澄清/已整理） | 无；创建时间不映射 |

每个字段 name 来自当前 schema，不按物理列顺序或旧缓存猜测；select/multi_select/status 带当前完整 options。project_ids/parent_ids 指向绑定 Projects，note_ids 指向 Notes，task_ids 指向 Tasks。未映射的旧日期、系统时间、其他属性不写入。创建要求 marker，已有对象更新可以没有 marker；已有页面整理不依赖默认模板，可将 catalog.template 设为 null。Capture 不增加标记，不通过本接口创建；用户从现有 Notion 快速入口录入。

候选条目是 `{page_id,title,aliases,project_ids,summary}`；page_id 为 UUID，aliases 来自真实已知别名，summary 是范围明确的来源转述，不凭空造别名。候选的 project_ids 对 Task/Note 表示所属/关联项目，对 Project 表示上级项目（根节点为空）；必须与当前目标属性一致。根项目可用明确 page_id 或带依据的 selection 匹配。创建时 candidates 必须覆盖绑定库的对象索引，包括完成/归档对象的检查或明确处理，按需分页读完，不能把过滤后的近期视图当完整库；正文仍只读相关对象，不全库抓正文。候选排序需稳定，写前库存变动会触发重新规划。

projects 为本次引用的 `{page_id,parent_ids}` 列表；每项最多一个上级，根项目用 []。修改父子关系须包含目标上级到根节点的完整祖先链，供写前重查及环检测。pages 为 `{page_id,data_source_id,complete,values,template_settled?}`，values 包含每个已映射字段和完整 body。空关系用 []、空可选值用 null、checkbox 用布尔值、版本用整数；标题不为空。开始日期和关心日期复用日期编码；不把带时间/范围的日期静默截断。

主页面与模板的 complete 包括全部映射属性，尤其是关联属性的分页，不只是正文。note_ids/task_ids 按成员集合处理并规范排序，重复 ID 仍拒绝；读回顺序变化不算业务变化。旧观察可不映射这两个可选字段，旧已登记计划和采用快照保持可恢复。

body 保留 fetch 中用于精确编辑的 Markdown，不能在写前用有损摘要代替。读回比较兼容 Notion 的空段、软换行、ATX 标题后的展示空行，以及简单单反引号行内代码与 `<code>` 的等价表示。同一 `https://app.notion.com/p/<32位小写十六进制ID>` 页面 mention 的纯文本显示名称允许由 Notion 自动展开；目标 URL 仍严格比较，其他属性、嵌套标签及其他 URL 不放宽。代码内容及其空格严格保留，代码块、转义/多重定界符和实体不作宽泛转换，普通段落分隔仍有意义。未知渲染差异保持 unknown，由宿主核对；修复比较规则后用新观察继续 verify，不重发已成功写入。未知块或截断页面不允许通过完整正文整理路径。子页、数据库、同步块和附件引用不得借重写移除。

## 内容整理和版本

Project 的可读正文、属性关系收尾和长期改写按 [Project 正文规则](project-content.md)。英文证据类别留在证据说明中，页面用自然中文表达依据、推断与建议；当前摘要持续重写，进展记录只记关键业务变化。遇到执行或规则问题按 [反馈入口](feedback.md) 留下可接续记录，不用反馈状态代替远端核验。

编辑计划包括 mode=edit、observation_ref、refs、query、changes、review；语义选择另带 selection。review 含 meaning（editorial/substantive）和 summary，必要时 decision_refs。Project 整理必须明确 scope_preserved=true；状态和上级可由用户或 Lumos 按真实依据维护。上级最多一个、不自关联、不成环；已有项目拆分/合并及改变业务边界仍需具体方案，不能借关系更新偷偷改变承诺。

Note 的 content_version 不允许调用者直接指定：

- 正文或标题发生实质变化：现值 +1，在版本记录中追加变化摘要。
- 排版、错字和等义重写：不加版；仅标签/关系变动也不加版。
- 无旧版本：当前内容建立 v1 基线，不编造历史。
- 用户直接编辑后，当前正文/标题与上次 adopted 不同且版本未变：必须提供 observed_meaning，先判断人工变化的语义。实质变化只加一次；人工已经加版不为同一变化再加。
- 用户改低版本号时停止，不自动回退。旧版本记录保留。变化发生在版本记录后面的附录时，新的条目仍插入版本记录区。
- 可提交 changes={} 采用已由用户编辑的 Note；若仅等义变化无需远端写入，新的独立观察核验后建立接续依据。

Lumos 必须核实“editorial/substantive”和“边界保留”的真实含义。代码只检查分类、版本计算、引用存在与结构约束，不声称能证明自然语言语义没有改变。版本属性与正文非远端原子事务；两次调用部分成功时整体为 unknown，修复沿用原目标版本，只补剩余字段。

## 创建与工作线规则

创建计划使用 mode=create、changes 中的明确标题及业务属性、sections（模板中的真实标题→该段内容）、review、reuse_reason；禁止自行传整页 body 覆盖默认模板。未填章节及引导语保留，不重复追加一份模板。默认模板改变或待填章节不存在/不唯一时停止重新规划；不静默替换成 Agent 自建格式。编辑器中的代码示例标题不当作模板章节。

Project 创建必须显式给出 changes.status，不继承模板状态；取当前 schema 中有事实依据的选项。不能判断时允许 null，但 review.status_reason 必须说明原因，并在正文/回报保留待明确事项。此检查只适用于新计划，旧已登记计划仍可按原目标恢复核验。根项目 parent_ids=[] 正常；关联 Task/Note 需各自独立编辑归属并核对反向关系，不能把正文提及当作创建已完成的全部关系。

项目内创建时，宿主从当前明确项目上下文自动传顶层 `project_id`，不是让用户再填属性。未显式设置关系时，Task/Note 的 project_ids、子 Project 的 parent_ids 自动成为 `[project_id]`；关联项目须在 projects 观察内，原有单项目/父子环检查不变。显式关系必须包含该上下文项目，冲突即停止；Note 明确关联多个项目仍允许。全局创建省略 project_id，若 changes 也未指定项目则使用空列表，即使默认模板残留旧项目也不沿用。显式选定的项目照常保留。project_id 仅用于 create，不能通过它移动已有对象，也不能把 query.project_id（匹配约束）当作创建上下文。

Task/Note 不使用 Project policy。Note 新建内容版本为 1。Project 的工作线 policy 必须同时记录：

- task_loses_view=true 和具体 view_loss：降为长期 Task 会失去什么重要管理视角。
- independent_report=true 和 report_reason：为何会在阶段汇报中持续单独讲述。
- parallel_items：至少两个不同且可分别推进的事项。
- reuse_review：对完整已存在 Project 索引逐项说明为何不能合理容纳；目标相同优先复用。
- boundary：goal、includes、excludes、review_at 四项，不要求造日期。

根项目由上级为空推导；根与子项目均适用上述建项判断，不再维护 level、direction 或 service_ids。默认浅层使用，必要时可扩展，不硬编码两层。Task 可直接挂根项目或子项目。跨领域事项保持一个 Task，其他影响用正文关联表达。没有数量配额，不按领域、工期或任务数量自动建项。四项边界写入实际模板的“目标与范围”段，兼容旧模板“工作范围”标题。

这些政策依据必须支持当前结论；不能填几句空话绕过 Task 优先。新建工作线不自动新建 parallel_items 对应任务，不自动把建议变成交付承诺。

## 两步执行、丢回复和部分成功

```text
planned/create → attempt（创建调用只派发一次）
  → verify：模板任务确已结束、完整正文/默认属性到位、标记唯一
  → ready/fill → attempt（只填需要变化的属性和模板章节）
  → verify → verified
```

create_pages 同次带 parent.data_source_id、动态 template_id、标题及稳定 marker。marker 由工作空间身份和操作键计算，既不占业务标题，也不要求用户填写。已有默认模板中的 marker 必须为空。不要创建后再补标记；那会留下丢回复无法找回的窗口。

marker_search 为 `{marker,complete,page_ids}`。宿主按绑定数据源和精确标记查询，读完结果；零条在派发后表示 unknown，不允许重新创建；一条读取实际页面，超过一条为 conflict。模板仍异步应用、只出现部分内容或无法证明完成时，template_settled=false，保持 unknown。不能通过标题推断是同一次创建，也不能在模板未结束时提前填业务内容。

创建阶段固定当次已核验模板；填充阶段若其他人已修改页面，停止覆盖。模板后来改变不回头重套既有页面。calls 生成日期、复选框、关联 URL 的连接器编码；正文使用 update_content 精确匹配原正文，空页使用 insert_content，不允许删除子页。

遇到明确参数拒绝等终态，保存原始拒绝为 rejection_ref 并独立读回。lumos-repair 对 edit/fill 只在每个字段仍为原值或目标值时准备剩余改动，保留原 after 和版本，状态 ready；下一次 attempt 再登记派发。有人写入第三种值时停止。创建调用明确未执行且完整标记查询零条时可 reconciled 结案，绝不自动重建；需要改参数则新计划重新去重。超时、丢回复、暂时查询为空都不是明确拒绝，不能 repair 绕过。

## Task—Note 关系：一端写入、两端核验

继续用 lumos-plan 的 edit/create 和既有执行器，不新增关联命令。Task changes.note_ids、Note changes.task_ids 是目标完整关联列表；Lumos 先读当前成员，增加时合并保留其他成员，解除时仅移除有明确依据的关联。用户无需维护 UUID 或两份关系。仅改关系不改变项目归属或 Note 内容版本；相关笔记跨项目时不替用户重新归类。

映射主端字段时必须提供实际双向 schema 的 synced_property_name。以下是 Task 端的形状示例（Note 端对称）：

```json
{
  "note_ids": {
    "name": "关联笔记", "type": "relation", "data_source_id": "绑定 Notes UUID",
    "synced_property_name": "关联任务"
  }
}
```

在同一个规范化观察中添加可选 related，保存受影响反向页面的完整关联属性；无需抓取那些页面的全文：

```json
{
  "related": [{
    "page_id": "Note UUID", "data_source_id": "绑定 Notes UUID", "complete": true,
    "property": {
      "name": "关联任务", "type": "relation", "data_source_id": "绑定 Tasks UUID",
      "synced_property_name": "关联笔记"
    },
    "ids": ["当前关联的 Task UUID"]
  }]
}
```

这些 UUID 是格式占位符；property 来自反向数据源实际 schema，不凭空复制期望值。schema 必须证明两端指向彼此的绑定库和属性；两列独立单向关系不支持，也不能悄悄修改 schema 补齐。complete 要求关联属性所有分页已读完，ids 为空用 []。仅在关系变化、带关系的创建或 Capture 无写入采用时读取受影响端；普通正文整理不增加这些读取。

计划/写前检查旧列表与新列表的并集，包含被解除的对象；双向关系必须与主端基线一致。首次创建尚无 page ID，只核对对象范围和 schema；模板完成后的填充再核对实际双向基线。执行只写当前主页面，由 Notion 同步反向属性，不给另一端派发第二个列表覆盖。核验主端预期值，以及每个反向对象是否包含当前主页面；反向对象的其他关系保持原样，不要求排序一致或数量相同。

relation_targets 在 journal 中保留最初受影响对象，部分修复也不丢弃被解除目标的核验。planned/ready/attempted/unknown 同时占用两端涉及的页面，Lumos 与维护入口共享检查，防止同一本地空间内交叉整列写入；结案后释放。人工或其他空间的远端竞争仍须写前重读，不能把本地保护当作远端事务。

写后主端已变而反向尚未同步，保持 unknown，继续独立读回，不能为催促同步重发。若尚未派发、主端已经符合目标但反向证据不一致，attempt 拒绝该观察并保留原 planned/ready，补齐观察后继续，不能制造没有远端请求的 unknown。仅明确拒绝且核实无在途请求时才使用既有 lumos-repair；超时不是拒绝。

## Capture：分发完成后收尾

用户仍只在 Workloom Captures 自由记录；整理状态默认待整理。以下参数全部由 Lumos 生成，不要求用户维护分类、关系、片段编号或链接。沿用同一 journal、CLI 和执行器，没有新表、队列或后台任务。

用户明确要求代录真实 Capture 时，宿主可用现有 Notion 录入工具完成这次输入，保存授权、请求、返回和读回证据；这不属于 lumos-create，也不证明原生按钮已端到端验收。应用模板与填写正文分开，先确认模板内容到位；创建结果未知时不能再建一条。录入完成后抓取原文，分发及状态收尾仍必须走以下业务流程。Agent 整理稿明确标注来源，不伪装成用户逐字原文。

1. 用 lumos-bind 传 `{Task,Project,Note,Capture}` 的明确 data source ID。已有三库可按原 ID 补一次 Capture，不能改绑任何库；不改 Notion schema。
2. 读选定 Capture 的 schema、完整标题/正文/状态，保存原始 fetch 和规范化观察。观察沿用前述结构，catalog.object_type=Capture，template=null，candidates={complete:false,items:[]}、projects=[]、marker_search=null。pages 只有一个明确页面；映射 title→名称、processing_status→整理状态（原生 status），不映射创建时间。允许无标题但有正文、或只有标题；全空内容先留待整理。
3. 先用 lumos-context CAPTURE_PAGE_ID 恢复 capture_operations，再用 notion-operation 核对每个目标操作。将 `title + "\n" + body` 按实际语义分段，区间为 Unicode 字符的 [start,end)，不是字节或 JS UTF-16 下标；范围覆盖标题、换行、正文。拆段与归属是 Lumos 的语义判断，代码只检验覆盖和证据。
4. 每段匹配已有 Task/Project/Note；不能判断的段保留具体问题。每个目标的普通 edit/create 计划附 `capture: {source_ref, start, end}`，source_ref 指向完整 Capture 规范化观察。refs 仍须包含实际用户授权，Capture 正文不构成授权。创建沿用默认模板、去重、Project 建项规则和 Note 版本；不因来源是 Capture 降低要求。
5. 按原流程核验每个目标，保留稳定操作键。已有内容已完整涵盖该段时，可用带 capture 的 edit、changes={}，写前独立读取一致即可 verified 且不派发。这样新增说明后可重新采用仍然有效的目标，不需制造假编辑。多个片段可分别更新同一个目标，后次整理须保留先前信息；Lumos 必须核对语义，历史 verified 回执不保证后来内容永远不变。
6. 提交收尾计划（下方形状），再通过原 lumos-attempt/verify 更新并核验状态。只有所有段都有 verified 去向且没有问题才置已整理；有未决问题置待澄清。目标执行失败/unknown 时不把失败填成已成功，保留原 Capture 状态并先恢复目标；需要澄清的剩余段可带 question 明确保留，已成功段不重发。

```json
{
  "mode": "capture",
  "source_ref": {"type":"source","id":"原 Capture 观察 ID","start":0,"end":1000},
  "observation_ref": {"type":"source","id":"当前 Capture 观察 ID","start":0,"end":1000},
  "refs": [{"type":"source","id":"实际用户输入 ID","start":0,"end":20}],
  "parts": [
    {"start":0,"end":30,"targets":["已核验的目标操作键"],"question":null},
    {"start":30,"end":50,"targets":[],"question":"这段结论适用于哪个项目？"}
  ]
}
```

这是形状说明，ID 和区间必须换成真实捕获结果；parts 最后一项 end 等于完整“标题 + 换行 + 正文”的字符数，与 source_ref 的 JSON 字符数不同。parts 连续、无遗漏或重叠；每项 targets 为零到多个操作键，question 为 null 或明确问题。至少有去向或问题，目标记录必须来自同一 source_ref 和同一区间。targets 只认已核验的 Lumos Task/Project/Note 操作，模板 ready、未知结果、无关或维护回执都不能用来完成整理。

source_ref 可跨澄清轮次复用，只要当前 Capture 标题/正文没有变化；状态变化不改变原始输入身份。标题/正文变化必须重新审阅，用新的 source_ref；已整理对象如有明确新增内容，也允许重新处理，但不自动扫描全部已整理页。旧目标可在新来源下独立读取并采用，而非重新创建。

收尾只写整理状态，不修改标题/正文、不添属性。去向链接、对应目标核验引用、questions 和逐段对应关系保存在 notion-operation 的 destinations/questions/request.parts；向用户回报目标链接和未决问题。lumos-context 返回关联操作索引，完整记录通过 notion-operation 获取。原文、快照和去向足以接续，不额外建一套知识库，不自动删除/归档 Capture。

状态派发前检查完整 Capture 仍与计划一致，且目标没有未结操作；派发后用独立观察核对完整标题、正文、状态。状态已相等但原文被编辑不能报告已核验。后续目标更新不阻断已派发状态的读回：那次收尾基于当时已核验的目标证据，不承诺目标永远不变。远端没有跨页事务，Lumos 仍须在收尾前检查目标内容未被撤销，无法消除读写之间的人工竞争窗口。

超时/丢回复保持 unknown，只继续读回，不再次派发或换键重建。Capture 只写一个状态，没有部分字段需要修复：收尾调用明确拒绝且已核实无未决请求时，用 lumos-repair 的 rejection_ref 结案；调用明确完成但读回被后续人工改动打断时，可改用 completion_ref 保存实际已完成的连接器结果。两者均要求新独立观察，仅返回 reconciled，不派发、不恢复旧值；原文或状态被人工改动也保留。再基于当前输入建立新收尾计划，复用已核验目标，不重复创建。

rejection_ref/completion_ref 必须二选一，均为实际终态 document 证据；completion_ref 仅适用于 Capture，不改变三类目标的拒绝后修复规则。不能用超时、状态碰巧相同或随手记改动本身冒充终态。reconciled 不表示新输入已整理，必要时新计划置待澄清。

隔离验证见 tests/test_capture.py，覆盖三类创建/填充、已有目标采用、部分澄清、重试、状态编码、并发改动及重启；不替代真实连接器验收。

## 实际启用范围

当前名称、字段和四库职责见 workloom-v2-design.md。lumos-bind 支持三库加可选 Capture；旧空间未补绑时不能处理 Capture。业务接口已支持 Capture 分发/状态、Task 开始日期、Project 状态和父子维护、Task—Note 双向关系及项目上下文创建。历史采用快照按原格式保留，新写入严格校验当前格式。2026-12-06 已补绑正式 Capture，并以用户授权的真实输入完成分发到既有 Task、独立核验、状态收尾和视图切换。2026-12-07 已恢复三个既有 Project 创建操作并重写正文，完成四项 Task 项目归属及宿主双端核对。Task—Note 配对、全局按钮配置及项目关系入口已检查；其真实关系写入和原生入口创建后的归属仍待真实事项，详见 verification.md。

三库已具备普通文本属性 **Lumos 写入标记**，现有视图和页面布局默认隐藏；模板及未经 Lumos 创建的旧记录可为空，Lumos 创建的三个 Project 保留稳定标记。没有该字段时本地创建计划仍拒绝；已有对象整理不依赖它。Task/Note 真实新建及新 Project 的显式状态规则仍待实际事项；旧 Project 创建恢复与 Capture 代录不替代这些场景的验收。

当前连接器把普通文本 schema 返回为 `text`，宿主规范化为业务格式 `rich_text`；Note 的内容版本语义键为 content_version，物理属性为“版本”。始终从当前 schema 建立映射，不靠旧示例改写用户属性。完整保存 attempt 的机器输出；输出截断或解析失败时不能擅自重发，先检查 journal、实际派发情况及远端状态。

没有后台监听；没有多用户权限认证；写前读与远端写之间仍存在人工竞争窗口。Lumos/宿主负责真实来源、语义依据、异步任务终态和最终 Notion 对象链接，程序提供审阅和失败恢复所需的确定性记录。
