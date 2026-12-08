---
name: qweather
description: 城市地理检索与天气、预报、降雨、空气质量等查询。
# generated skill entries
functions: {"qweather_geo": {"backend": "qweather_geo", "timeout": 120}, "qweather_weather": {"backend": "qweather_weather", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="qweather.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

地点默认值不是实时位置，重名先选准确地点。优先 overview、3天预报、24小时预报和缓存。自然聊天不主动报供应商名称或附来源；用户询问来源再如实回答。失败代表未知。
