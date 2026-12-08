# 热量日历

以本地自然日记录摄入与消耗，单位 kcal。特殊标签按类型和日期唯一，自定义标签可重复；增删改记录不会改变确认状态，只有已确认日期进入月度和累计汇总。提供日历页面、Agent 工具和饮食估算 Skill；默认按 `Asia/Shanghai` 日期处理。

数据保存在框架的 `data/sakubot.sqlite3` 日历表中，所属日历为 `calories`，依赖启用“日历与日程”。旧的 `data/plugin_data/calorie_calendar/calories.sqlite3` 首次升级时只读导入且保留，不再写入。日确认资料使用 `day:calories:YYYY-MM-DD` / `calorie_calendar` / `confirmation`。卸载插件保留共享日历资料，清理需显式操作日历。

图片分析依赖当前会话的图片理解能力，品牌热量查询依赖 Agent 可用的联网或营养工具；此插件不自带食品数据库和健康设备接口。估算值不是精确测量。

<!-- native-skills:start -->
业务函数使用 `skill_search → skill_read → skill_tool(skill,func,args)`，直接执行，不需要工具加载。逐步交互工具以插件或 MCP 服务器为单位，通过 `tool_search → tool_load(type,id)` 整组加载。
<!-- native-skills:end -->
