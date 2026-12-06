"""MCP stdio framing for plugin-owned asynchronous byte channels."""
import codecs
from contextlib import asynccontextmanager

import anyio
from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter


@asynccontextmanager
async def stdio_transport(read, write):
    """read() -> bytes (b'' is EOF); write(bytes) -> awaitable. Caller owns I/O."""
    inbound_send, inbound = anyio.create_memory_object_stream(0)
    outbound, outbound_read = anyio.create_memory_object_stream(0)

    async def receive():
        decoder = codecs.getincrementaldecoder('utf-8')()
        pending = ''
        async with inbound_send:
            try:
                while True:
                    chunk = await read()
                    pending += decoder.decode(chunk, final=not chunk)
                    while '\n' in pending:
                        line, pending = pending.split('\n', 1)
                        if line.strip():
                            await inbound_send.send(SessionMessage(jsonrpc_message_adapter.validate_json(line, by_name=False)))
                    if not chunk:
                        if pending.strip():
                            await inbound_send.send(SessionMessage(jsonrpc_message_adapter.validate_json(pending, by_name=False)))
                        return
            except (ValueError, OSError, EOFError) as exc:
                await inbound_send.send(RuntimeError('MCP 标准流读取失败（' + type(exc).__name__ + '）'))

    async def send():
        async with outbound_read:
            try:
                async for message in outbound_read:
                    payload = message.message.model_dump_json(by_alias=True, exclude_unset=True)
                    await write((payload + '\n').encode('utf-8'))
            except (OSError, EOFError):
                await inbound_send.aclose()

    async with anyio.create_task_group() as jobs:
        jobs.start_soon(receive)
        jobs.start_soon(send)
        try:
            yield inbound, outbound
        finally:
            jobs.cancel_scope.cancel()
            with anyio.CancelScope(shield=True):
                await inbound.aclose()
                await outbound.aclose()
