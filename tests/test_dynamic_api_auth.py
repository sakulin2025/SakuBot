import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from fastapi import FastAPI, Header, HTTPException
from starlette.requests import Request

from sakubot.apis import APIService
from sakubot.apis.api import register as register_service_api
from sakubot.apis.documentation import openapi
from sakubot.auth import require_admin
from sakubot.store import Store


class Sources:
    async def emit(self, *args, **kwargs):
        return []


class DynamicAPIAuthTests(unittest.IsolatedAsyncioTestCase):
    def make_runtime(self, root):
        return NS(
            store=Store(root),
            config=NS(token='secret-token'),
            registry=NS(loaded=lambda name: True, revision=''),
            live=NS(publish=lambda *args, **kwargs: None),
            states=NS(list=lambda: [], read=lambda key: None),
            scripts=NS(stopping=False, sources=Sources()),
        )

    def make_request(self, path='/endpoints/manual/echo', method='POST', authorization=None,
                     extra_headers=(), body=b'{}'):
        headers = [(b'content-type', b'application/json')]
        if authorization is not None:
            headers.append((b'authorization', authorization.encode()))
        headers.extend((key.encode(), value.encode()) for key, value in extra_headers)

        async def receive():
            return {'type': 'http.request', 'body': body, 'more_body': False}

        scope = {
            'type': 'http',
            'asgi': {'version': '3.0'},
            'http_version': '1.1',
            'method': method,
            'scheme': 'http',
            'path': path,
            'raw_path': path.encode(),
            'query_string': b'',
            'root_path': '',
            'headers': headers,
            'server': ('testserver', 80),
            'client': ('testclient', 1),
        }
        return Request(scope, receive)

    def make_service(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        runtime = self.make_runtime(Path(folder.name))
        self.addCleanup(runtime.store.db.close)
        return APIService(runtime)

    async def test_manual_endpoint_defaults_to_management_token(self):
        service = self.make_service()
        endpoint = service.action({'action': 'create', 'values': {
            'name': 'Echo', 'path': 'echo', 'mode': 'event',
        }})
        self.assertTrue(endpoint['require_auth'])
        self.assertNotIn('require_api_key', endpoint)

        for request in (
            self.make_request(),
            self.make_request(authorization='Bearer wrong-token'),
            self.make_request(extra_headers=(('X-API-Key', 'saku_old-key'),)),
        ):
            with self.assertRaises(HTTPException) as error:
                await service.dispatch('manual/echo', request)
            self.assertEqual(error.exception.status_code, 401)
            self.assertEqual(error.exception.detail, '管理令牌不正确')

        response = await service.dispatch(
            'manual/echo', self.make_request(authorization='Bearer secret-token'))
        self.assertEqual(response.status_code, 202)
        self.assertEqual(json.loads(response.body)['status'], 'accepted')

    async def test_public_endpoint_stays_available_without_credentials(self):
        service = self.make_service()
        endpoint = service.action({'action': 'create', 'values': {
            'name': 'Public', 'path': 'public', 'mode': 'event', 'require_auth': False,
        }})
        self.assertFalse(endpoint['require_auth'])
        response = await service.dispatch(
            'manual/public', self.make_request(path='/endpoints/manual/public'))
        self.assertEqual(response.status_code, 202)

    async def test_legacy_database_rows_migrate_and_service_keys_are_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            store = Store(root)
            store.db.execute(
                'CREATE TABLE api_keys(id TEXT PRIMARY KEY,name TEXT NOT NULL,'
                'digest TEXT NOT NULL,prefix TEXT NOT NULL,created REAL NOT NULL)')
            store.db.execute(
                "INSERT INTO api_keys VALUES ('old','Old','digest','saku_old',1)")
            store.db.execute(
                'CREATE TABLE api_endpoints(id TEXT PRIMARY KEY,data TEXT NOT NULL)')
            legacy = {
                'id': 'legacy', 'name': 'Legacy', 'description': '', 'path': 'legacy',
                'mode': 'event', 'methods': ['POST'], 'enabled': True,
                'require_api_key': True, 'response_mode': 'immediate',
                'response': {'status': 'accepted'}, 'response_status': 202, 'timeout': 10,
                'state_id': '', 'state_ids': [], 'managed_by': '',
                'route': '/endpoints/manual/legacy', 'source': 'apis.request.legacy',
            }
            store.execute('INSERT INTO api_endpoints VALUES (?,?)',
                          ('legacy', json.dumps(legacy)))
            runtime = NS(
                store=store,
                config=NS(token='secret-token'),
                registry=NS(loaded=lambda name: True, revision=''),
                live=NS(publish=lambda *args, **kwargs: None),
                states=NS(list=lambda: [], read=lambda key: None),
                scripts=NS(stopping=False, sources=Sources()),
            )
            self.addCleanup(store.db.close)
            service = APIService(runtime)
            self.assertIsNone(store.one(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='api_keys'"))
            migrated = service.catalog.get('legacy')
            self.assertTrue(migrated['require_auth'])
            self.assertNotIn('require_api_key', migrated)

            with self.assertRaises(HTTPException) as error:
                await service.dispatch(
                    'manual/legacy',
                    self.make_request(path='/endpoints/manual/legacy',
                                      extra_headers=(('X-API-Key', 'saku_old'),)),
                )
            self.assertEqual(error.exception.status_code, 401)
            response = await service.dispatch(
                'manual/legacy',
                self.make_request(path='/endpoints/manual/legacy',
                                  authorization='Bearer secret-token'),
            )
            self.assertEqual(response.status_code, 202)

    async def test_openapi_and_service_routes_use_only_management_token(self):
        service = self.make_service()
        service.action({'action': 'create', 'values': {
            'name': 'Echo', 'path': 'echo', 'mode': 'event',
        }})
        schema = openapi(service)
        self.assertEqual(schema['components']['securitySchemes'], {
            'BearerAuth': {'type': 'http', 'scheme': 'bearer'},
        })
        operation = schema['paths']['/endpoints/manual/echo']['post']
        self.assertEqual(operation['security'], [{'BearerAuth': []}])
        self.assertNotIn('X-API-Key', json.dumps(schema))

        app = FastAPI()

        async def authorize(authorization: str = Header(default='')):
            require_admin(authorization, 'secret-token')

        runtime = NS(
            apis=service,
            states=NS(list=lambda: []),
        )
        register_service_api(app, authorize, runtime)
        paths = {getattr(route, 'path', '') for route in app.routes}
        self.assertIn('/endpoints/{path:path}', paths)
        self.assertIn('/api/service-endpoints', paths)
        self.assertFalse(any(path.startswith('/api/service-endpoints/keys') for path in paths))
        catalog_route = next(
            route for route in app.routes if getattr(route, 'path', '') == '/api/service-endpoints')
        catalog = await catalog_route.endpoint()
        self.assertNotIn('keys', catalog)


if __name__ == '__main__':
    unittest.main()
