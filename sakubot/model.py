import json
import math
from urllib.parse import urlsplit

import httpx


class ModelRequestError(RuntimeError):
    def __init__(self, details):
        self.details = details
        super().__init__('模型请求失败：' + json.dumps(details, ensure_ascii=False))


def request_error(provider, model, response=None, error=None):
    # Only allow diagnostic headers; never persist authentication headers.
    details = {'provider_id': provider.id, 'model': model.model_id,
        'endpoint': provider.api_base.split('?')[0] + '/chat/completions'}
    if response is not None:
        body = response.text[:16000]
        if provider.api_key:
            body = body.replace(provider.api_key, '[redacted]')
        details.update(status=response.status_code, response_body=body,
            body_truncated=len(response.text) > 16000,
            headers={k: v for k, v in response.headers.items() if k.lower() in
                ('x-request-id', 'request-id', 'cf-ray', 'retry-after', 'content-type', 'date')})
    if error is not None:
        details.update(error_type=type(error).__name__, error=str(error)[:2000])
    return ModelRequestError(details)


class ToolBatchStopped(RuntimeError):
    def __init__(self, reason, payload, usage, count):
        limit = payload.get('max_tokens', payload.get('max_completion_tokens'))
        self.details = {'finish_reason': reason, 'output_limit': limit,
                        'tool_call_count': count}
        if isinstance(usage, dict):
            for key in ('prompt_tokens', 'completion_tokens'):
                if type(usage.get(key)) is int:
                    self.details[key] = usage[key]
        cause = f'输出达到长度限制（请求上限 {limit} tokens）' if reason == 'length' else '触发内容过滤'
        super().__init__(f'模型{cause}，未执行这批工具调用')


def validate_tool_batch(message, model, payload, usage):
    if not message.get('tool_calls'):
        return
    if not model.capabilities.tools:
        raise RuntimeError('模型返回了未启用的工具调用')
    if message.get('_finish_reason') in ('length', 'content_filter'):
        raise ToolBatchStopped(message['_finish_reason'], payload, usage, len(message['tool_calls']))


def reply_content(content):
    if isinstance(content, list):
        return ''.join(part['text'] for part in content if isinstance(part, dict)
                       and part.get('type', 'text') in ('text', 'output_text')
                       and isinstance(part.get('text'), str))
    if isinstance(content, (str, type(None))):
        return content
    return json.dumps(content, ensure_ascii=False)


