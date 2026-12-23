# 定时事件源与快捷执行器

「定时任务」的默认页签（`/system/planning`）管理持久化的具名时间源。时间源只产生 `timers.triggered.<任务ID>`，泛事件为 `timers.triggered.*`。执行器使用现有唤醒主Agent或脚本绑定；源窗口内可配置全部直接绑定，一次保存。安排窗口和「游乐场 → 触发绑定」复用相同执行器表单。

## 时间和持久化

规则为一次性once（含时区ISO8601的at）、固定间隔interval（interval_seconds，30～31536000秒）或每日daily（daily_time为HH:MM、timezone默认为Asia/Shanghai）。新建默认interval、300秒。一次只使用一种规则，非当前规则字段清空。一次性时间统一保存为UTC瞬间，页面用选择的IANA时区编辑，避免仅编辑动作就改变触发瞬间。

每个源有独立的稳定id、配置version、next_at和completed。未绑定也可产生事件；增加绑定不会创建额外时钟。修改名称、执行器或启停保留next_at；修改时间规则重新计算next_at并清除完成状态。暂停保留调度状态，恢复时若过期，重复任务最多补一次；一次性完成后next_at=null、completed=true，编辑动作不会重放，须修改at重新安排。每日计算保留夏令时规则，跳过不存在的本地时间。

到期生成事件与推进时钟在同一SQLite事务内完成，表为timer_sources、timer_events。事件载荷含timer_id、name、timing、timezone、scheduled_at和observed_at（Unix秒）。事件UID使用源ID、配置版本与原计划时间；持久化待投递记录拥塞时沿用同一UID退避重试，通过现有事件总线按绑定ID与事件UID去重。查看历史可区分生成、待投递和已投递；已投递不代表动作成功，执行结果由现有执行记录查询。

## 人和Agent的快捷配置

技能timers.schedules提供schedule_manage，arrangements.arrangements提供arrangement_manage，两者的save均接受definition和bindings变更数组。编辑源提供源整数expected_version；每个已有绑定的编辑或删除提供该绑定的字符串expected_version。任何配置、脚本参数或版本校验失败均不保存源和绑定，保存本身不触发动作。

```json
{"action":"save","definition":{"name":"每日计划","timing":"daily","daily_time":"09:00","timezone":"Asia/Shanghai"},"bindings":[{"target_kind":"wake","prompt":"整理今天的计划"}]}
```

脚本执行器填写target_kind="script"、查询取得的script_id和params。bindings每项action为save/delete（默认save），新增省略绑定id，修改和解绑指定真实id及expected_version；未提及的绑定保留，bindings=[]不清空。name可省略自动命名，高级字段沿用既有失败策略、正文附加资料和发送到主对话源选项。只需调整执行器时可省略definition，仍需源版本。

查询list/get/status返回event_source、next_at、completed、error、bindings、wildcard_bindings、binding_count。组件展示直接绑定与命中的通配绑定，通配绑定只读，使用“前往管理”修改，防止影响其他源。新建窗口取消不会留下源或绑定；修改失败保留草稿。通用script_binding也支持按source列出精确绑定和覆盖该源的通配绑定，已有绑定的save/delete须expected_version。所有入口共享同一验证、持久化和授权边界，不提升调用方身份。

history可选id、limit（默认50，1～200）、before（上页next_before），返回items和next_before。删除源时同时删除精确绑定、取消这些绑定尚未开始的排队脚本；保留通配绑定、历史和已经运行的脚本。已经生成的事件仍使用原UID投递，但已删除的绑定不再接受新任务。

## 单向迁移

旧schedules表只保留审计快照，不再运行原来的直接执行循环。启动时按timers:event-sources:v1标记幂等迁移，每个旧任务保持ID、next_at和有效启停，script转换为现有脚本绑定并保留脚本参数与有效失败策略，wake转换为直接唤醒绑定。旧context/notify及无效目标、参数等无法无损转换的任务保留原始记录，并以停用状态和原因呈现，绝不默默改成唤醒。

旧timers.schedule.*参数订阅按原参数哈希创建共享具名时间源，保留automation:timer状态中的next_at/done，改写对应绑定并保留绑定ID。旧订阅实现移除，不同时运行新旧时钟。旧mode/content/script_id等schedule_manage顶层执行字段不再接受；执行配置改用bindings。迁移需以活动脚本注册表为准检查调用，发现旧接口调用显式保存新版本，不靠旧参数适配。

前端共享组件位于components/events：SourceBindings为源窗口的绑定面板，ExecutorFields为两种执行器的表单，Parameters按脚本参数定义生成输入。首次接入仅安排、定时任务和通用绑定编辑；日历/日程本轮不接入。
