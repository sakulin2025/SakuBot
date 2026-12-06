"""Streamable HTTP over SSH, without invoking a remote shell."""
import contextlib
import json
import ssl

import anyio
import asyncssh
import httpx2
from mcp.client.streamable_http import streamable_http_client

from .client import PluginError


def network_hint(error):
    cause = error
    seen = set()
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        if isinstance(cause, ssl.SSLCertVerificationError) or 'CERTIFICATE_VERIFY_FAILED' in str(cause):
            return '远端 HTTPS 证书校验失败；请核对 URL 主机名、证书有效期和受信任 CA，SSH 隧道不会关闭 TLS 校验。'
        cause = cause.__cause__ or cause.__context__
    if isinstance(error, httpx2.TimeoutException):
        return '远端 HTTP 连接或响应超时；请核对服务状态及超时设置。工具执行结果可能未知，不会自动重放调用。'
    return ('SSH 隧道中的 HTTP 连接失败；请核对远端服务监听地址、端口和 SSH 转发权限。'
            'localhost 由远端解析，IPv4 与 IPv6 必须匹配服务实际监听地址。')


def status_hint(status):
    if status == 401:
        return 'HTTP 401：请在 headers_json 配置 MCP 服务要求的认证信息；SSH 登录不替代 HTTP 认证。'
    if status == 403:
        return 'HTTP 403：请核对 HTTP 认证权限及服务的 Host/Origin 允许范围；隧道保留原始 URL 与 Host。'
    if status == 404:
        return 'HTTP 404：请核对完整 MCP 端点路径；已有 HTTP 会话失效时可重新连接。'
    if status == 405:
        return 'HTTP 405：目标地址不接受 MCP POST，请使用 Streamable HTTP 端点，包含其完整路径。'
    if status in (406, 415):
        return f'HTTP {status}：目标服务未接受 MCP 内容类型，请核对 Streamable HTTP 协议及端点。'
    if status >= 400:
        return f'HTTP {status}：远端 MCP 服务返回错误，请检查服务状态与访问策略。'
    if 300 <= status < 400:
        return f'HTTP {status}：端点发生重定向；连接失败时请填写最终 MCP 端点 URL。'
    return ''


class ResponseStream(httpx2.AsyncByteStream):
    def __init__(self, stream, diagnostics):
        self.stream, self.diagnostics = stream, diagnostics

    async def __aiter__(self):
        try:
            async for chunk in self.stream:
                yield chunk
        except httpx2.TransportError as exc:
            self.diagnostics.set_hint(network_hint(exc))
            raise

    async def aclose(self):
        await self.stream.aclose()


class HTTPTransport(httpx2.AsyncHTTPTransport):
    def __init__(self, proxy, diagnostics):
        super().__init__(proxy=proxy, trust_env=False, retries=0)
        self.diagnostics = diagnostics

    async def handle_async_request(self, request):
        timeouts = dict(request.extensions.get('timeout', {}))
        if request.method == 'GET':
            # An idle server-notification stream is not a timed-out tool call.
            timeouts['read'] = None
        elif request.method == 'DELETE':
            # Session teardown must not hold the SSH lease for a call timeout.
            timeouts = {key: min(timeouts[key], 5) if timeouts.get(key) is not None else 5
                        for key in ('connect', 'read', 'write', 'pool')}
        request.extensions['timeout'] = timeouts
        try:
            response = await super().handle_async_request(request)
        except httpx2.TransportError as exc:
            if self.diagnostics and request.method != 'DELETE':
                self.diagnostics.set_hint(network_hint(exc))
            raise
        if self.diagnostics:
            # GET 405 is allowed for servers without a notification stream.
            # Keep SDK negotiation/fallback intact; never turn status codes into retries.
            if request.method == 'POST':
                self.diagnostics.set_hint(status_hint(response.status_code))
            if request.method != 'DELETE':
                response.stream = ResponseStream(response.stream, self.diagnostics)
        return response


async def check_destination(ssh, url, diagnostics):
    """Open one TCP channel so SOCKS cannot hide the server's rejection reason."""
    try:
        _, writer = await ssh.open_connection(url.raw_host.decode('ascii'),
            url.port or (443 if url.scheme == 'https' else 80), encoding=None)
    except asyncssh.ChannelOpenError as exc:
        if exc.code == asyncssh.OPEN_ADMINISTRATIVELY_PROHIBITED:
            hint = ('SSH 服务拒绝 TCP 转发；请核对 AllowTcpForwarding、DisableForwarding、PermitOpen 及公钥转发限制。'
                    r'Windows OpenSSH 配置通常位于 %ProgramData%\ssh\sshd_config；插件不会自动修改配置。')
        else:
            hint = ('SSH 服务无法连接目标 HTTP 地址；请核对远端服务是否启动及监听的 IPv4/IPv6 地址和端口。'
                    'URL 中的回环地址属于 SSH 服务端，WSL、容器和虚拟机的回环地址须分别处理。')
        if diagnostics:
            diagnostics.set_hint(hint)
        raise PluginError('SSH HTTP 目标连接失败：' + exc.reason + '。' + hint) from None
    try:
        writer.close()
    finally:
        with anyio.move_on_after(2, shield=True):
            with contextlib.suppress(asyncssh.Error, OSError):
                await writer.wait_closed()


@contextlib.asynccontextmanager
async def http_transport(ssh, record, diagnostics=None):
    if diagnostics:
        diagnostics.set_phase('http_tunnel')
    url = httpx2.URL(record['url'])
    await check_destination(ssh, url, diagnostics)
    listener = await ssh.forward_socks('127.0.0.1', 0)

    async def watch_ssh():
        with contextlib.suppress(asyncssh.Error, OSError):
            await ssh.wait_closed()
        if diagnostics:
            diagnostics.failure_phase = 'http_tunnel'
            diagnostics.set_hint('SSH 连接已断开，HTTP 隧道已失效；重连只恢复连接，不会重放工具调用。')
        raise PluginError('SSH HTTP 隧道已断开')

    try:
        proxy = 'socks5://127.0.0.1:' + str(listener.get_port())
        async with anyio.create_task_group() as jobs:
            jobs.start_soon(watch_ssh)
            try:
                async with httpx2.AsyncClient(transport=HTTPTransport(proxy, diagnostics), trust_env=False,
                        headers=json.loads(record['headers_json']), follow_redirects=False,
                        timeout=httpx2.Timeout(record['connect_timeout'], read=record['call_timeout'])) as http:
                    async with streamable_http_client(record['url'], http_client=http, max_sse_event_size=None) as streams:
                        if diagnostics:
                            diagnostics.set_phase('mcp_initialize')
                        yield streams
            finally:
                jobs.cancel_scope.cancel()
    finally:
        if diagnostics and not diagnostics.failure_phase:
            diagnostics.failure_phase = diagnostics.phase
        listener.close()
        with anyio.move_on_after(5, shield=True):
            with contextlib.suppress(asyncssh.Error, OSError):
                await listener.wait_closed()
