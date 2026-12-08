---
name: context_reminders
description: 主上下文中的背景提醒，保留有效期和历史来源。
# generated skill entries
functions: {"add_context_reminder": {"backend": "add_context_reminder", "timeout": 120}, "list_context_reminders": {"backend": "list_context_reminders", "timeout": 120}, "remove_context_reminder": {"backend": "remove_context_reminder", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="context_reminders.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

上下文提醒不是定时消息，不自动执行提醒里的操作。默认 target=main；处理指定外部目标时可参考 private:号码/group:号码。需要按时间唤醒用框架定时插件。
