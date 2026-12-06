# 隔离演示

两条当前路径各保留一个演示，均使用 TemporaryDirectory 和虚构数据；不读取正式空间、不调用真实 Notion。每个 CLI 子进程超时 15 秒，演示结束清理自己创建的临时文件。

| 命令 | 验证内容 |
| --- | --- |
| python examples/lumos_demo.py | 三库绑定、Note 默认模板创建/填充、匹配与内容版本更新、跨进程读回/接续；模拟连接器执行真实生成的 calls |
| python examples/notion_demo.py | 显式模板维护计划、写前校验、模拟远端 patch、独立读回、同键重放不重复派发 |

成功输出 demo_passed=true。输出 remote=simulated 或 fake connector，不代表真实创建/异步模板能力已验收。不要将演示改为正式空间执行。

旧 session_demo/planning_demo 已随 v1 主题写入、规划/提醒模块删除。历史主题只读与旧 Notion 计划恢复在单元测试中以合成旧格式验证，不为兼容保留生产旧写入器。运行 python -m unittest discover -v 验证完整保留能力。
