# SakuBot 管理 API v1

## 接入

1. 读取 `GET /api/version`。当 `supported_api_versions` 包含 `1` 时，使用 `/api/v1/`。框架版本、管理协议版本和插件页面宿主协议版本独立标识。
2. 从 `GET /api/v1/openapi.json` 获取管理接口的 OpenAPI 3.1 契约。文档与版本探测可匿名读取。管理请求使用 `Authorization: Bearer <管理令牌>`。制品下载继续使用不可猜测的能力 URL，避免记录或转发该 URL。
3. 用 `GET /api/v1/status` 验证凭据。根据 `registry_revision` 和 `agents_revision` 更新目录，避免每次轮询重新加载所有数据。

旧的 `/api/...` 入口保留原有请求格式和错误响应。两套路径共享业务处理、幂等记录、任务和上传锁。不要在一次写入超时后自动换路径重试。服务返回的资源链接和上传 Location 可直接使用，兼容未带版本的链接。内部升级探针、Webhook、插件页面和用户配置的公开端点保留原地址。

## 请求与响应

普通 JSON 写入使用 `Content-Type: application/json`。PATCH 仅传发生变化的字段，省略与显式传空值可能有不同含义。成功响应直接返回业务对象或数组。后台任务返回的 `operation_id` 表示已受理，调用方通过 `GET /api/v1/system-operations/{identifier}` 或任务状态流跟踪完成情况。

事件列表、日志和工具调用以数字游标分页。唤醒日志的 `next_before` 是不透明字符串，下一页将它作为 `before` 查询参数原样编码，不能转为数字。聊天历史使用 `before` 和 `has_more`。

框架错误包含稳定的 `code`、可显示的 `detail` 和排查用的 `request_id`。参数校验错误还可能包含 `fields`。响应头 `X-Request-ID` 与错误体使用同一标识。客户端根据状态码和错误码分支，避免分析中文提示。

| HTTP | code | 处理 |
| --- | --- | --- |
| 400 | INVALID_REQUEST | 检查业务输入 |
| 401 | UNAUTHORIZED | 重新认证 |
| 403 | FORBIDDEN | 检查权限 |
| 404 | NOT_FOUND | 刷新资源或能力目录 |
| 409 | CONFLICT | 先读取当前状态 |
| 422 | VALIDATION_ERROR | 按字段修正参数 |
| 500 | INTERNAL_ERROR | 保留请求标识并核对操作结果 |
| 503 | UNAVAILABLE | 等待服务恢复 |

系统和插件的运行时路由通过带鉴权的 `GET /api/v1/capabilities/routes` 发现。返回的 `revision` 对应注册表版本，`items` 提供所有者、路径模板和方法。停用插件后重新查询。动态处理函数可以返回自定义 JSON、文件、流或原生响应，具体字段由对应能力定义。公开服务的文档仍通过 `GET /api/v1/service-endpoints/openapi.json` 下载。

## 实时协议

管理 WebSocket 使用与控制台同源的 ws 或 wss 地址。聊天和状态连接在建立后 10 秒内发送首帧 `{"token":"<管理令牌>"}`。收到 4401 后更新凭据，4403 表示来源不匹配。约 20 秒空闲时服务器发送 `ping`，客户端无需回复。重新连接时使用新快照恢复，忽略已关闭连接的迟到事件。

| 路径 | 接收 | 发送 |
| --- | --- | --- |
| `/api/v1/state/live` | `snapshot.values` 全量替换，`set` 更新 key/value，`remove` 删除 key | 鉴权首帧 |
| `/api/v1/chat/live` | `snapshot` 与聊天历史结构相同，随后是消息、运行、模型、工具及压缩事件 | 鉴权首帧，另可发送 `{"type":"send","client_id":"...","text":"..."}` |
| `/api/v1/conversation/ws` | 对外会话事件 | 握手使用 Bearer 请求头，按[会话端点协议](conversation-endpoint.md)发送 ask 或 cancel_wait |

聊天增量按 `sequence` 排序，断档时重新获取快照。服务端队列溢出时重新同步。仅以 `client_id` 对齐本地待发送消息和 `ack`、`message` 或 `send.error`。工具的 started、resolved 和 completed/failed 可能分开发送，按调用 ID 合并。对外会话连接会改变回复来源，不能用作控制台状态探针。单次询问使用 POST SSE，文件传输支持二进制、multipart 和 tus，遵循服务返回的 Location、Upload-Offset 和 Tus-Resumable。

## 更新契约

在仓库根目录使用项目 Python 环境和 Node.js。导出脚本使用临时数据目录，不启动运行时或访问真实数据库。

```sh
npm ci --prefix scripts/api-client
python3 scripts/api-client/export.py | node scripts/api-client/generate.mjs
python3 scripts/api-client/export.py | node scripts/api-client/generate.mjs --check
python3 -m unittest discover -s tests -p test_management_api.py
npm run build --prefix frontend
```

新增静态路由时，在 `sakubot/management/inputs.py` 声明 JSON 请求模型，处理函数用 `read_body` 读取。已有 FastAPI 原生参数的接口直接复用声明。在 `outputs.py` 登记响应，流式接口在 `router.py` 指定媒体类型。更新生成文件并用 `frontend/src/client.ts` 的 `request` 调用。类型生成仅覆盖常规 JSON 成功响应，文件、SSE、实时通信和动态能力各自使用专用传输。新增字段应保持兼容，删除字段或改变语义时使用新的协议主版本。
