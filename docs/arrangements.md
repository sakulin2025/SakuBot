# 安排

「待办清单 → 安排」（`/system/planning?tab=arrangements`）管理单项安排、执行器和轮询记录。右上角「自主规划」是安排调度总开关，即时保存并控制后续调度轮次。「设置 → 唤醒与主对话 → 安排调度」管理调度规则并自动保存。内建系统能力 `arrangements` 始终加载，动作由事件与脚本绑定配置。

## 配置和轮询

全局配置含 enabled、每日 start_time/end_time、interval_minutes、jitter_minutes、state_conditions、condition_mode。默认开启，09:00～23:00、60±15分钟、无状态限制。主区间不能跨日，结束时间必须晚于开始时间。查询返回的 timezone 由「设置 → 系统维护 → 时区」统一管理。首次启动优先读取容器 TZ，再读取系统时区，无法识别时使用 UTC。升级时沿用已有安排时区。

主导览以系统时区显示今日待办。清单合并今天的下一次随机抽选和各定时任务的下一次触发时间，按时间先后排列。随机安排清单显示已启用的单项安排。

主导览的规划频率卡片默认折叠，显示当前规划间隔。展开后的横条提供七档，依次为关闭、6 小时 ±30 分钟、3 小时 ±20 分钟、2 小时 ±20 分钟、1 小时 ±15 分钟（默认）、30 分钟 ±15 分钟、15 分钟 ±10 分钟。选档立即保存。设置里的自定义值按平均间隔映射到最近的开启档位，距离相同取较低频的一档。横条显示实际间隔和波动，手动选择一档时应用该档的数值。最高档显示「额度使用量较大」。

主 Agent 实际运行期间，以及运行结束后的 5 分钟内，调度暂停抽选并保留已计划的时间。冷静期结束后，已到期的抽选按当时的时间和状态条件检查一轮。

轮询等待从 `[interval_minutes-jitter_minutes, interval_minutes+jitter_minutes]` 均匀随机取值，分钟转换为秒。波动可为零，须小于正的间隔。每轮按当前时间检查主区间和全局条件，再筛选单项时间、状态、每日额度，从候选按正数 priority 权重抽选一个。概率为自身权重除以候选权重总和。无命中也重新随机等待；时间区间开放或状态改变不额外产生轮次。

每项 data 含 name、enabled（默认true）、priority（整数1～5对应极低、低、均等、较高、最高，默认3，旧数字权重一次性迁移为3）、daily_max（默认1，null表示不限次数）、start_time/end_time（默认null）、state_conditions（默认[]）、condition_mode（默认all）。时间起含止不含，支持跨午夜，起止相同表示全天；单项不限时间时两端均为null，否则同时填写HH:MM。单项和主区间同时生效。

状态规则为 `{state_id,operator:"eq"|"ne",value}`，值保留JSON实际类型；all表示全部满足，any表示任一满足，空条件不限。复用 `runtime.states.conditions(...,unknown="block")`。未知、过期、缺失或提供者卸载均不匹配，“非”不能将其解释为事实。可选示例：`deepseek_balance.pricing_period == "off_peak"`；不会自动安装该条件或切换模型。

每日上限按统一时区自然日内已经生成的事件计算，不保证每天达到上限。同项后续仍可参与直至额度耗尽。未绑定、绑定多个动作、下游执行失败均不改变计次；投递重试不再计次。修改时区后按新时区当天的实际起止时间统计已生成记录。

## Agent 与认证 HTTP

技能 `arrangements.arrangements` 提供 `arrangement_manage` 和 `arrangement_config`；也注册同名工具供已有自动化及按需工具组使用。均沿用现有授权与工具可用性检查。

- `arrangement_manage(action="list"|"get"|"save"|"delete"|"status"|"history",id?,definition?,expected_version?,bindings?,limit?,before?)`。新建save省略id，框架生成稳定ID，编辑和删除必须提供真实id及当前expected_version。definition是部分更新；未提供字段保留。list/get提供event_source、version、today_count、eligible、reason和条件结果。status返回全局及单项状态。history可按id筛选，省略id则包含所有轮询；limit默认50、1～200，使用next_before分页。
- `arrangement_config(action="get"|"save",definition?,expected_version?)`。save必须提供当前expected_version；返回data、version、next_at和last_result。状态变动、轮询和计次不改变配置编辑版本。
- `GET /api/system/arrangements/catalog` 返回状态、配置、安排与状态表目录；`GET /api/system/arrangements/config` 返回配置。`POST /api/system/arrangements/config` 和 `POST /api/system/arrangements/manage` 分别接收上述同名工具参数，共用同一业务逻辑。

save可同时提交bindings变更，在一次事务中保存安排和对应唤醒/脚本绑定。新增省略绑定ID；编辑、解绑携带绑定ID及其expected_version，未提及的绑定保留。也可用script_binding单独管理泛事件。源窗口内直接展示并修改执行器，通配绑定只读并可前往管理。详见[定时事件源与快捷执行器](timers.md)。开发或修改脚本前须重新查阅script-automation技能及script_development的当前文档。

## 事件和持久化

泛事件：`arrangements.triggered.*`；实际事件：`arrangements.triggered.<id>`。支持具体ID、通配绑定与现有临时监听。payload为普通字典：

```json
{"arrangement_id":"由框架生成的实际ID","name":"阅读","priority":3,"round_id":"实际轮次ID","triggered_at":0,"scheduled_at":0,"local_date":"2026-12-12","timezone":"Asia/Shanghai","today_count":1}
```

时间为Unix秒；例中的0仅表示字段类型。事件UID为`arrangement:<round_id>`。完整事件遵循既有`{id,source,at,data}`协议，以上字段位于data内。

全局配置写入 `/data/config.json` 的 `arrangement_schedule`。升级时导入 SQLite 中的旧配置与编辑版本，沿用已计划的下次轮询时间。`arrangement_settings` 保存轮询时间、最近结果及已应用的时钟版本。调度器根据该版本补做已保存配置中的时钟变更，继续使用同一个已抽取的时间。`arrangements` 和 `arrangement_rounds` 保存单项安排和轮询记录。

每轮在同一事务中保存抽选结果、事件载荷、待投递状态和下次时间，当日计数从已生成记录统计。事务内无 await 或带自动 commit 的存储调用。队列拥塞时使用相同 UID 退避重试，既有事件总线按绑定 ID 与事件 UID 去重。记录保留 attempts、retry_at、error 和投递状态供诊断。未绑定事件正常完成投递。

重启保留next_at，已过期只按当前条件检查一轮。总开关暂停不清零，重启和无关编辑不改变已抽取的倒计时。重新启用或修改轮询间隔、波动重新计时。已经生成的待投递事件继续投递；删除安排同时移除精确绑定，保留历史、通配绑定和已经运行的任务，ID不复用。该功能不迁移或改写已有定时任务和日历。
