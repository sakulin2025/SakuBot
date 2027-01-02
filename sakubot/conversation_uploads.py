"""Authenticated workspace uploads, including tus 1.0 creation and resumption."""
import base64
import json
import os
import re
import uuid
from urllib.parse import quote

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.datastructures import UploadFile

TUS = {'Tus-Resumable': '1.0.0'}
VERSIONS = {**TUS, 'Tus-Version': '1.0.0', 'Tus-Extension': 'creation'}


def filename(value):
    if (not value.strip() or value in ('.', '..') or len(value.encode()) > 255
            or re.search(r'[/\\\x00-\x1f\x7f]', value)):
        raise HTTPException(400, '文件名无效', headers=TUS)
    return value


def metadata_name(metadata):
    name = 'file'
    seen = set()
    for item in metadata.split(',') if metadata else []:
        key, _, value = item.strip().partition(' ')
        if not key or key in seen:
            raise HTTPException(400, '上传元数据无效', headers=TUS)
        seen.add(key)
        try:
            decoded = base64.b64decode(value, validate=True)
            if key == 'filename':
                name = decoded.decode()
        except ValueError:
            raise HTTPException(400, '上传元数据无效', headers=TUS)
    return filename(name)


def number(request, key):
    value = request.headers.get(key, '')
    if not re.fullmatch('[0-9]+', value):
        raise HTTPException(400, key + ' 无效', headers=TUS)
    return int(value)


def check_version(request):
    if request.headers.get('tus-resumable') != '1.0.0':
        raise HTTPException(412, '不支持的 tus 版本', headers=VERSIONS)


async def chunks(upload):
    while data := await upload.read(1024 * 1024):
        yield data


def register_uploads(app, runtime, authorize):
    def enabled():
        if not runtime.conversation.endpoint.enabled:
            raise HTTPException(404, '会话端点未启用')

    router = APIRouter(prefix='/api/conversation/uploads',
                       dependencies=[Depends(authorize), Depends(enabled)])
    workspace = runtime.workspace
    root = runtime.config.root / 'conversation_uploads'
    writing = set()

    def status(key):
        if not re.fullmatch('[a-f0-9]{32}', key):
            raise HTTPException(404, '上传不存在', headers=TUS)
        try:
            length, metadata = json.loads((root / key).read_text())
        except FileNotFoundError:
            raise HTTPException(404, '上传不存在', headers=TUS)
        path = f'uploads/{key}/{metadata_name(metadata)}'
        part = root / (key + '.part')
        if part.exists():
            offset = part.stat().st_size
            if offset == length and key not in writing:
                workspace.publish_upload(part, path)
        elif workspace.path(path).is_file():
            offset = length
        else:
            raise HTTPException(410, '文件已移除', headers=TUS)
        headers = {**TUS, 'Upload-Length': str(length), 'Upload-Offset': str(offset),
                   'Cache-Control': 'no-store'}
        if metadata:
            headers['Upload-Metadata'] = metadata
        result = {'size': length, 'offset': offset}
        if not part.exists():
            headers['Upload-Path'] = quote(path)
            result['path'] = path
        return part, headers, result

    @router.options('')
    async def options():
        return Response(status_code=204, headers=VERSIONS)

    @router.post('')
    async def create(request: Request):
        key = uuid.uuid4().hex
        if 'tus-resumable' in request.headers or 'upload-length' in request.headers:
            check_version(request)
            length = number(request, 'Upload-Length')
            metadata = request.headers.get('upload-metadata', '')
            metadata_name(metadata)
            root.mkdir(parents=True, exist_ok=True)
            (root / (key + '.part')).touch(exist_ok=False)
            (root / key).write_text(json.dumps([length, metadata]))
            _, headers, result = status(key)
            headers['Location'] = request.url.path + '/' + key
            return JSONResponse(result, 201, headers)
        if request.headers.get('content-type', '').startswith('multipart/form-data'):
            async with request.form(max_files=1) as form:
                upload = form.get('file')
                if not isinstance(upload, UploadFile):
                    raise HTTPException(400, '需要 file 文件字段')
                path = f'uploads/{key}/{filename(upload.filename or "file")}'
                entry = await workspace.write_stream(path, chunks(upload))
        else:
            path = f'uploads/{key}/{filename(request.query_params.get("filename", "file"))}'
            entry = await workspace.write_stream(path, request.stream())
        return JSONResponse({'path': path, 'size': entry['size']}, 201)

    @router.get('/{key}')
    async def progress(key: str):
        _, headers, result = status(key)
        return JSONResponse(result, headers=headers)

    @router.head('/{key}')
    async def head(key: str, request: Request):
        check_version(request)
        return Response(headers=status(key)[1])

    @router.patch('/{key}')
    async def append(key: str, request: Request):
        check_version(request)
        if request.headers.get('content-type') != 'application/offset+octet-stream':
            raise HTTPException(415, headers=TUS)
        offset = number(request, 'Upload-Offset')
        part, headers, result = status(key)
        if key in writing or offset != result['offset'] or 'path' in result:
            raise HTTPException(409, '请重新查询上传进度', headers=headers)
        writing.add(key)
        try:
            with part.open('ab', buffering=0) as stream:
                async for data in request.stream():
                    if offset + len(data) > result['size']:
                        raise HTTPException(413, '超出声明的文件长度', headers=TUS)
                    if data:
                        written = await to_thread.run_sync(stream.write, data)
                        if written != len(data):
                            raise HTTPException(507, '文件写入不完整', headers=TUS)
                        offset += written
                await to_thread.run_sync(os.fsync, stream.fileno())
        finally:
            writing.discard(key)
        return Response(status_code=204, headers=status(key)[1])

    app.include_router(router)
    return router
