# DeepSeek 余额轮询

插件设置默认启用轮询，间隔 120 分钟，预警值 10（支持小数）。供应商 ID 留空查询全部 DeepSeek 官方供应商，也可指定单个 ID；复用框架 Key。

首次成功查询只建立基线，此后仅在余额从大于阈值变成小于或等于时触发。持续低于不重复触发，恢复后再次跌破可重新触发。币种分别判断，基线持久保存。账号或阈值变动后重新建立基线；查询失败保留原基线，手动查询不改变基线。启用、重载、保存设置后等待一个间隔再查询。

## 触发源

`deepseek_balance.balance_low.*`（余额跌至预警值）。绑定参数 `provider_id`、`currency` 均可留空匹配全部。

事件 data：`provider_id`、`provider_name`、`currency`、`previous_balance`、`balance`、`threshold`、`fetched_at`。金额为十进制字符串，不包含密钥。

在脚本页面绑定此触发源，由脚本决定直接处理或唤醒主 Agent。插件不会自行发送通知或注入上下文。示例：

```python
async def main(ctx):
    data = ctx.event['data']
    await ctx.wake(
        f"DeepSeek 余额预警：{data['provider_name']}，"
        f"{data['previous_balance']} → {data['balance']} {data['currency']}，"
        f"预警值 {data['threshold']}。请按需提醒主人。",
        data=data,
    )
```

停用插件自动停止轮询、撤销触发源，已有绑定保留。

## 峰谷状态

插件预置状态对象 `deepseek_pricing`（DeepSeek 计费时段，可选值peak=高峰、off_peak=空闲），并声明状态提供者 `deepseek_balance.peak_periods`。峰谷以状态变动表达，不再生成日程；旧版订阅生成的日程会在加载时自动清理。订阅params为`{"state_id":"deepseek_pricing","holiday_policy":"statutory"}`；状态须事先定义可选值才能变动。源规则来自https://api-docs.deepseek.com/zh-cn/quick_start/pricing/ ，快照2026-11-17；官方中国假日覆盖2026–2027。北京时间工作周周一至周五09–12、14–18高峰，排除法定假日，其他时段空闲；补班周末仍为空闲。statutory按法定日期字面口径，arrangement按整个放假区间。未知年份不推断，状态保持不变。

状态切换发出 `calendar.state.changed.<calendar_id>.deepseek_pricing` 事件（value/previous/at/next_change），可绑定脚本或wake；前端“日历与日程 → 状态”可见当前值并手动切换。

`deepseek_pricing_period(at?:string,holiday_policy?:string)`返回`known:bool,at:ISO字符串,category:peak|off_peak,start/end:ISO字符串,holiday:节假日对象,holiday_policy:string,source:URL,rule_version:string,next_change:ISO字符串|null,models:字符串数组`；覆盖未知时仅返回known=false/at/source/rule_version。此方法和订阅均不查询余额，不改变模型，也不代表今后官网规则不会变更。

## 系统状态

插件声明只读状态 `deepseek_balance.pricing_period`（peak 高峰 / off_peak 空闲），由插件内部立即计算、定时续期并在边界更新，不需要日历订阅。未知覆盖期标为unknown；卸载标为unavailable。事件为 `states.changed.deepseek_balance.pricing_period`。其他插件可用该状态作为运行条件。定价规则和查询工具沿用原实现。

<!-- native-skills:start -->
业务函数使用 `skill_search → skill_read → skill_tool(skill,func,args)`，直接执行，不需要工具加载。逐步交互工具以插件或 MCP 服务器为单位，通过 `tool_search → tool_load(type,id)` 整组加载。
<!-- native-skills:end -->
