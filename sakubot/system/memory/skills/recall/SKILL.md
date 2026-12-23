---
name: "长期记忆"
description: "检索历史事实、文档与事件，保存或更新明确记忆。"
# generated skill entries
functions: {"event_search": {"backend": "event_search", "timeout": 120}, "memory_search": {"backend": "memory_search", "timeout": 120}, "memory_write": {"backend": "memory_write", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="memory.recall", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

检索需要的事实再回答。只保存明确事实、稳定偏好或用户要求；相同 key 更新，不能把推测保存为事实。

memory_search、memory_write 为主智能体专属，主副本按系统设置开关执行；插件、脚本和插件智能体不能转调，插件智能体也不会自动召回长期记忆。event_search 保持原有通用范围。网页记忆管理使用经过认证的管理接口。
