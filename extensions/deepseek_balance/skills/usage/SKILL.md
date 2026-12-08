---
name: deepseek_balance
description: 用户问 AI 剩余饭钱、大白饭、经费或账户额度时主动查询。
# generated skill entries
functions: {"deepseek_balance": {"backend": "deepseek_balance", "timeout": 120}, "deepseek_pricing_period": {"backend": "deepseek_pricing_period", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="deepseek_balance.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

deepseek_balance 使用当前 Agent 模型供应商，可显式指定 provider_id。仅支持 DeepSeek 官方，按实际币种返回金额，不编造为剩余 token 或对话次数。主动查询仅在需要时调用；后台轮询由配置控制。


峰谷状态为 `deepseek_balance.pricing_period`，由插件自动更新，无需建立日历订阅。先用 `system_state(action="get",id="deepseek_balance.pricing_period")` 查询；必须同时检查status==valid，不把unknown/unavailable当作off_peak。只读状态不可由Agent修改。可绑定事件 `states.changed.deepseek_balance.pricing_period`。
