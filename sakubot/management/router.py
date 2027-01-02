"""Publish the management contract without duplicating handlers or runtime state."""
import re
import uuid
from functools import lru_cache

from fastapi import APIRouter, Depends
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute, APIWebSocketRoute
from starlette.exceptions import HTTPException

from .. import __version__
from ..components import required
from .body import body_check
from .inputs import BODIES
from .outputs import Error, RESPONSES, RouteCatalog, Version

PREFIX = '/api/v1'
STREAMS = {
    'GET personas/{identifier}/avatar/{version}': ['image/png', 'image/jpeg', 'image/webp'],
    'GET plugins/{identifier}/icon/{version}': ['image/*'],
    'GET plugins/{identifier}/export': ['application/zip'],
    'GET artifacts/{token}': ['*/*'],
    'GET conversation/files/{key}': ['*/*'],
    'POST conversation/ask': ['text/event-stream'],
}
ERRORS = {400: 'INVALID_REQUEST', 401: 'UNAUTHORIZED', 403: 'FORBIDDEN', 404: 'NOT_FOUND',
          405: 'METHOD_NOT_ALLOWED', 409: 'CONFLICT', 410: 'GONE', 412: 'PRECONDITION_FAILED',
          413: 'PAYLOAD_TOO_LARGE', 415: 'UNSUPPORTED_MEDIA_TYPE', 422: 'VALIDATION_ERROR',
          429: 'RATE_LIMITED', 500: 'INTERNAL_ERROR', 503: 'UNAVAILABLE'}


def version():
    return Version(version=__version__, api_version=1, supported_api_versions=[1],
                   plugin_ui_version=1, capabilities=['chat', 'plugins', 'system_operations'])


def is_v1(request):
    return request.url.path.startswith(PREFIX + '/')


def failure(request, status, detail, *, fields=None, headers=None):
    request_id = getattr(request.state, 'request_id', None) or uuid.uuid4().hex
    error = Error(code=ERRORS.get(status, f'HTTP_{status}'), detail=detail, request_id=request_id, fields=fields)
    return JSONResponse(error.model_dump(exclude_none=True), status,
                        {**(headers or {}), 'X-Request-ID': request_id})


