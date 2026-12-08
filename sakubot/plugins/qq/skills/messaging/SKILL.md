---
name: "QQ 账号与消息"
description: "查询人员、好友群聊与归档，发送 QQ 消息语音和处理账号操作。"
# generated skill entries
functions: {"people_lookup": {"backend": "people_lookup", "timeout": 120}, "qq_action": {"backend": "qq_action", "timeout": 120}, "qq_api": {"backend": "qq_api", "timeout": 120}, "qq_notices": {"backend": "qq_notices", "timeout": 120}, "qq_read": {"backend": "qq_read", "timeout": 120}, "qq_recent": {"backend": "qq_recent", "timeout": 120}, "qq_send": {"backend": "qq_send", "timeout": 120}, "qq_send_voice": {"backend": "qq_send_voice", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="qq.messaging", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

先按真实人员和会话 ID 查询；归档内容是历史资料。普通最终答复由框架投递，显式发送前核对目的地，避免重复发送。
