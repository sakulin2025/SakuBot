---
name: deepseek_balance
description: 用户问 AI 剩余饭钱、大白饭、经费或账户额度时主动查询。
---

deepseek_balance 使用当前 Agent 模型供应商，可显式指定 provider_id。仅支持 DeepSeek 官方，按实际币种返回金额，不编造为剩余 token 或对话次数。主动查询仅在需要时调用；后台轮询由配置控制。


启用插件后会预置状态对象 `deepseek_pricing`（可选值peak=高峰、off_peak=空闲），并声明状态提供者 `deepseek_balance.peak_periods`。峰谷是状态变动，不是日程；订阅params为`{"state_id":"deepseek_pricing","holiday_policy":"statutory"}`，状态须事先定义才能变动。先查询 `calendar_subscription(action="providers")` 和 `calendar_state(action="list")` 获取当前接口与状态，不凭记忆写字段。北京时间周一至周五9–12、14–18高峰，其他时段为空闲；排除中国法定假日，补班周末仍为空闲；arrangement口径按整个放假区间。来源：https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ 。规则快照2026-11-17，覆盖2026–2027，未知年份不推断。状态切换发出 `calendar.state.changed.personal.deepseek_pricing` 事件，可绑定脚本或wake。`deepseek_pricing_period` 可以查询当前时段和下一变化点，不调用余额接口、不切换模型。
