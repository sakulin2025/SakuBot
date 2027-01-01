import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi import FastAPI, Header

from sakubot.auth import require_admin
from sakubot.config import Config
from sakubot.console_api import register_console_api
from sakubot.plugin import Registry
from sakubot.plugin_build import validate_package
from sakubot.plugin_icons import (
    MAX_ICON_BYTES,
    SVG_SANDBOX_CSP,
    encode_icon_data_url,
    icon_version,
    resolve_icon_file,
    validate_icon_bytes,
    validate_icon_data_url,
)
from sakubot.store import Store

PNG_BYTES = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='
)
JPEG_BYTES = b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9'
WEBP_BYTES = b'RIFF\x14\x00\x00\x00WEBPVP8 \x08\x00\x00\x00\x00\x00\x00\x00'
VALID_SVG = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<!-- clean icon -->\n'
    b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 24 24">'
    b'<defs>'
    b'<linearGradient id="g1"><stop offset="0%" stop-color="#38bdf8"/><stop offset="100%" stop-color="#2563eb"/></linearGradient>'
    b'<path id="p1" d="M4 12h16"/>'
    b'</defs>'
    b'<style>.ring { fill: url(#g1); stroke: #1d4ed8; }</style>'
    b'<circle class="ring" cx="12" cy="12" r="10"/>'
    b'<use href="#p1"/>'
    b'<use xlink:href="#p1"/>'
    b'</svg>'
)


def _write_package(directory: Path, name: str = 'demo', manifest: dict | None = None):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / '__init__.py').write_text(
        f'from sakubot.plugin import Plugin\nclass Extension(Plugin):\n    name = {name!r}\n',
        encoding='utf-8',
    )
    data = {'name': name, 'label': 'Demo', 'version': '1.0.0', 'icon': 'chat'}
    if manifest:
        data.update(manifest)
    (directory / 'plugin.json').write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


