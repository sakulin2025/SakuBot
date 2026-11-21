import json
import unittest
from types import SimpleNamespace as NS

import httpx

from sakubot.model import Model


class ModelToolBatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        provider = NS(id='mock', api_base='https://model.invalid', api_key='')
        selected = NS(id='test', model_id='test', extra_body={},
                      capabilities=NS(tools=True), effective_window=lambda: 0)
        settings = NS(selected_model=lambda *args, **kwargs: (provider, selected),
                      request_retry=NS(max_retries=0))
        self.model = Model(settings)
        await self.model.close()
        self.model.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: self.response))
        self.addAsyncCleanup(self.model.close)
        self.call = {'id': 'call', 'type': 'function', 'function': {'name': 'example', 'arguments': '{}'}}

    async def complete(self, streamed):
        async def delta(text):
            pass
        return await self.model.complete(
            [{'role': 'system', 'content': 'Contract'}], on_delta=delta if streamed else None,
            prompt_header='Contract')

    def json_response(self, reason, **message):
        return httpx.Response(200, json={'choices': [
            {'message': {'role': 'assistant', **message}, 'finish_reason': reason}]})

    def sse_response(self, reason):
        calls = {'choices': [{'index': 0, 'delta': {'tool_calls': [self.call]}}]}
        end = {'choices': [{'index': 0, 'delta': {}, 'finish_reason': reason}]}
        content = ''.join('data: ' + json.dumps(item) + '\n\n' for item in (calls, end))
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
                              text=content + 'data: [DONE]\n\n')

    async def test_rejects_cut_off_batches_in_json_and_streaming_responses(self):
        for reason in ('length', 'content_filter'):
            for mode in ('json', 'json-fallback', 'stream'):
                with self.subTest(reason=reason, mode=mode):
                    self.response = (self.sse_response(reason) if mode == 'stream'
                                     else self.json_response(reason, tool_calls=[self.call]))
                    with self.assertRaisesRegex(RuntimeError, '未执行这批工具'):
                        await self.complete(streamed=mode != 'json')

    async def test_keeps_tool_calls_when_provider_completes_the_batch(self):
        self.response = self.sse_response('tool_calls')
        message, _ = await self.complete(streamed=True)
        self.assertEqual(message['tool_calls'], [self.call])

    async def test_keeps_truncated_plain_text_under_existing_policy(self):
        self.response = self.json_response('length', content='Partial text')
        message, _ = await self.complete(streamed=False)
        self.assertEqual(message['content'], 'Partial text')
