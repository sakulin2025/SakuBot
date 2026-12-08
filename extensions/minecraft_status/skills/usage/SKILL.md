---
name: minecraft_status
description: Minecraft 服务器目录、状态查询与人数/在线变化主动事件。
# generated skill entries
functions: {"minecraft_alerts": {"backend": "minecraft_alerts", "timeout": 120}, "minecraft_servers": {"backend": "minecraft_servers", "timeout": 120}, "minecraft_status": {"backend": "minecraft_status", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="minecraft_status.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

先用 minecraft_servers list 识别名字和别名，再调用 minecraft_status。人数样本可能不完整，不可达不等于确定关服。提醒用 minecraft_alerts，新规则 target 默认 main；需要固定私聊/群聊时填 private:号码/group:号码。所有事件进入唯一主 Agent 队列，不另建聊天上下文。

服务器事件均为泛来源：minecraft_status.observation.*、status_changed.*、server_online.*、server_offline.*、players_changed.*、players_increased.*、players_decreased.*、players_joined.*、players_reached.*、players_below.*（后九项也加 minecraft_status. 前缀）。具体后缀为保存的服务器 ID。可按 server_id 筛选，人数阈值事件按 threshold 筛选，留空服务器表示全部。首次基线不报开关服；关服沿用连续失败确认，不直接断言服务器已关闭。
