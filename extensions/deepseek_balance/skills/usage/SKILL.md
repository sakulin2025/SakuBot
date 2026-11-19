---
name: deepseek_balance
description: 用户问 AI 剩余饭钱、大白饭、经费或账户额度时主动查询。
---

deepseek_balance 使用当前 Agent 模型供应商，可显式指定 provider_id。仅支持 DeepSeek 官方，按实际币种返回金额，不编造为剩余 token 或对话次数。主动查询仅在需要时调用；后台轮询由配置控制。


峰谷状态为 `deepseek_balance.pricing_period`，由插件自动更新，无需建立日历订阅。先用 `system_state(action="get",id="deepseek_balance.pricing_period")` 查询；必须同时检查status==valid，不把unknown/unavailable当作off_peak。只读状态不可由Agent修改。可绑定事件 `states.changed.deepseek_balance.pricing_period`。
