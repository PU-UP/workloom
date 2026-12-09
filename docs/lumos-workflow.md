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
6. 每次 Task 编辑先按下述编辑审阅规则检查下一步、标题、下次关心日期和项目归属，有阶段推进时同步简短历史。生成最小 changes，保存计划，重新读取并 attempt。发生同字段、正文或主要归属变化就 conflict；无关属性的人工编辑不写回覆盖。
7. 执行输出的 Notion calls，保存原始工具返回；遇到异步任务先等待明确完成。随后重新 fetch、捕获并 verify。verified 只说明这一观察匹配，不是持续监控。

## Task 编辑审阅

Lumos 每次处理 Task 都审阅全部属性与关联影响，包括创建、保存讨论结论、进展整理、验收、仅改日期/关系及 Capture 采用。先读当前完整页面和实时 schema，映射全部实际存在且接口支持的业务属性，不通过少映射字段缩小审阅范围。属性合理不等于必须填满；保留有意义的空值、用户安排及范围限制。纯只读或确实无变化时不为交审阅而制造写入，仍按下述规则向用户说明检查结果。

新 Task `mode=edit/create` 计划必须由 Lumos 生成 `review.task`，不要求用户填表：

| 项目 | 要求 |
| --- | --- |
| next_step | 当前待办或完成依据 |
| 每个已映射业务属性 | 各自的 `{action, reason, refs}`；action 为 update/keep/defer，理由非空，refs 为实际精确引用 |
| related.Project / related.Note | 各为列表，每个关联对象一个 `{page_id, action, reason, refs}`，没有关联则空列表 |

业务属性包括 title、category、priority、completed、concern_on、project_ids，以及实际存在的 start_on、domains、note_ids。程序按当前映射动态要求所有业务属性，不只检查三项。update 必须与计划中该属性的实际差异一致；keep/defer 必须保留原值。创建时与当前模板默认值比较，项目上下文及默认关系清理后的最终值也参与检查。正文由 review.meaning/summary 审阅，实际成果、未完成条件及简短历史照常保留；Lumos 写入标记由程序维护，不供业务修改。系统时间与其他只读属性不改；出现接口未支持的属性时在结果说明未处理的范围和原因，不冒充全量完成。

逐项判断：分类与主要目标是否吻合；相关方向是否真实相关；优先级是否仍反映当前重要程度；开始日期有无事实依据；下次关心日期是否仍有意义；完成勾选是否符合真实依据；项目和笔记关系是否准确、遗漏或过时。不能因缺证据发明开始日期、完成事实或新的优先级承诺。用户明确限定只改某字段时遵从，其余项记录保留理由。

**标题按剩余工作判断。** 先区分已经确认的内容与尚待处理的事项，再检查列表中的标题能否辨认当前待办。形成实质结论、下一步已经具体化时，默认改为“稳定事项名：当前行动”，例如“协作机制：确认跨模块接口”；“整体还没完成”“仍属于讨论”不能单独作为保留泛化标题的理由。已有标题准确、无新进展或用户要求保留时才 keep，并说明依据。改标题不意味着新增实施承诺。

**空项目归属主动补齐。** 优先使用用户指定的项目 ID/明确上下文；否则在绑定 Projects 中按实际主要目标查候选，按需分页，读相关项目的目标、包含和不包含。已有索引须核对当前候选；不能因为 Task 观察中的 projects=[] 就认定无匹配项目。唯一吻合且无冲突时直接更新 project_ids，引用用户依据和项目范围，并把目标加入观察的 projects。不能只按分类或“交付”等单个词关联。组织层面的协作机制、职责边界可属于团队工作线，具体产品功能交付属于产品工作线；讨论角色职责不等于执行人员调度。已有归属不因聊天上下文移动；有多个实质不同候选时保留原值和问题。确实独立或用户要求不关联时可保留空值并说明，不为填字段新建项目。

**逐个评估关联 Project / Note。** related 必须覆盖编辑前后关联集合的并集，包括保留、新增和解除关联的对象；创建只覆盖最终关联，不把模板残留当真实旧归属。程序拒绝遗漏、重复或无关 ID。关联属性变动和关联页面内容更新是两件事：即使关系不变，也要判断本次 Task 进展是否影响项目当前摘要、阻塞、下一步，或 Note 的结论、方案、适用范围及证据。已有正文引用且与本次结论直接相关的对象也按需检查，在接续说明中记录，不自动将正文链接变成属性关系，不递归扫描整张关系网。

related 的 update 只表示“需要另行更新”，不能冒充已执行。对有影响的对象读当前正文及执行记录；Note 先用 lumos-context 比较采用快照。合理且授权范围内的最小更新直接通过各自业务计划执行和核验，不逐页征求确认。Note 版本沿用已有规则；Task 完成不自动完成 Project，关联不自动改变 Note 归属。无内容影响时 keep 并说明依据，可由本次仅等义改写等事实判断，不要求每次抓取全部关联全文；语义影响不明才按需读取。无法读取或存在未决冲突时 defer，记录具体原因，不能把未检查写成无需更新。

**极低频询问。** 默认先读证据、复用用户已有决定，完成有依据且可逆的调整。普通润色、唯一项目匹配、明确证据下的属性/关联正文更新、低风险建议复查日，均直接处理并说明。不影响当前结果的疑点保留现值，作为收尾的一句可选补充，不弹出阻塞式提问界面，也不反复催问。只有不回答就会实质改变目标/承诺、覆盖有冲突的明确安排、在不同数据归属间作无法判断的选择，或触及必须审批的边界，才把必要问题集中问一次；先完成无关且已确定的部分。等待或沉默不构成批准，未获回答时只暂停依赖该答案的部分。defer 不自动触发提问工具。

