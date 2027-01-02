"""Authenticated transports for the main conversation endpoint."""
import asyncio
import json
import time
import uuid

from anyio import CancelScope
from fastapi import Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .auth import require_admin
from .conversation_endpoint import Channel
from .conversation_uploads import register_uploads


class Question(BaseModel):
    model_config = ConfigDict(extra='forbid')
    username: str | None = None
    source: str | None = None
    source_fields: dict[str, str | None] = Field(default_factory=dict)
    text: str = Field(min_length=1, max_length=200000)
    request_id: str = Field(default_factory=lambda: uuid.uuid4().hex, min_length=1, max_length=128)

    @field_validator('username', 'source')
    @classmethod
    def single_line(cls, value):
        value = (value or '').strip()
        if len(value.splitlines()) > 1:
            raise ValueError('来源字段须为单行文本')
        return value or None

    @field_validator('source_fields')
    @classmethod
    def custom_fields(cls, fields):
        result = {}
        for label, value in fields.items():
            label = cls.single_line(label)
            if not label or label in ('用户名', '来源', 'username', 'source') or label in result:
                raise ValueError('自定义来源字段名称为空、重复或与内置字段冲突')
            result[label] = cls.single_line(value)
        return result


def acknowledge(receipt, success):
    if receipt and not receipt.done():
        receipt.set_result(success)


async def events(endpoint, channel):
    try:
        while True:
            try:
                event, receipt = await asyncio.wait_for(channel.out.get(), 10)
            except asyncio.TimeoutError:
                endpoint.reap(channel)
                yield ': keepalive\n\n'
                continue
            if receipt and receipt.cancelled():
                continue
            try:
                yield 'event: ' + event['type'] + '\ndata: ' + json.dumps(event, ensure_ascii=False) + '\n\n'
            except BaseException:
                acknowledge(receipt, False)
                raise
            else:
                acknowledge(receipt, True)
            if event['type'] in ('run.finished', 'disconnected'):
                return
    finally:
        endpoint.leave(channel)


async def writer(ws, endpoint, channel):
    while True:
        try:
            event, receipt = await asyncio.wait_for(channel.out.get(), 5)
        except asyncio.TimeoutError:
            endpoint.reap(channel)
            continue
        if receipt and receipt.cancelled():
            continue
        try:
            await asyncio.wait_for(ws.send_json(event), 15)
        except BaseException:
            acknowledge(receipt, False)
            raise
        acknowledge(receipt, True)
        if event['type'] == 'disconnected':
            code = {'replaced': 4001, 'busy': 4002, 'disabled': 4003}.get(event['reason'], 4000)
            await ws.close(code=code, reason=event['reason'])
            return


async def reader(ws, endpoint, channel):
    while True:
        frame = await ws.receive()
        if frame['type'] == 'websocket.disconnect':
            return
        if channel.closed:
            continue
        try:
            data = json.loads(frame.get('text') or '')
            if data == {'type': 'cancel_wait'} and channel is endpoint.waiting:
                endpoint.waiting = None
                endpoint.active.emit('resumed')
                channel.close('cancelled')
                continue
            if not isinstance(data, dict) or data.pop('type', 'ask') != 'ask':
                raise ValueError('invalid_request')
            question = Question.model_validate(data)
            await endpoint.submit(channel, **question.model_dump())
        except (ValidationError, json.JSONDecodeError):
            channel.emit('error', code='invalid_request')
        except ValueError as exc:
            channel.emit('error', code=str(exc) if str(exc) in ('busy', 'duplicate_request') else 'invalid_request')


def register_endpoint(app, runtime, authorize):
    endpoint = runtime.conversation.endpoint
    uploads = register_uploads(app, runtime, authorize)

    @app.websocket('/api/conversation/ws')
    async def socket(ws: WebSocket):
        try:
            require_admin(ws.headers.get('authorization', ''), runtime.config.token)
        except HTTPException:
            await ws.close(code=1008)
            return
        if not endpoint.enabled:
            await ws.close(code=1008)
            return
        await ws.accept()
        channel = Channel()
        endpoint.connect(channel)
        tasks = [asyncio.create_task(writer(ws, endpoint, channel))]
        if not channel.closed:
            tasks.append(asyncio.create_task(reader(ws, endpoint, channel)))
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (WebSocketDisconnect, OSError, asyncio.TimeoutError):
            pass
        finally:
            endpoint.leave(channel)
            for task in tasks:
                task.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(*tasks, return_exceptions=True)

    @app.post('/api/conversation/ask', dependencies=[Depends(authorize)])
    async def ask(question: Question):
        if not endpoint.enabled:
            raise HTTPException(404, '会话端点未启用')
        channel = Channel(temporary=True)
        try:
            await endpoint.submit(channel, **question.model_dump())
        except BaseException:
            endpoint.leave(channel)
            raise
        return StreamingResponse(events(endpoint, channel), media_type='text/event-stream',
                                 headers={'X-Accel-Buffering': 'no', 'Cache-Control': 'no-store'})

    @app.get('/api/conversation/files/{key}', dependencies=[Depends(authorize)])
    async def download(key: str):
        from .artifacts import artifact_response
        entry = endpoint.files.get(key)
        if not entry or entry[1] <= time.time():
            endpoint.files.pop(key, None)
            raise HTTPException(404, '附件不存在或已过期')
        return artifact_response(runtime, entry[0])

    return uploads
