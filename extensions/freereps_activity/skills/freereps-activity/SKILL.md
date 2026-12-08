---
name: freereps-activity
description: 按需查询 FreeReps 的运动、健康指标、睡眠和训练详情，处理新训练记录事件。
# generated skill entries
functions: {"freereps_activity": {"backend": "freereps_activity", "timeout": 120}, "freereps_metrics": {"backend": "freereps_metrics", "timeout": 120}, "freereps_sleep": {"backend": "freereps_sleep", "timeout": 120}, "freereps_status": {"backend": "freereps_status", "timeout": 120}, "freereps_workout_detail": {"backend": "freereps_workout_detail", "timeout": 120}, "freereps_workout_report": {"backend": "freereps_workout_report", "timeout": 120}, "freereps_workouts": {"backend": "freereps_workouts", "timeout": 120}}
# end generated skill entries
---

<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="freereps_activity.freereps-activity", func="函数名", args={...})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->

使用 freereps_workouts 查询训练列表，freereps_workout_detail 查询单次训练；合成训练需传列表中的开始与结束时间以查询动作组。freereps_activity、freereps_metrics 和 freereps_sleep 分别查询活动、指标和睡眠。查询数据不足时明确说明，不推测缺失的数值、训练、睡眠或诊断。指标的单位和时间以实际返回数据为准。训练记录到达可能滞后于训练结束，不把新同步误认为刚刚完成。训练事件只携带简短信息；需要时主动查询详情。不同来源可能对应同一次训练，避免重复报告。路线、心率等仅在任务需要时读取或展示。

接口返回的带时区时间统一转换为 Asia/Shanghai（UTC+08:00）；查询日期也按该时区理解。仅有日期的值与数值时间戳保持原样。

需要训练可视化时，使用 freereps_workout_report(id) 在工作空间生成 PNG，再通过 workspace_publish 发送。仅有有效数据的图表才会出现；GPS 背景为无底图轨迹，配速由有效速度采样换算，缺失数据不应推测。

插件仅轮询、去重并发布 freereps_activity.workout_added.*（新增训练记录）；首次建立基线不触发，旧训练补同步也可能触发，不代表刚完成运动。重复同步、状态和详情更新不重复触发。处理方式在“事件与脚本”绑定，可直接唤醒或执行脚本；不要查找插件内的事件规则。训练、健康数据不会自动注入主上下文。