def errors(app):
    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        if not is_v1(request):
            return await http_exception_handler(request, exc)
        return failure(request, exc.status_code, str(exc.detail), headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        if not is_v1(request):
            return await request_validation_exception_handler(request, exc)
        # Do not echo input values (credentials, message text, file contents).
        fields = ['.'.join(map(str, item['loc'])) for item in exc.errors()]
        return failure(request, 422, '请求参数无效', fields=fields)

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        if not is_v1(request):
            raise exc
        return failure(request, 500, '服务器内部错误')


def add_http(router, route, path, method):
    key = method + ' ' + path
    dependencies = list(route.dependencies)
    if key in BODIES:
        dependencies.append(body_check(BODIES[key], key == 'POST plugin-marketplace/refresh'))
    dynamic = path.startswith(('extensions/', 'system/'))
    extra = {}
    responses = {code: {'model': Error} for code in (400, 401, 403, 404, 409, 422, 500, 503)}
    status = 200
    response_class = JSONResponse
    if dynamic:
        model = None
        responses[200] = {'description': 'Response defined by the registered capability',
                          'content': {'application/json': {'schema': {}}, '*/*': {}}}
    elif key in STREAMS:
        model = None
        response_class = Response
        types = STREAMS[key]
        responses[200] = {'content': {mime: {'schema': {'type': 'string', 'format': 'binary'}}
                                      for mime in types}}
    elif path.startswith('conversation/uploads') and method in ('OPTIONS', 'PATCH', 'HEAD'):
        model = None
        response_class = Response
        status = 200 if method == 'HEAD' else 204
    else:
        model = RESPONSES[key]
    if key == 'POST conversation/uploads':
        status = 201
    if key in ('POST conversation/uploads', 'PATCH conversation/uploads/{key}', 'POST plugin-packages/import') or (
            dynamic and method in ('POST', 'PUT', 'PATCH')):
        content = {'application/octet-stream': {'schema': {'type': 'string', 'format': 'binary'}}}
        if key == 'POST plugin-packages/import':
            content['application/zip'] = content['application/octet-stream']
        if dynamic:
            content['application/json'] = {'schema': {}}
        if key == 'POST conversation/uploads':
            content['multipart/form-data'] = {'schema': {'type': 'object', 'required': ['file'],
                'properties': {'file': {'type': 'string', 'format': 'binary'}}}}
        if method == 'PATCH' and not dynamic:
            content = {'application/offset+octet-stream': content['application/octet-stream']}
        extra['requestBody'] = {'content': content}
    if path.startswith('conversation/uploads'):
        headers = {'Tus-Resumable': 'string'}
        if method == 'POST':
            headers.update({'Upload-Length': 'integer', 'Upload-Metadata': 'string'})
        if method == 'PATCH':
            headers['Upload-Offset'] = 'integer'
        if method in ('POST', 'PATCH', 'HEAD'):
            extra['parameters'] = [
                {'in': 'header', 'name': name, 'required': method != 'POST', 'schema': {'type': kind}}
                for name, kind in headers.items()]
        responses.update({code: {'model': Error} for code in (410, 412, 413, 415)})
    operation_id = method.lower() + '_' + re.sub('[^a-zA-Z0-9]+', '_', path).strip('_')
    router.add_api_route('/' + path, route.endpoint, methods=[method], tags=[path.split('/')[0]],
                         name='v1_' + route.name, operation_id=operation_id, dependencies=dependencies,
                         response_model=model, response_model_exclude_unset=True, status_code=status,
                         response_class=response_class, responses=responses, openapi_extra=extra)


def install(app, uploads, runtime, authorize):
    errors(app)
    router = APIRouter(prefix=PREFIX)
    sockets = []
    # FastAPI may keep include_router lazy or flatten it. Use the original upload
    # router so both versions share its in-flight writer lock on every release.
    for route in [*app.routes, *uploads.routes]:
        if not isinstance(route, (APIRoute, APIWebSocketRoute)) or not route.path.startswith('/api/'):
            continue
        if route.path.startswith('/api/conversation/uploads') and route not in uploads.routes:
            continue
        path = route.path[5:]
        if path == 'update-health':
            continue  # private supervisor probe, never a management endpoint
        if isinstance(route, APIWebSocketRoute):
            router.add_api_websocket_route('/' + path, route.endpoint, dependencies=route.dependencies,
                                           name='v1_' + route.name)
            sockets.append(PREFIX + '/' + path)
        else:
            for method in sorted(route.methods):
                add_http(router, route, path, method)

    @router.get('/capabilities/routes', dependencies=[Depends(authorize)], response_model=RouteCatalog,
                operation_id='get_capability_routes')
    async def capability_routes():
        registry = runtime.registry
        items = []
        for entry in registry.apis:
            owner = entry['plugin_id']
            if entry.get('webhook') or not registry.loaded(owner):
                continue
            group = 'system' if required(owner) else 'extensions'
            items.append({'owner': owner, 'methods': sorted(entry['methods']),
                          'path': f"{PREFIX}/{group}/{owner}{entry['path']}"})
        return {'revision': registry.revision, 'items': items}

    router.add_api_route('/version', version, response_model=Version, operation_id='get_version')
    app.add_api_route('/api/version', version, include_in_schema=False)
    app.include_router(router)

    @lru_cache(maxsize=1)
    def schema():
        result = get_openapi(title='SakuBot Management API', version='1.0.0', routes=router.routes)
        result['components']['securitySchemes'] = {'AdminToken': {'type': 'http', 'scheme': 'bearer'}}
        result['security'] = [{'AdminToken': []}]
        for path, operations in result['paths'].items():
            if path in (PREFIX + '/version', PREFIX + '/artifacts/{token}'):
                operations['get']['security'] = []
        result['x-websockets'] = {path: {'authentication': 'bearer' if path.endswith('/ws') else 'first-frame-token',
                                         'protocol_version': 1} for path in sockets}
        return result

    app.state.management_schema = schema
    app.add_api_route(PREFIX + '/openapi.json', schema, include_in_schema=False)