**回复必须覆盖改动与未改动。** 用简洁的“已更新／保持不变／关联影响／待确认或未核验”说明全部检查结果；相同原因的未改属性可合并列出名称，不用逐项长篇解释，但不能只说“其他不变”而隐去是否检查。正文也要说明更新或保留；系统维护/只读属性可合并为一项。Project / Note 无关联、无需更新、已更新或尚未完成均明确提及；多对象按名称分组或列链接，具体差异要能对应对象。有问题时说明影响范围，不让整项工作停在询问界面。

例如：“已更新：标题、关心日期和正文；保持：分类、方向、优先级、开始日期、未完成状态、项目与笔记关联（当前仍合理），系统字段不改。关联影响：项目摘要已同步并核验；关联笔记结论未变，无需更新。暂无待确认事项。”这是格式示例，必须按真实读取和结果替换；缺失属性应说明不存在，不能照抄成已查。

只有新计划做上述结构检查，旧已登记计划仍按原请求重放和恢复。Task 的 verified 只证明本页匹配原计划，不证明关联更新已完成；Project/Note 各自记录操作键、状态及回执，收尾分别核对，有 unknown 明确报告。项目关系改变须由宿主核对反向关系；Task—Note 继续一端写入、两端核验，不为联动重复写另一端。代码检查覆盖、引用和动作一致性；不会认证语义、替宿主写关联页面或约束聊天界面，真实阅读、低打扰判断与完整回复由 Lumos 执行。

## Task 阶段接续

用户要求验收、保存讨论结论或整理进展时，Lumos 判断阶段结果与整体完成条件是否一致。阶段已完成但仍有原目标内的后续行动、观察或验证时，继续同一 Task，保持未完成，并主动完成以下接续。无需用户逐项提醒；由本次对话触发，不新增阶段字段、提醒状态机或任务副本。

- **标题**：保留稳定事项名，改为下一步可辨认的行动或观察目标；已完成阶段放入正文历史。已有标题准确表达下一步则保留并说明。
- **当前情况**：简述成果、下一步要看什么、什么条件满足后可关闭。完成条件来自既有目标和实际依据；Agent 新提出的条件标为建议，涉及扩大范围或新增承诺先澄清，不能无限延长任务。已被用户勾选完成的任务不因本规则自动重开。
- **关心日期**：每次阶段转换都评估 `concern_on`，选择下次有意义的复查节点；已有日期合适可保留并说明。优先使用用户约定、实际依赖/事件时间和已知观察周期。没有时间依据、没有冲突且只是低风险观察时，暂定本次处理日后 7 个自然日，正文标明“Lumos 建议，暂定”及理由，收尾告知用户可调整。按用户时区计算并写入明确日期；这是复查建议，不是截止或完成承诺。
- **需要询问时**：日期影响硬节点、存在多个实质不同的观察周期、与用户明确安排冲突，或下一阶段/完成条件不清楚时，集中提出具体问题与建议日期。保留原日期及待决问题；可先保存确定的成果和标题，明确日期未调整。不得无依据清空日期、覆盖用户安排，或仅因旧日期到点就推迟。
- **简短历史**：沿用正文已有进展记录，新增一条“记录日 · 阶段成果；后续关注；日期调整及理由”，保留既有历史与未答问题，当前摘要同步更新。记录日不冒充实际完成日；建议日期不能写成用户决定。标题、日期和正文共用一个 edit 计划及 `review.summary`，阶段转换按 substantive 说明；证据分别记录事实/推断/建议及精确引用，不另建版本机制。

虚构示例：试用入口已搭好，但原目标还需观察实际使用。标题由“试用入口：搭建”改为“试用入口：观察使用反馈”；当前情况写“入口已可用，使用效果待观察”；进展记录写“2026-12-08 · 入口搭建完成，转入使用观察；下次关心暂定 2026-12-15（Lumos 建议：留一周观察窗口）”。没有反馈不自动等于失败或可关闭；复查时根据新证据判断下一步。

写入仍走 `lumos-plan → lumos-attempt → 远端执行 → lumos-verify`，复用 `title`、`concern_on`、`body` 和完成勾选。属性和正文不是远端原子事务；独立读回全部符合目标才报告接续完成，部分成功保持 unknown 并按既有恢复规则处理。重试复用原请求/操作键；没有新进展时，不重复追加历史，也不重新计算“今天 + 7 天”不断推迟日期。关闭时按真实完成依据处理，不强制生成下次关心日期。

收尾报告阶段成果、下一步标题、关心日期及其依据（约定/建议/待确认）、仍未完成的原因和实际保存状态。代码验证字段、冲突和读回；阶段语义、日期合理性与历史简洁性由 Lumos 负责。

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

正文核验另兼容已复现的普通顶层 `- ` 列表项之间空行被 Notion 合并的展示差异，仅在相邻两项都是无标签/代码的普通文本时适用。正文含原始标签时保守禁用这项列表兼容，不尝试解析块嵌套；其他既有展示兼容规则保持。不同列表标记、嵌套缩进、普通段落和代码围栏内空行不按此规则折叠；不能用删除全部空行的方式核验。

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

这些 UUID 是格式占位符；property 来自反向数据源实际 schema，不凭空复制期望值。schema 必须证明两端指向彼此的绑定库和属性；两列独立单向关系不支持，也不能悄悄修改 schema 补齐。complete 要求关联属性所有分页已读完，ids 为空用 []。仅在关系变化、带关系的创建或 Capture 无写入采用时读取受影响端；普通等义正文整理不增加双端关系观察；关联内容有实质影响时仍按 Task 编辑审阅读取必要正文。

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
