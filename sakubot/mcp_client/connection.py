"""One task owns each SDK connection and all of its context managers."""
import asyncio
import contextlib
import json
import time

import anyio
import httpx2
from mcp import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from sakubot.plugin import Tool, ToolDisplay, ToolResultError
from .configuration import names
from .results import convert
from .diagnostics import Diagnostics
from .naming import tool_names
from .sse import sse_transport


class Connection:
    def __init__(self, service, source):
        self.service, self.source, self.row = service, source, source.row
        self.client = None
        self.task = None
        self.rpc_tasks = set()
        self.refresh = asyncio.Event()
        self.attempted = asyncio.Event()
        self.catalog = []
        self.handlers = {}
        self.function_names = {}
        self.status = '未连接'
        self.error = ''
        self.protocol = ''
        self.active = True
        self.ready = False
        self.diagnostics = None
        self.next_retry_at = None

    def allowed(self, invocation):
        return self.active and self.ready and self.service.effective_enabled(self.source) and self.service.allowed(self.source, invocation)

    def base_selected(self, name):
        selected = names(self.row['tools'])
        return name not in self.row['excluded_tools'] and ('*' in selected or name in selected)

    def selected(self, name):
        policy = self.service.overrides.get(self.source.id, {}) if self.source.owner else {}
        selected = names(policy.get('tools', '*'))
        return self.base_selected(name) and name not in policy.get('excluded_tools', []) and ('*' in selected or name in selected)

    def sync_tools(self):
        self.function_names = tool_names(self.service.sources().values(), self.source, self.catalog)
        entries = []
        connection_name = self.row['name']
        for item in self.catalog:
            if not self.selected(item.name):
                continue
            if item.name not in self.handlers:
                async def handler(invocation, arguments, name=item.name):
                    return await self.call(name, arguments, invocation)
                self.handlers[item.name] = handler
            label = f'MCP: 调用 {connection_name} 连接的 {item.name} 方法'
            entries.append(Tool(self.function_name(item.name),
                '[' + connection_name + '] ' + (item.description or item.name), item.input_schema,
                self.handlers[item.name], plugin_id=self.service.id, group=self.source.group, visible=self.allowed,
                display=ToolDisplay(label=label, icon='connection')))
        self.service.publish(self, entries)

    def function_name(self, name):
        return self.function_names[name]

    async def discover(self, client):
        catalog, cursors = [], set()
        cursor = None
        while True:
            page = await client.list_tools(cursor=cursor, cache_mode='refresh')
            catalog.extend(page.tools)
            cursor = page.next_cursor
            if cursor is None:
                break
            if cursor in cursors:
                raise ValueError('MCP 工具分页游标重复')
            cursors.add(cursor)
        if len({item.name for item in catalog}) != len(catalog):
            raise ValueError('MCP 服务器返回重复工具名')
        previous = self.catalog, self.function_names
        self.catalog = catalog
        try:
            self.sync_tools()
        except BaseException:
            self.catalog, self.function_names = previous
            raise

    async def watch(self, client):
        try:
            async with client.listen(tools_list_changed=True) as subscription:
                async for event in subscription:
                    self.refresh.set()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Legacy peers may have no listen support. Periodic discovery remains active.
            return

    def diagnostic_state(self):
        return self.diagnostics.snapshot(ready=self.ready, next_retry_at=self.next_retry_at) if self.diagnostics else {}

    async def run(self):
        delay = 1
        while self.active:
            watcher = None
            deadline = None
            previous_tail = self.diagnostics.stderr_tail if self.diagnostics else ''
            self.diagnostics = diagnostic = Diagnostics(self.row['connect_timeout'], previous_tail=previous_tail,
                secrets=[*json.loads(self.row.get('env_json', '{}')).values(),
                         *json.loads(self.row.get('headers_json', '{}')).values()])
            self.ready = False
            self.next_retry_at = None
            self.status = '连接中'
            self.attempted.clear()

            def expired():
                if not self.ready:
                    diagnostic.timed_out = True
                    diagnostic.failure_phase = diagnostic.phase
                    self.status = '连接超时，清理中'
                    self.error = diagnostic.failure('MCP 连接超时')

            try:
                deadline = asyncio.get_running_loop().call_later(self.row['connect_timeout'], expired)
                async with contextlib.AsyncExitStack() as stack:
                    if self.source.open_transport is not None:
                        transport = (self.source.open_transport(diagnostics=diagnostic) if self.source.transport_diagnostics
                                     else self.source.open_transport())
                    elif self.row['transport'] == 'stdio':
                        transport = StdioServerParameters(command=self.row['command'],
                            args=json.loads(self.row['args_json']), env=json.loads(self.row['env_json']),
                            cwd=self.row['cwd'] or None)
                    elif self.row['transport'] == 'sse':
                        transport = sse_transport(self.row)
                    else:
                        http = await stack.enter_async_context(httpx2.AsyncClient(
                            headers=json.loads(self.row['headers_json']),
                            timeout=httpx2.Timeout(self.row['connect_timeout'], read=self.row['call_timeout']),
                            follow_redirects=False))
                        transport = streamable_http_client(self.row['url'], http_client=http, max_sse_event_size=None)
                    diagnostic.set_phase('mcp_initialize')
                    # Keep the SDK's AnyIO cancel scopes in this owner task.
                    async with asyncio.timeout(self.row['connect_timeout']):
                        client = await stack.enter_async_context(Client(transport, read_timeout_seconds=self.row['call_timeout']))
                        diagnostic.set_phase('tools_discovery')
                        if client.server_capabilities.tools is not None:
                            await self.discover(client)
                    deadline.cancel()
                    try:
                        # No await between catalog publication and readiness publication.
                        self.client = client
                        self.protocol = client.protocol_version
                        self.ready = True
                        diagnostic.previous_tail = ''
                        diagnostic.set_phase('ready')
                        self.status, self.error = ('已连接' if self.catalog else '已连接（无工具）'), ''
                        self.attempted.set()
                        delay = 1
                        if client.server_capabilities.tools and client.server_capabilities.tools.list_changed:
                            watcher = asyncio.create_task(self.watch(client))
                        while self.active:
                            try:
                                await asyncio.wait_for(self.refresh.wait(), self.row['refresh_interval'])
                            except TimeoutError:
                                pass
                            self.refresh.clear()
                            if client.server_capabilities.tools is not None:
                                async with asyncio.timeout(self.row['connect_timeout']):
                                    await self.discover(client)
                                self.status = '已连接' if self.catalog else '已连接（无工具）'
                    finally:
                        self.ready = False
                        self.client = None
                        self.status = '断开中' if self.active else '已停用'
                        with anyio.CancelScope(shield=True):
                            if watcher:
                                watcher.cancel()
                                await asyncio.gather(watcher, return_exceptions=True)
                            pending = list(self.rpc_tasks)
                            for task in pending:
                                task.cancel()
                            await asyncio.gather(*pending, return_exceptions=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if isinstance(exc, TimeoutError):
                    diagnostic.timed_out = True
                diagnostic.failure_phase = diagnostic.failure_phase or diagnostic.phase
                self.error = diagnostic.failure('MCP 连接超时' if diagnostic.timed_out else 'MCP 连接或工具发现失败', exc)
                self.service.runtime.store.log('warning', self.service.id, 'mcp.disconnected',
                    data={'server_id': self.row['id'], 'error': type(exc).__name__, 'phase': diagnostic.failure_phase})
            finally:
                if deadline:
                    deadline.cancel()
                self.ready = False
                self.client = None
                self.status = '未连接' if self.active else '已停用'
                self.catalog = []
                self.sync_tools()
                self.attempted.set()
            if self.active:
                self.next_retry_at = time.time() + delay
                diagnostic.set_phase('retry_wait')
                await asyncio.sleep(delay)
                delay = min(120, delay * 2)
        if self.diagnostics:
            self.diagnostics.set_phase('stopped')

    def call_failure(self, message, error=None):
        state = self.diagnostic_state()
        text = self.diagnostics.failure(message, error) if self.diagnostics else message
        return ToolResultError(text, {'server': self.source.id, 'isError': True, 'error': text,
                                     'stderr_tail': state.get('stderr_tail', ''), 'hint': state.get('hint', ''),
                                     'exit_code': state.get('exit_code'), 'result_unknown': True})

    async def call(self, name, arguments, invocation):
        if not self.allowed(invocation) or not self.selected(name):
            raise ValueError('当前 Agent 无权使用这个 MCP 工具')
        client = self.client
        if not self.ready or client is None or not any(item.name == name for item in self.catalog):
            raise ValueError('MCP 服务器尚未连接，请稍后重新唤醒')
        task = asyncio.create_task(client.call_tool(name, arguments, read_timeout_seconds=self.row['call_timeout']))
        self.rpc_tasks.add(task)
        try:
            result = await asyncio.wait_for(task, self.row['call_timeout'])
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                raise
            raise self.call_failure('MCP 连接已关闭，远端执行结果可能未知；请先检查状态') from None
        except TimeoutError:
            raise self.call_failure('MCP 调用超时，远端执行结果可能未知；不会自动重试') from None
        except Exception as exc:
            raise self.call_failure('MCP 调用失败，远端执行结果可能未知；不会自动重试', exc) from None
        finally:
            self.rpc_tasks.discard(task)
        try:
            output, images = await asyncio.to_thread(convert, self.service, invocation, self.row['id'], result)
        except ToolResultError as exc:
            exc.result.update({key: self.diagnostic_state().get(key) for key in ('stderr_tail', 'hint', 'exit_code')})
            raise
        if images:
            try:
                output['image_preview'] = self.service.preview_images(invocation, images)
            except (OSError, ValueError):
                output['image_preview'] = {'queued': False, 'reason': '图片无法预览，请读取附件'}
        return output

    async def stop(self):
        self.active = False
        self.ready = False
        self.attempted.set()
        self.catalog = []
        self.sync_tools()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
