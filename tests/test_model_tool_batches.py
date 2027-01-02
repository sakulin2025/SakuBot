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

    async def test_retry_only_rejected_completion(self):
        from unittest.mock import patch
        self.model.settings.request_retry.max_retries = 3
        requests = []
        responses = iter([self.sse_response('length'), self.json_response('length', tool_calls=[self.call]),
                          self.sse_response('tool_calls')])

        def respond(request):
            requests.append(json.loads(request.content))
            return next(responses)

        await self.model.client.aclose()
        self.model.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        self.addAsyncCleanup(self.model.close)
        with patch('sakubot.request_retry.delay', return_value=0):
            result, _ = await self.complete(True)
        self.assertEqual([r['max_tokens'] for r in requests], [4096, 8192, 16384])
        self.assertTrue(all(r['messages'] == requests[0]['messages'] for r in requests))
        self.assertEqual(result['tool_calls'], [self.call])

    async def test_filter_never_retries(self):
        from unittest.mock import patch
        self.model.settings.request_retry.max_retries = 3
        self.response = self.sse_response('content_filter')
        with patch('sakubot.request_retry.delay') as delay, self.assertRaisesRegex(RuntimeError, '内容过滤') as caught:
            await self.complete(True)
        delay.assert_not_called()
        self.assertEqual(caught.exception.details['finish_reason'], 'content_filter')

    async def test_explicit_cap_and_window_and_retry_budget(self):
        from unittest.mock import patch
        self.model.settings.request_retry.max_retries = 1
        selected = self.model.settings.selected_model()[1]
        self.response = self.json_response('length', tool_calls=[self.call])
        for extra, expected in [({'max_completion_tokens': 512}, [512, 512]), ({}, [4096, 5000])]:
            selected.extra_body = extra
            selected.effective_window = lambda: 5100
            limits = []
            with patch('sakubot.request_retry.delay', return_value=0), patch('sakubot.token_budget.estimate', return_value=100), self.assertRaisesRegex(RuntimeError, '长度限制') as caught:
                await self.model.complete([{'role':'system','content':'Contract'}], prompt_header='Contract',
                    on_request=lambda p: limits.append(p.get('max_tokens', p.get('max_completion_tokens'))))
            self.assertEqual(limits, expected)
            self.assertEqual(caught.exception.details['output_limit'], expected[-1])
