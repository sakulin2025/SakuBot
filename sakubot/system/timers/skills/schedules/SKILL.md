---
name: 定时事件与执行器
description: 创建和管理一次性、每日或固定间隔的定时任务，并在一次调用中配置唤醒主Agent或运行脚本的绑定动作。
keywords: [定时, 提醒, 每日, 间隔, 自动化, 执行器, 事件绑定]
functions:
  schedule_manage: {backend: schedule_manage, timeout: 120}
---

通过 `skill_tool(skill="timers.schedules",func="schedule_manage",args={...})` 调用，具体参数以 functions 为准，返回结构见 references/operations.json。

- action=list/get/status 查询事件源、整数version、next_at、completed、直接绑定bindings和覆盖来源的wildcard_bindings。编辑或删除必须提供id与当前expected_version。
- action=save，definition只存名称、启停、时间规则。timing为once/interval/daily；once填含时区ISO8601的at；interval填interval_seconds（30～31536000，默认300）；daily填daily_time（HH:MM）和timezone（默认Asia/Shanghai）。每次选择一种规则；修改绑定、名称或启停不会重置已抽取的下次时间。暂停期间过期的重复任务恢复后最多补一次。
- bindings可与definition一起提交，先校验全部变更再同事务保存。每项action=save/delete（默认save）；新增省略绑定id，编辑、解绑需绑定id和该绑定的字符串expected_version。未提及的绑定保留，不要把通配绑定放入当前源的变更列表。
- 唤醒绑定只需target_kind="wake"、prompt；脚本绑定只需target_kind="script"、真实script_id、params。name可省略自动命名。高级字段包括enabled、on_failure、failure_threshold、cooldown_seconds、send_result_to_source、wake_details。保存不产生触发、不执行动作。
- 新建时不需拼接事件名称或分两次调用；返回event_source为timers.triggered.<实际ID>，泛事件为timers.triggered.*。只创建源而不配置bindings也允许，未绑定不会唤醒或运行脚本。
- action=history可选id，返回{items,next_before}；limit默认50、1～200，before使用上页next_before。生成时间与动作执行结果分开，重试沿用同一事件UID。
- action=delete同时删除此源的精确绑定，保留通配绑定和历史，不中断正在运行的脚本。已生成事件仍按原UID投递，但已删除的绑定不会再接受新任务。
- 一次性源完成后completed=true、next_at=null；修改执行器不会重新触发，重新安排须修改at。定时源独立于主Agent启停运行。旧mode/content/script_id等顶层执行字段已移除，使用bindings；不要重试旧参数。

创建每日唤醒的一次调用示例：

```json
{"action":"save","definition":{"name":"每日计划","timing":"daily","daily_time":"09:00","timezone":"Asia/Shanghai"},"bindings":[{"target_kind":"wake","prompt":"整理今天的计划"}]}
```

需要脚本时先查询实际脚本ID和参数。每次新建或修改脚本必须重新阅读script-automation技能及script_development的当前文档。写入结果未知时先查询，不自动重复创建。