class PluginIconValidationTests(unittest.TestCase):
    def test_icon_style_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'demo'
            (pkg / 'assets').mkdir(parents=True)
            (pkg / 'icon.png').write_bytes(PNG_BYTES)
            (pkg / 'assets/logo.svg').write_bytes(VALID_SVG)
            for style in ({'icon_background': '#abc'}, {'icon_background': '#FF9900'},
                          {'icon_file': 'assets/logo.svg', 'icon_monochrome': True}):
                _write_package(pkg, manifest=style)
                validate_package(pkg)
            for style in ({'icon_background': 'url(bad)'}, {'icon_background': '#12'},
                          {'icon_monochrome': True}, {'icon_monochrome': 'false'},
                          {'icon_file': 'assets/logo.svg', 'icon_background': '#fff', 'icon_monochrome': True}):
                _write_package(pkg, manifest=style)
                with self.assertRaisesRegex(ValueError, 'icon_'):
                    validate_package(pkg)

    def test_raster_and_svg_validation(self):
        self.assertEqual(validate_icon_bytes(PNG_BYTES, 'image/png'), PNG_BYTES)
        self.assertEqual(validate_icon_bytes(JPEG_BYTES, 'image/jpeg'), JPEG_BYTES)
        self.assertEqual(validate_icon_bytes(WEBP_BYTES, 'image/webp'), WEBP_BYTES)
        self.assertEqual(validate_icon_bytes(VALID_SVG, 'image/svg+xml'), VALID_SVG)
        self.assertEqual(validate_icon_bytes(b'\xef\xbb\xbf' + VALID_SVG, 'image/svg+xml'), b'\xef\xbb\xbf' + VALID_SVG)

        with self.assertRaises(ValueError):
            validate_icon_bytes(b'not-a-png', 'image/png')
        with self.assertRaises(ValueError):
            validate_icon_bytes(b'not-a-jpeg', 'image/jpeg')
        with self.assertRaises(ValueError):
            validate_icon_bytes(b'RIFF\x00\x00\x00\x00WAVE', 'image/webp')
        with self.assertRaises(ValueError):
            validate_icon_bytes(PNG_BYTES + b'\x00' * (MAX_ICON_BYTES + 1), 'image/png')
        with self.assertRaises(ValueError):
            validate_icon_bytes(b'', 'image/png')

    def test_svg_static_security_rejects_malicious_payloads(self):
        bad_svgs = [
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle r="5"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect onclick="alert(1)" width="10" height="10"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><foreignObject><div xmlns="http://www.w3.org/1999/xhtml">hi</div></foreignObject></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.test/x.png"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><a href="javascript:alert(1)"><rect width="10" height="10"/></a></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><animate attributeName="x" from="0" to="1"/></svg>',
            b'<!DOCTYPE svg [<!ENTITY lol "lol">]><svg xmlns="http://www.w3.org/2000/svg"><text>&lol;</text></svg>',
            b'<?xml-stylesheet type="text/css" href="https://evil.test/a.css"?><svg xmlns="http://www.w3.org/2000/svg"/>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><![CDATA[bad]]></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><use href="https://evil.test/s.svg#id"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><use href="javascript:alert(1)"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><style>@import url(https://evil.test/a.css);</style></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><style>.a{fill:url(https://evil.test/x.svg#a)}</style></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><style>.a{fill:\\75rl(#a)}</style></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect style="background:url(data:image/png;base64,AA==)"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><rect fill="java&#x09;script:alert(1)"/></svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0"/>\x00</svg>',
            b'<html xmlns="http://www.w3.org/1999/xhtml"><body/></html>',
            b'<svg xmlns="http://www.w3.org/2000/svg">' + b'<g>' * 40 + b'</g>' * 40 + b'</svg>',
            b'<svg xmlns="http://www.w3.org/2000/svg">' + b' ' * (MAX_ICON_BYTES + 10) + b'</svg>',
        ]
        for payload in bad_svgs:
            with self.subTest(payload=payload[:80]):
                with self.assertRaises(ValueError):
                    validate_icon_bytes(payload, 'image/svg+xml')

    def test_data_url_round_trip_and_sanitization(self):
        png_url = encode_icon_data_url('image/png', PNG_BYTES)
        svg_url = encode_icon_data_url('image/svg+xml', VALID_SVG)
        self.assertEqual(validate_icon_data_url(png_url), png_url)
        self.assertEqual(validate_icon_data_url(svg_url), svg_url)

        bad_svg_url = 'data:image/svg+xml;base64,' + base64.b64encode(
            b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        ).decode()
        self.assertEqual(validate_icon_data_url(bad_svg_url), '')
        self.assertEqual(validate_icon_data_url('data:image/png;base64,aGVsbG8='), '')
        self.assertEqual(validate_icon_data_url('https://example.com/icon.png'), '')
        self.assertEqual(validate_icon_data_url('data:image/gif;base64,R0lGODlh'), '')

    def test_discovery_priority_explicit_icon_file_and_git_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            pkg = Path(tmp) / 'demo'
            _write_package(pkg)
            self.assertIsNone(resolve_icon_file(pkg, {}, strict=True))

            # Auto-discovery prefers icon.svg over icon.png
            (pkg / 'icon.png').write_bytes(PNG_BYTES)
            self.assertEqual(resolve_icon_file(pkg, {}, strict=True), ('image/png', PNG_BYTES))
            (pkg / 'icon.svg').write_bytes(VALID_SVG)
            self.assertEqual(resolve_icon_file(pkg, {}, strict=True), ('image/svg+xml', VALID_SVG))

            # Explicit icon_file overrides auto-discovery; "" disables it
            (pkg / 'assets').mkdir()
            (pkg / 'assets' / 'custom.webp').write_bytes(WEBP_BYTES)
            self.assertEqual(
                resolve_icon_file(pkg, {'icon_file': 'assets/custom.webp'}, strict=True),
                ('image/webp', WEBP_BYTES),
            )
            self.assertIsNone(resolve_icon_file(pkg, {'icon_file': ''}, strict=True))

            # Path safety & strict validation via plugin_build.validate_package
            for bad_path in ('web/icon.png', '../escape.png', '/abs.png', 'a\\b.png', 'assets/missing.png', 'icon.gif'):
                _write_package(pkg, manifest={'icon_file': bad_path})
                with self.assertRaises(ValueError):
                    validate_package(pkg)
                self.assertIsNone(resolve_icon_file(pkg, {'icon_file': bad_path}, strict=False))

            # Malicious SVG fails strict validate_package but degrades safely in strict=False
            _write_package(pkg, manifest={'icon_file': 'icon.svg'})
            (pkg / 'icon.svg').write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg"><script>x()</script></svg>')
            with self.assertRaises(ValueError):
                validate_package(pkg)
            self.assertIsNone(resolve_icon_file(pkg, {'icon_file': 'icon.svg'}, strict=False))


class PluginIconApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_root = Path(self.tmp.name) / 'data'
        self.env_patch = patch.dict(os.environ, {'SAKUBOT_DATA': str(self.data_root)})
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

        self.config = Config()
        self.store = Store(self.config.root)
        self.addCleanup(self.store.db.close)
        self.registry = Registry()
        self.runtime = SimpleNamespace(
            config=self.config,
            store=self.store,
            registry=self.registry,
        )
        self.registry.runtime = self.runtime

    async def test_catalog_page_manifest_and_http_icon_endpoint(self):
        png_pkg = self.config.root / 'plugins' / 'keyword_reply@ximing123dw'
        _write_package(png_pkg, name='keyword_reply', manifest={'icon_background': '#124568'})
        (png_pkg / 'icon.png').write_bytes(PNG_BYTES)

        svg_pkg = self.config.root / 'plugins' / 'vector_demo'
        _write_package(svg_pkg, name='vector_demo', manifest={'summary': '向量展示插件', 'icon_file': 'assets/logo.svg', 'icon_monochrome': True})
        (svg_pkg / 'assets').mkdir()
        (svg_pkg / 'assets' / 'logo.svg').write_bytes(VALID_SVG)

        # Pretend vector_demo is loaded with a page
        self.registry.plugins.append(SimpleNamespace(id='vector_demo', availability=lambda: {'available': True}))
        (svg_pkg / 'web' / 'dist').mkdir(parents=True)
        self.registry.add_page('vector_demo', 'manage', 'Vector Demo', svg_pkg / 'web' / 'dist', 'code', 50, ())

        catalog = {row['name']: row for row in self.registry.installed_catalog()}
        png_url = catalog['keyword_reply@ximing123dw']['icon_url']
        svg_url = catalog['vector_demo']['icon_url']
        self.assertEqual(png_url, f'/api/plugins/keyword_reply@ximing123dw/icon/{icon_version(PNG_BYTES)}')
        self.assertEqual(svg_url, f'/api/plugins/vector_demo/icon/{icon_version(VALID_SVG)}')
        self.assertEqual(catalog['keyword_reply@ximing123dw']['icon'], 'chat')
        self.assertEqual(catalog['vector_demo']['description'], '向量展示插件')

        pages = self.registry.page_manifest()
        self.assertEqual(len(pages), 1)
        self.assertEqual(pages[0]['icon_url'], svg_url)
        self.assertTrue(pages[0]['icon_monochrome'])
        self.assertTrue(catalog['vector_demo']['icon_monochrome'])
        self.assertEqual(catalog['keyword_reply@ximing123dw']['icon_background'], '#124568')

        app = FastAPI()

        @app.middleware('http')
        async def headers_mw(request, call_next):
            response = await call_next(request)
            if 'Content-Security-Policy' not in response.headers:
                response.headers['Content-Security-Policy'] = "default-src 'self'"
            if request.url.path.startswith('/api/'):
                if getattr(request.scope.get('endpoint'), '__name__', '') not in ('persona_avatar', 'plugin_icon') or response.status_code != 200:
                    response.headers['Cache-Control'] = 'no-store'
            return response

        async def authorize(authorization: str = Header(default='')):
            require_admin(authorization, self.config.token)

        register_console_api(app, authorize, self.config, self.store, self.runtime, None)
        auth_headers = {'Authorization': f'Bearer {self.config.token}'}

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://test') as client:
            # Unauthorized rejected
            unauth = await client.get(png_url)
            self.assertEqual(unauth.status_code, 401)

            # PNG with @-qualified marketplace package ID
            png_resp = await client.get(png_url, headers=auth_headers)
            self.assertEqual(png_resp.status_code, 200)
            self.assertEqual(png_resp.content, PNG_BYTES)
            self.assertEqual(png_resp.headers['content-type'], 'image/png')
            self.assertEqual(png_resp.headers['cache-control'], 'private, max-age=31536000, immutable')
            self.assertEqual(png_resp.headers['x-content-type-options'], 'nosniff')

            # SVG served with strict sandbox CSP preserved through middleware
            svg_resp = await client.get(svg_url, headers=auth_headers)
            self.assertEqual(svg_resp.status_code, 200)
            self.assertEqual(svg_resp.content, VALID_SVG)
            self.assertEqual(svg_resp.headers['content-type'], 'image/svg+xml')
            self.assertEqual(svg_resp.headers['content-security-policy'], SVG_SANDBOX_CSP)
            self.assertEqual(svg_resp.headers['cache-control'], 'private, max-age=31536000, immutable')

            # Wrong version hash or unknown plugin -> 404
            stale = await client.get('/api/plugins/vector_demo/icon/' + '0' * 24, headers=auth_headers)
            self.assertEqual(stale.status_code, 404)
            missing = await client.get('/api/plugins/nonexistent/icon/' + '0' * 24, headers=auth_headers)
            self.assertEqual(missing.status_code, 404)


if __name__ == '__main__':
    unittest.main()
