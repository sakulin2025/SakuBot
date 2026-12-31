---
name: calendar_and_schedules
description: 管理日历、重复日程、订阅及日期资料，建立日程事件的脚本或唤醒绑定。
# generated skill entries
functions: {"calendar_data": {"backend": "calendar_data", "timeout": 120}, "calendar_manage": {"backend": "calendar_manage", "timeout": 120}, "calendar_query": {"backend": "calendar_query", "timeout": 120}, "calendar_schedule": {"backend": "calendar_schedule", "timeout": 120}, "calendar_subscription": {"backend": "calendar_subscription", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="calendar.usage", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

每次开发或修改脚本先重新查阅当前插件文档，不凭历史经验猜字段。工具函数就是脚本暴露的方法，`main(ctx,event,tools)` 各参数均为字典。

先 `calendar_manage(action="list")`、`calendar_subscription(action="providers")`，使用真实日历和提供者 ID。时间默认使用系统时区；其他地区显式设置 IANA 时区。全天日程的 end 是不含的结束日。重复系列使用 repeat；单次例外先查实例 ID，再用 `calendar_schedule(action="override")`，不要改订阅导入的源正文。

日程不会自行通知或唤醒。需要提醒时设置 reminders（分钟），再用事件与脚本绑定 `calendar.occurrence.starting.<calendar_id>.<schedule_id>`、`started` 或 `ended`。同一事件可绑定多个脚本/wake，动作各自去重。不要同时用定时任务重复建立同一个提醒。

所有元素都有持久资料空间：calendar/schedule/subscription/record 的 ID；`year:<calendar_id>:YYYY`、`month:<calendar_id>:YYYY-MM`、`day:<calendar_id>:YYYY-MM-DD`；实例 `<schedule_id>@YYYY-MM-DD`；订阅分类 `category:<subscription_id>:<category>`。用 `calendar_data` 的 namespace 分隔业务，写入时带读取的 version 防止无意覆盖。订阅刷新不会覆盖附加资料。

中国节假日订阅来源 `calendar.china_holidays`，首次加载已预装订阅 `china_holidays`（放假+补班），删除后不会自动重建。holiday 是整个官方放假区间，statutory 是法定日期，makeup_work 是补班，adjusted_rest 是放假区间中非法定的日期，weekend 是周六日。当前官方覆盖2026、2027；未覆盖年份不能猜为正常工作日。

状态用 `calendar_state` 管理：先 save 定义 `{title,values:{值:标题}}`，才能 set 切换；值未定义的变动会被拒绝。状态订阅（providers 中 kind=state）按时间自动切换目标状态，params.state_id 指向状态对象。状态变动事件为 `calendar.state.changed.<calendar_id>.<state_id>`，不产生日程。DeepSeek 峰谷是状态 `deepseek_pricing`（peak/off_peak），由余额插件的状态提供者驱动；补班周末仍为空闲，用 `deepseek_pricing_period` 查询当前时段。

热量插件数据位于 calories 日历的 record 对象。继续优先用 calorie_* 方法，它们维护餐次唯一性和统计；不要直接改热量结构。每日确认位于 `day:calories:<date>` / `calorie_calendar` / `confirmation`，确认表示完整可统计，编辑不会取消确认。
