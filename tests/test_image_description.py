import json
from pathlib import Path
import tempfile
import unittest
from tests.plugin_repositories import plugin as fixture_plugin
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from PIL import Image

from sakubot.config import Config, Settings
from sakubot.model import Model
from sakubot.plugin import Invocation
Mattermost = fixture_plugin('mattermost').Extension
Messages = fixture_plugin('qq', 'messages').Messages
from sakubot.runtime import Runtime
from sakubot.store import Store


class ImageDescriptionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict('os.environ', SAKUBOT_DATA=str(self.root)))
        config = Config()
        config.settings = Settings(providers=[
            {'id': 'deepseek', 'name': 'DeepSeek', 'api_base': 'https://api.deepseek.com/v1'},
            {'id': 'mimo', 'name': 'MiMo', 'api_base': 'https://api.xiaomimimo.com/v1'},
            {'id': 'other', 'name': 'Other', 'api_base': 'https://other.invalid/v1'},
        ], models=[
            {'id': identifier, 'provider_id': identifier, 'model_id': name, 'capabilities': {'image': True}}
            for identifier, name in (('deepseek', 'deepseek-flash'), ('mimo', 'mimo-v2.6-flash'), ('other', 'vision'))
        ], main_model_id='deepseek')
        self.store = Store(self.root)
        self.addCleanup(self.store.db.close)
        self.runtime = Runtime(config, self.store)
        self.runtime.model = Model(config.settings)
        await self.runtime.model.close()
        self.runtime.model.client = httpx.AsyncClient(transport=httpx.MockTransport(self.respond))
        self.addAsyncCleanup(self.runtime.model.close)
        self.runtime.registry.runtime = self.runtime
        await self.runtime.registry.enable('utilities')
        await self.runtime.registry.enable('skills')
        agent_id = self.runtime.agents.declare('skills', 'image-worker', 'Image worker', model_id='deepseek')
        self.invocation = Invocation('test-run', 'main', agent_id=agent_id, model_id='deepseek', call_id='test-call')
        self.image = self.runtime.workspace.root / 'sample.png'
        Image.new('RGB', (16, 16), 'red').save(self.image)
        self.requests = []
        self.finish_reason = 'stop'
        self.content = [{'type': 'text', 'text': '红色'}, {'type': 'text', 'text': '方块'}]

    def respond(self, request):
        body = json.loads(request.content)
        self.requests.append(body)
        if request.url.host == 'api.deepseek.com' and body.get('thinking') != {'type': 'disabled'}:
            choice = {'message': {'content': None, 'reasoning_content': '内部推理'}, 'finish_reason': 'length'}
        else:
            choice = {'message': {'content': self.content}, 'finish_reason': self.finish_reason}
        return httpx.Response(200, json={'choices': [choice], 'usage': {'completion_tokens': 8}})

    async def call_skill(self, **args):
        return await self.runtime.registry.call('skill_tool', {
            'skill': 'utilities.basics', 'func': 'image_describe', 'args': {'image': self.image.name, **args},
        }, self.invocation)

    async def test_team_skill_returns_description_with_small_budget(self):
        result = await self.call_skill(max_tokens=400)
        self.assertEqual(result['result'], {'description': '红色方块', 'model_id': 'deepseek',
                                             'image': 'sample.png', 'usage': {'completion_tokens': 8}})
        self.assertEqual(self.requests[0]['max_tokens'], 400)
        parts = self.requests[0]['messages'][1]['content']
        self.assertTrue(parts[-1]['image_url']['url'].startswith('data:image/jpeg;base64,'))
        row = self.store.one("SELECT status, resolution FROM tool_calls WHERE call_id='test-call'")
        self.assertEqual(row['status'], 'done')
        self.assertEqual(json.loads(row['resolution'])['func'], 'image_describe')

        await self.runtime.model.complete_task('System prompt', 'Regular text')
        self.assertNotIn('thinking', self.requests[-1])

    async def test_mimo_uses_its_completion_limit_and_other_provider_keeps_its_payload(self):
        await self.call_skill(model_id='mimo', max_tokens=600)
        self.assertEqual(self.requests[-1]['thinking'], {'type': 'disabled'})
        self.assertEqual(self.requests[-1]['max_completion_tokens'], 600)
        self.assertNotIn('max_tokens', self.requests[-1])
        await self.call_skill(model_id='other')
        self.assertNotIn('thinking', self.requests[-1])
        self.assertEqual(self.requests[-1]['max_tokens'], 2048)

    async def test_empty_body_records_finish_reason_and_returns_a_failed_call(self):
        self.finish_reason = 'length'
        self.content = []
        with self.assertRaisesRegex(RuntimeError, '400 Token 上限'):
            await self.call_skill(max_tokens=400)
        event = self.store.one("SELECT data FROM logs WHERE event='image.empty_response'")
        self.assertEqual(json.loads(event['data'])['finish_reason'], 'length')
        self.assertEqual(self.store.one("SELECT status FROM tool_calls WHERE call_id='test-call'")['status'], 'failed')

    async def test_chat_receivers_treat_empty_body_as_failure(self):
        self.content = '  '
        qq = Messages(SimpleNamespace(id="qq@alice", runtime=self.runtime, settings=SimpleNamespace(image_model_id='deepseek')))
        text, status = await qq.describe_image({'url': 'https://example.invalid/sample.png'})
        self.assertEqual(status, 'failed')
        self.assertIn('图片解读失败', text)
        mattermost = Mattermost(self.runtime)
        mattermost.id = 'mattermost'
        mattermost.config = {'image_model_id': 'deepseek'}
        self.assertEqual(await mattermost.describe_image(self.image), '图片解读失败')
        self.assertEqual(self.store.one("SELECT count(*) AS total FROM logs WHERE event='image.empty_response'")['total'], 2)
