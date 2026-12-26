# 会话端点

在运行设置的「唤醒与主对话」中开启会话端点并保存。两个接口都要求请求头 `Authorization: Bearer <管理令牌>`。仅向可信客户端提供令牌，它拥有完整管理权限。使用 HTTPS/WSS，不在 URL 中传令牌。浏览器原生 WebSocket 无法自定义此请求头，请使用支持握手请求头的客户端。

所有请求共用主 Agent 上下文，网页保留历史。响应通道按连接和单次请求隔离，不提供上下文隔离。未连接表示当前没有正式 WebSocket。固定源 `messaging.endpoint` 可信、同步工具、禁止作为降级目标。

## 单次询问

```sh
curl -N "$BASE/api/conversation/ask" \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"text":"今天有什么安排？","request_id":"q1"}'
```

POST 以 SSE 返回，每个事件使用单行 JSON 的 data 字段和同名 event 字段。忽略冒号开头的心跳。收到 run.finished 或 disconnected 后结束。断线不取消已提交的工作，不补发。每次请求都排队，既不占用持续连接，也不会被其他运行吸收。运行结束后恢复此前来源，保留 Agent 主动切换。临时运行期间新连接取得使用权时，临时回复仍只交给原询问，恢复目标更新为会话端点。

## 持续连接

```python
import asyncio, json, os, websockets

async def main():
    async with websockets.connect(os.environ['WS_URL'], additional_headers={
        'Authorization': 'Bearer ' + os.environ['TOKEN']}) as ws:
        async for frame in ws:
            event = json.loads(frame)
            print(event)
            if event['type'] == 'connected':
                await ws.send(json.dumps({'type': 'ask', 'text': '你好', 'request_id': 'q1'}))
            if event['type'] == 'disconnected':
                break

asyncio.run(main())
```

WS_URL 取设置中的完整地址，路径为 /api/conversation/ws。使用支持 additional_headers 的 Python websockets 客户端。收到 connected 后可连续发送 ask。正式接入自动选择该源，其他唤醒仍可切换来源。普通断开保留当前源，后续普通投递遵循框架降级规则。已断开的客户端任务不转发给新客户端。

|事件|处理|
|---|---|
|waiting|等待原端工作结束，不能提问。关闭连接或发送 `{"type":"cancel_wait"}` 取消|
|draining|原端暂停输入，继续接收已受理的运行及排队任务结果|
|resumed|等待已取消，原端可以继续输入|
|disconnected|停止自动重连。reason 为 replaced（4001）、busy（4002，已有等待者）、disabled（4003）或 cancelled（4000）|
|error|code 为 busy、duplicate_request 或 invalid_request，纠正后再发送|

## 共用事件

文本最多 200000 字符，不能为空白。request_id 可选，最多 128 字符，省略时自动生成。同一连接的在途请求 ID 不能重复，重试不保证幂等。seq 在各通道内递增。accepted 确认受理，run.started 表示开始，tool.started、tool.completed、tool.failed 提供 call_id、name 和可用的展示信息或 duration_ms，不返回原始参数及工具输出。run.finished 的 status 为 done、failed 或 interrupted。运行事件使用 run_id，关联请求时附 request_id，合并唤醒的 request_ids 在结束时列出。主动推送可能没有关联请求。

```json
{"type":"message","seq":4,"run_id":"r","request_id":"q1","request_ids":["q1"],"response_id":"m","part_index":0,"content":{"type":"text","text":"已完成"}}
```

每次主动发送和最终回复按内容块分别输出，使用 response_id 和从零开始的 part_index 关联。没有模型草稿增量。image、audio、video、file 使用 url，可带 name 和 mime。仅对同源 /api/conversation/files/ 相对路径附带管理令牌，引用一小时有效，重启或停用后失效。外部 HTTP(S) 媒体原样提供，绝不能向外部地址发送管理令牌。
