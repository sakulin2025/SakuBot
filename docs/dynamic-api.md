# 动态 API 与 Webhook

系统功能 → 游乐场 → 对外端点。框架拥有端点目录、HTTP 接收、事件收件箱和响应关联。手动端点由页面和 `api_endpoint` 共同维护。插件声明项只读，其配置仍由插件保存。

## 手动端点

`api_endpoint(action='create', values={...})` 创建，`list/get/update/delete` 查询和维护。更新、删除提供 `id`。`get` 返回最近 20 次事件请求和当前 API 文档。创建不会自动添加业务动作：用返回的 `source` 通过 `script_binding` 或 `event_listen` 连接脚本或唤醒。

通用字段：`name`、`description`、`path`、`mode`、`methods`、`enabled`、`require_auth`。路径是 `/endpoints/manual/` 下的相对路径，支持字母、数字、下划线、连字符及分层 `/`；端点 ID 和事件来源不随路径改名而变化。端点按路径和方法检查冲突。新端点默认启用并要求管理令牌。

| mode | 方法 | 请求和响应 |
| --- | --- | --- |
| event | 默认 POST，可选 GET/POST/PUT/PATCH/DELETE | 接收 JSON、表单或文本，发布 `apis.request.<id>`，按响应策略返回 |
| state_update | POST/PUT/PATCH | 配置一个 `state_id`；JSON `{value, expected_version?}`；返回更新后的完整状态 |
| state_query | GET | 配置 `state_ids`；返回 `{items:[状态]}` |

更新状态仅接受 `origin=manual` 的表项，即使插件状态声明为 readwrite 也不允许经此入口更新。版本不匹配返回 409。查询可选择手动与插件状态；`unknown/unavailable` 的历史值不能当作当前有效结果。

## 事件响应

`response_mode=immediate` 默认。框架先持久化接收，再返回 `response_status`（默认 202）和固定 `response`。默认响应为 `{request_id, status:"accepted"}`，可配置 JSON 与 200～299 状态码；接收确认不代表业务完成。

`response_mode=wait` 保持 HTTP 连接等待业务响应，`timeout` 默认 10 秒，可设大于 0 且不超过 300 秒。计时包含事件排队时间。事件 data 包含：

| 字段 | 含义 |
| --- | --- |
| request_id / endpoint_id | 框架生成的请求 ID / 端点 ID |
| method / content_type | HTTP 方法和内容类型 |
| query | 单值字符串或多值字符串数组 |
| headers | Content-Type、User-Agent、Origin、X-Request-ID、Idempotency-Key 等白名单头 |
| body | JSON 值、表单对象或文本 |
| received_at | UTC ISO8601 接收时间 |
| response_mode / response_deadline | 响应策略 / 截止 Unix 秒，立即响应时为 0 |
| identity_verified | 固定 false，外部字段不授予主人身份 |

既有脚本入口保持 `main(ctx, event, tools)`：

```python
async def main(ctx, event, tools):
    request = event["data"]
    await tools["api_respond"](
        request_id=request["request_id"],
        body={"received": request["body"]},
        status_code=200,
    )
```

Agent 可通过 `wake_event_info` 读取 `trigger_event.data.request_id`，调用同一工具。脚本通过 `script_wake` 转交 Agent 时，框架保留实际触发事件关联。仅当前执行关联的请求可以回复，第一次回复生效；脚本普通 return 保存为执行结果，不自动回复 HTTP。

等待响应的请求始终独立排队，不参与 merge/skip 合并；同脚本仍串行。没有可用处理方或处理队列满返回 503；超时返回 504；连接关闭、关闭端点、卸载或框架退出后不能再回复。HTTP 结束不会撤销已启动业务。204、304 不发送正文。服务鉴权失败返回 401，请求格式错误返回 400，未启用入口返回 404，方法不符返回 405。要求鉴权的端点只接受 `Authorization: Bearer <管理令牌>`，不再接受 `X-API-Key`。

可发送 `Idempotency-Key` 按端点在 24 小时内去重，同键同内容复用请求及响应，同键不同内容返回 409；超时响应也会复用，重新发起业务须使用新键。事件持久收件箱按稳定 UID 重投递，既有绑定按绑定 ID 与事件 UID 去重，业务自身仍应处理外部副作用的幂等性。最近事件请求保留七天，页面展示最近 20 条。消息预算沿用框架事件限制，此入口不提供文件上传模式。

## 鉴权与管理接口

对外端点不再使用独立 API Key，也不提供 Key 的生成、列表、改名或删除接口。`require_auth=true` 的端点统一要求与管理后台一致的 `Authorization: Bearer <管理令牌>`；`require_auth=false` 的入口按声明公开接收，插件可另行验证服务凭据。

后台管理和对外端点共用同一个管理令牌，可在「运行设置」中修改。修改后旧令牌立即失效，相关调用方需改用新令牌。

管理接口：GET `/api/service-endpoints`，POST `/api/service-endpoints/actions`，PUT `/api/service-endpoints/settings`。端点动作与 `api_endpoint` 参数相同。GET `/api/service-endpoints/openapi.json` 导出当前动态 OpenAPI 3.1 文档，需管理令牌。

对外基础地址可留空，此时工具和文档返回相对路径；配置后用于组装完整 URL。

## 插件动态声明

```python
self.manage_apis([{
    'id': 'notify', 'name': '通知入口', 'path': 'notify',
    'mode': 'event', 'methods': ['POST'], 'require_auth': True,
    'source': 'notification',
    'response_mode': 'wait', 'timeout': 10,
}])
```

每次原子替换本插件完整列表，ID 为 `<owner>:<local_id>`，路径为 `/endpoints/plugins/<owner>/<path>`。配置不复制到框架手动表，重载由插件重新声明。插件可声明 event/state_update/state_query，或 `mode=handler` 并提供异步 `handler(request)`，原样返回插件响应；handler 的服务凭据由插件验证。

可选 `aliases` 保留本插件 `/hooks/<owner>/` 下的兼容 URL；`expires_at` 为 Unix 秒，0 永久；`event_fields` 是附加事件字段，不能覆盖框架解析和生成的字段。插件事件 source 填局部名称，由框架补全运行时 ID，返回完整来源时使用 `self.event_source("notification")`；仍需用 `trigger_source` 声明事件文档。现有 `Plugin.webhook` 自动纳入只读目录，`Plugin.api` 继续承担后台插件页面接口。

Mattermost webhook 保留插件数据、工具、URL 凭据、当前运行时 ID 下的 `webhook.<id>` 事件、历史请求与旧收件箱。新请求使用框架接收与响应服务，旧收件箱继续排空，升级前的 24 小时幂等凭据继续有效。统一目录按实际入口展示；Slash 继续由 Mattermost 自行验证令牌。
