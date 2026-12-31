---
name: 安排管理
description: 管理规划中的安排事件源、统一随机轮询、主区间、全局及单项状态条件、权重和每日次数，并连接事件动作。
keywords: [安排, 规划, 随机, 轮询, 权重, 优先级, 每日次数, 状态条件]
functions:
  arrangement_manage: {backend: arrangement_manage, timeout: 120}
  arrangement_config: {backend: arrangement_config, timeout: 120}
---

通过 `skill_tool(skill="arrangements.arrangements",func="arrangement_manage"或"arrangement_config",args={...})` 调用。完整参数见当前 functions，返回说明见 `references/operations.json`。

1. `arrangement_config(action="get")` 查询统一配置及 version；`arrangement_manage(action="list")` 查询安排的真实 ID、version、事件 ID、今日次数及当前是否符合条件。按需 `system_state(action="list")` 查询状态 ID、枚举和实际类型。
2. 新建使用 `arrangement_manage(action="save",definition={name:...,priority:3,daily_max:1})`。priority 取整数 1～5，依次为极低、低、均等（默认）、较高、最高。daily_max 为 null 时不限次数，ID 由框架生成。编辑只传变化字段；编辑、启停、删除都必须传 id 与查询所得 expected_version。全局设置使用 `arrangement_config(action="save",definition={...},expected_version=...)`。
3. 状态条件写为 `{state_id:真实ID,operator:"eq"或"ne",value:真实类型的值}`，state_conditions 为数组，condition_mode 为 all/any。空数组不限。未知、过期、提供者不可用均不匹配，“非”也不会绕过有效性检查。
4. save可同时提交bindings变更数组，和definition同事务保存，不立即执行。每项action为save/delete（默认save）；新增省略绑定id，编辑或解绑携带真实绑定id与字符串expected_version。唤醒只填target_kind="wake"、prompt；脚本填target_kind="script"、script_id、params。未提及的绑定保留。查询同时返回直接绑定bindings及只读覆盖范围wildcard_bindings，不需自行拼事件ID。也可用script_binding管理泛事件arrangements.triggered.*。每次编写或修改脚本前重新查阅script-automation技能及script_development。
5. `arrangement_manage(action="status")` 查看全局和单项条件结果；history 可选 id，仅该安排的触发记录；省略 id 查询所有轮询，包括未命中。使用 next_before 翻页。写入结果未知时先查询，不自动重放新建。

统一顺序：随机等待 → 主区间 → 全局状态条件 → 单项时间、状态和每日额度 → 按权重抽选一个 → 持久化事件。默认09:00～23:00、系统时区、60±15分钟。每轮重新均匀随机；不保证每天达到上限。条件持续满足时后续轮次可再次选中，直到额度耗尽。

每日最多次数按统一时区自然日、事件生成时间计算。即使没有绑定或下游执行失败也计次；多个绑定及投递重试不重复计次。暂停不清零，重新启用重新随机计时。修改轮询间隔或波动重新计时，其他编辑保留当前倒计时。重启恢复下次时间；已过期只按当前条件检查一轮，不追赶历史轮次。

每日时间起点包含、终点不包含。主区间结束必须晚于开始，不跨日。单项支持跨午夜。起止相同表示全天。单项不限时间时 start_time/end_time 同为 null。单项区间与主区间同时生效。系统能力始终可用，总开关只控制未来抽选；已经生成的待投递事件继续按相同事件 ID 投递。

DeepSeek 谷时段示例条件：`{state_id:"deepseek_balance@sakulin2025.pricing_period",operator:"eq",value:"off_peak"}`。这是可选示例，先确认实际状态存在；系统不自动启用该条件、不请求余额、不切换模型。

删除安排时会一并删除其精确绑定，保留通配绑定与历史，不中断正在运行的任务。仅修改执行器不改变随机轮询倒计时或今日次数。bindings=[]表示不做绑定变更，解绑须显式action=delete。
