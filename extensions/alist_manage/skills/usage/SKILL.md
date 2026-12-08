---
name: alist_manage
description: AList 第一层目录权限与文件读写。
# generated skill entries
functions: {"alist_browse": {"backend": "alist_browse", "timeout": 120}, "alist_scan_folders": {"backend": "alist_scan_folders", "timeout": 120}, "alist_write": {"backend": "alist_write", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="alist_manage.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

目录 ignore/download/add/delete 分别控制。扫描新目录默认忽略，不绕过第一层目录策略。写操作先预览并确认，禁止通过添加覆盖已有文件。
