# 从首次输入到新会话继续

当前三库业务演示为 `python examples/lumos_demo.py`，使用绑定 Task/Project/Note、动态默认模板、模拟连接器与 Note 版本；没有 Capture 业务演示，四库界面不代表四库接口已实现。下文 session/planning 是 v1 兼容演示；其中 v1/v2/v3 表示主题版本，不是产品协议版本。

v2 新增 `python examples/notion_demo.py`：临时空间内以多个独立 CLI 进程执行任务库绑定、计划、写前检查、模拟宿主更新、重复请求及读回核验。输出明确标记 `remote: simulated`；不访问真实 Notion。下面两个演示保留 v1 兼容流程。

运行 `python examples/session_demo.py`。全部内容是虚构数据，空间和输入文件只存在于一个临时目录，不写默认空间、不把输入加入 Git；每次 CLI 调用都是独立进程，单个进程超时 15 秒。

| 阶段 | 输入 / 操作 | 可观察结果 |
| --- | --- | --- |
| 首次会话 | 固定“先做 CLI、预算待定”等原文，创建主题 | v1，有任务、决定、待用户决定的问题及可验证回执 |
| 新会话 | status → index → topic → source → receipt | 无需上个进程内存，恢复目标、日期、待答问题与原文 |
| 新反馈 | 先保存“先验证持久化、预算 0 元” | 仅保存反馈时，旧问题仍为 open |
| 正式更新 | supersede_claim、增加依赖任务、answer_question、set_summary | v2，新决定指向被替代的旧决定，旧内容保留 |
| 验收 | 保存明确验收原文，带说明、来源和实际完成日期提交 | v3，两项任务 done，原约定日期不变 |
| 读回 | 查询 v1、v3、history、receipt | 原文与历史可追溯，回执哈希匹配 |
| 旧请求重试 | 同 key / actor / JSON 重试首版提交 | 返回 v1 原回执，告知当前已是 v3，不覆盖新版本 |

最后输出 `demo_passed: true`、`final_version: 3`、`history_versions: 3`，随后清理临时目录。断言失败或任一命令失败会以非零状态退出。

真实使用时，将脚本中的虚构文字替换为实际捕获的输入，并选择正式工作空间；不要运行演示来创建正式记录。针对异常的自动测试另见 `tests/test_workloom.py`。
# 主线与知识闭环演示

`python examples/planning_demo.py` 在临时目录创建虚构主线、项目、架构和知识，通过独立 CLI 进程恢复接续、检查待反馈、暂缓提醒、刷新指定笔记并核对旧证据。所有子进程超时 15 秒。Notion 接入使用宿主捕获桥接，测试中不访问真实账户。
