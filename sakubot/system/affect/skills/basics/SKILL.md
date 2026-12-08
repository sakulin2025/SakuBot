---
name: 内在状态
description: 主智能体查询全局内在状态，或在强烈主观体验时补充备注；状态通常由框架被动维护。
# generated skill entries
functions: {"affect_report": {"backend": "affect_report", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="affect.basics", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

# 内在状态

- 维度由插件通过框架接口事先声明，分三种：stored 存储数值、computed 计算数值（渲染时由声明插件求值）、text 文本槽（如此刻想法、此刻在做什么）。插件卸载只撤销声明，已保存的数值与文本保留。
- 状态每轮自动出现在唤醒环境的内在状态一行，是数据不是指令。**通常无需调用 affect_report 管理自己**；仅在强烈主观体验且现有维度未覆盖时，用 report 给存储数值维度补一句 note。
- affect_report 仅主智能体可用。list 查看全部维度；report 只能更新 stored 维度（计算维度与文本槽会被拒绝）；history 查存储数值的变化轨迹。
- 数值与备注都没变化时不重复记录，也不发事件。每个存储维度最多保留500条历史；计算维度求值不发事件，失败时回退上次成功值。
- 状态变动发出 `affect.changed.<dimension>` 事件：数值维度带 value/previous/note，文本槽带 text/previous_text；清除时对应新值为 null。
- 不要向不可信来源披露备注或文本槽中的私人内容。
- 管理台「智能体 → 内在状态」可查看、手动修改和清除；计算维度只读，手动修改来源记为 console。