class Model:
    def __init__(self, settings):
        self.settings = settings
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15), trust_env=False)

    async def close(self):
        await self.client.aclose()

    async def embed(self, provider, model, texts):
        payload = {'model': model.model_id, 'input': texts}
        if 'dimensions' in model.extra_body:
            payload['dimensions'] = model.extra_body['dimensions']
        try:
            response = await self.client.post(provider.api_base + '/embeddings', headers={'Authorization': 'Bearer ' + provider.api_key} if provider.api_key else {}, json=payload, timeout=45)
            if response.status_code != 200:
                raise RuntimeError('向量模型检查失败（HTTP ' + str(response.status_code) + '）')
            data = response.json()['data']
            if not isinstance(data, list) or len(data) != len(texts):
                raise ValueError()
            ordered = sorted(data, key=lambda item: item['index'])
            if [item['index'] for item in ordered] != list(range(len(texts))):
                raise ValueError()
            vectors = []
            for item in ordered:
                vector = item['embedding']
                if not isinstance(vector, list) or not 1 <= len(vector) <= 65536 or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector):
                    raise ValueError()
                norm = math.sqrt(sum(v * v for v in vector))
                if not norm or not math.isfinite(norm):
                    raise ValueError()
                vectors.append([v / norm for v in vector])
            if len({len(vector) for vector in vectors}) != 1:
                raise ValueError()
            return vectors
        except httpx.HTTPError:
            raise RuntimeError('向量模型连接失败') from None
        except (KeyError, TypeError, ValueError, OverflowError):
            raise RuntimeError('向量模型返回格式无效') from None

    async def complete_task(self, system_prompt, content, **options):
        # Stateless jobs use a fixed caller-owned contract and a separate user input.
        return await self.complete([
            {'role': 'system', 'content': system_prompt},
            {'role': 'user', 'content': content},
        ], prompt_header=system_prompt, **options)

    async def complete(self, messages, tools=None, lightweight=False, model_id=None, output_tokens=None, on_delta=None, on_request=None, settings=None, on_retry=None, on_failure=None, on_attempt=None, *, prompt_header, direct_answer=False):
        from .request_retry import complete
        settings=settings or self.settings
        # Retry only the rejected completion. No partial call enters the Agent loop.
        default_limit = 4096
        async def operation():
            nonlocal default_limit
            try:
                return await self._complete_once(
                    messages, tools, lightweight, model_id, output_tokens, on_delta, on_request, settings,
                    prompt_header=prompt_header, direct_answer=direct_answer, default_limit=default_limit)
            except ToolBatchStopped as exc:
                if exc.details['finish_reason'] == 'length':
                    default_limit = min(default_limit * 2, 16384)
                raise
        return await complete(operation,settings,on_retry,on_failure,on_attempt)

    async def _complete_once(self, messages, tools=None, lightweight=False, model_id=None, output_tokens=None, on_delta=None, on_request=None, settings=None, *, prompt_header, direct_answer=False, default_limit=4096):
        provider, model = (settings or self.settings).selected_model(lightweight, model_id=model_id)
        if provider is None:
            raise RuntimeError("未选择已启用的文本模型")
        if not model.capabilities.tools:
            tools = None
        payload = dict(model.extra_body)
        token_field = "max_tokens"
        if direct_answer:
            host = urlsplit(provider.api_base).hostname
            if host in ("api.deepseek.com", "api.xiaomimimo.com"):
                # These APIs charge thinking against the same limit as the answer.
                payload["thinking"] = {"type": "disabled"}
            if host == "api.xiaomimimo.com":
                token_field = "max_completion_tokens"
        use_default = output_tokens is None and not {'max_tokens', 'max_completion_tokens'}.intersection(payload)
        if use_default:
            payload[token_field] = 4096
        if output_tokens is not None:
            payload.pop("max_completion_tokens", None)
            payload.pop("max_tokens", None)
            payload[token_field] = output_tokens
        reserve = payload.get("max_tokens", payload.get("max_completion_tokens", 4096))
        prepared, remaining = self._prepare_with_budget(messages, tools, model, reserve)
        if use_default and default_limit > reserve:
            payload[token_field] = min(default_limit, remaining) if remaining is not None else default_limit
        if not prepared or prepared[0] != {'role': 'system', 'content': prompt_header}:
            raise RuntimeError('模型请求的首条系统提示与智能体配置快照不一致')
        payload.update(model=model.model_id, messages=prepared, stream=on_delta is not None)
        if tools:
            payload["tools"] = tools
        else:
            payload.pop("functions", None)
            payload.pop("function_call", None)
            payload.pop("tool_choice", None)
            payload.pop("parallel_tool_calls", None)
        if on_request is not None:
            on_request(payload)
        if on_delta is not None:
            return await self.stream(provider, model, payload, on_delta)
        try:
            response = await self.client.post(provider.api_base + "/chat/completions",
                headers={"Authorization": "Bearer " + provider.api_key} if provider.api_key else {}, json=payload)
        except httpx.HTTPError as exc:
            raise request_error(provider, model, error=exc) from None
        if response.status_code != 200:
            raise request_error(provider, model, response=response)
        try:
            body = response.json()
            message = body["choices"][0]["message"]
            if not isinstance(message, dict):
                raise ValueError()
            # Preserve reasoning_content for providers which require it on tool turns.
            allowed = ("role", "content", "tool_calls", "reasoning_content")
            result = {key: value for key, value in message.items() if key in allowed}
            result["role"] = "assistant"
            result["_finish_reason"] = body["choices"][0].get("finish_reason")
            validate_tool_batch(result, model, payload, body.get('usage'))
            if "content" in result:
                result["content"] = reply_content(result["content"])
            return result, body.get("usage", {})
        except (KeyError, IndexError, ValueError, TypeError):
            raise RuntimeError("模型接口返回格式不兼容 Chat Completions") from None

    async def stream(self, provider, model, payload, on_delta):
        headers = {"Authorization": "Bearer " + provider.api_key} if provider.api_key else {}
        result = {'role': 'assistant', 'content': ''}
        calls, usage, completed = {}, {}, False

        async def packet(raw):
            nonlocal usage, completed
            if raw.strip() == '[DONE]':
                completed = True
                return
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError()
            if body.get('error'):
                raise request_error(provider, model, error=RuntimeError(json.dumps(body['error'], ensure_ascii=False).replace(provider.api_key, '[redacted]') if provider.api_key else json.dumps(body['error'], ensure_ascii=False)))
            if body.get('usage'):
                usage = body['usage']
            for choice in body.get('choices', []):
                if choice.get('index', 0) != 0:
                    continue
                if choice.get('finish_reason') is not None:
                    result['_finish_reason'] = choice['finish_reason']
                    completed = True
                delta = choice.get('delta', {})
                content = delta.get('content')
                if isinstance(content, list):
                    content = reply_content(content)
                if isinstance(content, str) and content:
                    result['content'] += content
                    await on_delta(content)
                reasoning = delta.get('reasoning_content')
                if isinstance(reasoning, str):
                    result['reasoning_content'] = result.get('reasoning_content', '') + reasoning
                for call in delta.get('tool_calls') or []:
                    index = call.get('index', 0)
                    current = calls.setdefault(index, {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                    if call.get('id'):
                        current['id'] = call['id']
                    function = call.get('function') or {}
                    current['function']['name'] += function.get('name') or ''
                    current['function']['arguments'] += function.get('arguments') or ''

        try:
            async with self.client.stream('POST', provider.api_base + '/chat/completions', headers=headers, json=payload) as response:
                if response.status_code != 200:
                    await response.aread()
                    raise request_error(provider, model, response=response)
                if 'application/json' in response.headers.get('content-type', ''):
                    body = json.loads(await response.aread())
                    message = body['choices'][0]['message']
                    if not isinstance(message, dict):
                        raise ValueError()
                    result = {key: value for key, value in message.items() if key in ('role', 'content', 'tool_calls', 'reasoning_content')}
                    result['role'] = 'assistant'
                    result['_finish_reason'] = body['choices'][0].get('finish_reason')
                    validate_tool_batch(result, model, payload, body.get('usage'))
                    if 'content' in result:
                        result['content'] = reply_content(result['content'])
                    if isinstance(result.get('content'), str) and result['content']:
                        await on_delta(result['content'])
                    return result, body.get('usage', {})
                data = []
                async for line in response.aiter_lines():
                    if not line:
                        if data:
                            await packet('\n'.join(data))
                            data = []
                    elif line.startswith('data:'):
                        data.append(line[5:].lstrip())
                if data:
                    await packet('\n'.join(data))
            if not completed:
                raise ModelRequestError({'provider_id':provider.id,'model':model.model_id,'error_type':'IncompleteResponse','error':'模型流式响应中断'})
            if calls:
                result['tool_calls'] = [calls[index] for index in sorted(calls)]
            validate_tool_batch(result, model, payload, usage)
            return result, usage
        except httpx.HTTPError as exc:
            raise request_error(provider, model, error=exc) from None
        except (ValueError, KeyError, IndexError, TypeError):
            raise RuntimeError('模型流式响应格式不兼容 Chat Completions') from None

    @staticmethod
    def wire_messages(messages, model):
        prepared = []
        for message in messages:
            item = {key: value for key, value in message.items() if not key.startswith("_")}
            if isinstance(item.get("content"), list):
                content = []
                for part in item["content"]:
                    if part.get("type") == "image_url" and not model.capabilities.image:
                        content.append({"type": "text", "text": "[图像能力未启用]"})
                    elif part.get("type") == "input_audio" and not model.capabilities.audio:
                        content.append({"type": "text", "text": "[音频能力未启用]"})
                    else:
                        content.append(part)
                item["content"] = content
            prepared.append(item)
        return prepared

    def prepare_messages(self, messages, tools, model, reserve):
        return self._prepare_with_budget(messages, tools, model, reserve)[0]

    def _prepare_with_budget(self, messages, tools, model, reserve):
        prepared = self.wire_messages(messages, model)
        window = model.effective_window()
        remaining = None
        if window:
            from .token_budget import estimate
            ratio = getattr(self, 'token_ratios', {}).get(model.id, 1)
            remaining = math.floor(window - estimate(prepared, tools) * ratio)
            if remaining < reserve:
                raise RuntimeError("上下文超过模型窗口；原文未被裁掉，请压缩历史或缩小本次工具结果")
        return prepared, remaining
