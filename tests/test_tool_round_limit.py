import json
import os
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx

from sakubot.config import Config, Settings
from sakubot.model import Model
from sakubot.plugin import Invocation
from sakubot.runtime import Runtime
from sakubot.store import Store


class ToolRoundLimitTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SAKUBOT_DATA=root))
        config = Config()
        config.settings = Settings(
            max_steps=1, compression_enabled=False, main_model_id='model',
            providers=[{'id': 'provider', 'name': 'Test', 'api_base': 'https://example.test'}],
            models=[{'id': 'model', 'provider_id': 'provider', 'model_id': 'test',
                     'capabilities': {'tools': True}, 'extra_body': {'tool_choice': 'auto'}}])
        runtime = self.runtime = Runtime(config, Store(config.root))
        self.addCleanup(runtime.store.db.close)
        runtime.model = Model(config.settings)
        await runtime.model.close()
        self.requests = []
        self.responses = []

        def respond(request):
            self.requests.append(json.loads(request.content))
            reply = self.responses.pop(0)
            if reply is None:
                return httpx.Response(503, headers={'retry-after': '0'})
            return httpx.Response(200, json={'choices': [{'message': reply}]})

        runtime.model.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(runtime.model.close)
        runtime.registry.call = AsyncMock(return_value={'value': 42})
        tool = Mock(plugin_id='test')
        tool.name = 'example'
        tool.schema.return_value = {'type': 'function', 'function': {'name': 'example'}}
        runtime.registry.model_tools = Mock(return_value=[tool])
        runtime.registry.eager_tools = Mock(return_value=False)
        runtime.conversation.notify = AsyncMock()
        runtime.prompt_environment = lambda inv: []
        runtime.prepare_agent = Mock()
        self.inv = Invocation('run', 'main', model_id='model', persona_id='default',
                              metadata={'_model_settings': config.settings, '_prompt_header': 'header'})
        self.messages = [{'role': 'system', 'content': 'header'}, {'role': 'user', 'content': 'test'}]

    def batch(self, *ids):
        return {'tool_calls': [{'id': identifier, 'type': 'function',
                'function': {'name': 'example', 'arguments': '{}'}} for identifier in ids]}

    async def test_final_request_and_retry_only_receive_text_instructions(self):
        self.responses = [self.batch('a', 'b'), None, {'content': '完成'}]
        result, _ = await self.runtime.agent_loop(self.messages, self.inv)
        self.assertEqual(result, '完成')
        self.assertEqual(self.runtime.registry.call.await_count, 2)
        first, final, retry = self.requests
        self.assertTrue(first['tools'])
        self.assertEqual(final, retry)
        self.assertNotIn('tools', final)
        self.assertNotIn('tool_choice', final)
        self.assertEqual([m['tool_call_id'] for m in final['messages'] if m['role'] == 'tool'], ['a', 'b'])
        self.assertIn('工具调用轮数上限', final['messages'][-1]['content'])
        self.assertNotIn('工具调用轮数上限', str(self.messages))
        self.assertEqual(self.inv.metadata['function_snapshots'][-1]['functions'], [])
        checkpoint = self.inv.metadata['retry_checkpoint']
        self.assertEqual(checkpoint['metadata']['_remaining_tool_rounds'], 0)
        self.assertEqual(checkpoint['one_shot'][-1]['_injection']['source'], 'framework.tool_round_limit')

    async def test_unlimited_preserves_numeric_limit(self):
        settings = self.runtime.config.settings
        settings.unlimited_steps = True
        self.responses = [self.batch('a'), self.batch('b'), {'content': '完成'}]
        result, _ = await self.runtime.agent_loop(self.messages, self.inv)
        self.assertEqual(result, '完成')
        self.assertEqual(settings.max_steps, 1)
        self.assertTrue(all(request['tools'] for request in self.requests))
        self.assertNotIn('工具调用轮数上限', str(self.requests))

    async def test_final_request_cannot_execute_unsolicited_tools(self):
        self.responses = [self.batch('a'), {**self.batch('b'), 'content': '部分完成'}]
        result, _ = await self.runtime.agent_loop(self.messages, self.inv)
        self.assertEqual(result, '部分完成')
        self.runtime.registry.call.assert_awaited_once()
        self.assertNotIn('tool_calls', self.messages[-1])

    async def test_correlated_wakes_wait_for_complete_tool_batch(self):
        runtime = self.runtime
        runtime.config.settings.max_steps = 3
        runtime.registry.runtime = runtime
        runtime.recall_for_wake = AsyncMock()
        self.inv.instance = runtime.agents.get('main')
        await runtime.emit('wake','workspace','original',merge='correlated',group='origin',insertion='boundary')
        first = runtime.store.claim()
        self.inv.metadata.update(wake_events=[first],_main_event_id=first['id'])
        runtime.current_run = {'id':self.inv.run_id}
        during = []

        async def tool(name, arguments, invocation, **kwargs):
            await runtime.emit('wake','workspace','receipt-' + invocation.call_id,
                               merge='correlated',group='origin',insertion='boundary')
            during.append(len(invocation.metadata['wake_events']))
            return {'ok':True}

        runtime.registry.call.side_effect = tool
        self.responses = [self.batch('a','b'), {'content':'完成'}]
        await runtime.agent_loop(self.messages,self.inv)
        self.assertEqual(during,[1,1])
        self.assertEqual(len(self.inv.metadata['wake_events']),3)
        self.assertEqual(len(self.requests),2)
        rows = self.requests[-1]['messages']
        tools = [i for i,row in enumerate(rows) if row['role']=='tool']
        self.assertEqual(len(tools),2)
        self.assertEqual(tools[1],tools[0]+1)
        for key in ('receipt-a','receipt-b'):
            self.assertNotIn(key,str(rows[:tools[-1]+1]))
            self.assertEqual(str(rows[tools[-1]+1:]).count(key),1)
