"""Compare successive model requests without retaining a copy of their content."""

import hashlib
import json
from collections import OrderedDict
from dataclasses import dataclass


def fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode()
    return hashlib.sha256(raw).digest()


def message_origin(message, tools):
    context = message.get('_context', {})
    metadata = message.get('_injection')
    source = (metadata.get('source') if isinstance(metadata, dict) else None) or context.get('source') or message.get('_source')
    if source:
        return str(source)
    if message.get('_prompt_version'):
        return 'persona'
    if message.get('_capabilities'):
        return 'capabilities'
    if message.get('_summary'):
        return 'summary'
    event_id = context.get('event_id') or message.get('_wake_event_id') or message.get('_event_id')
    if event_id:
        return 'event:' + str(event_id)
    if message.get('_active_task'):
        return 'wake'
    if message.get('role') == 'tool':
        return tools.get(message.get('tool_call_id'), 'tool')
    return ''


@dataclass(frozen=True)
class MessageFingerprint:
    digest: bytes
    role: str
    source: str

    def label(self):
        return {'role': self.role, 'source': self.source}


@dataclass(frozen=True)
class RequestFingerprint:
    run_id: str
    model: tuple
    tools: bytes
    parameters: bytes
    messages: list[MessageFingerprint]


class RequestPrefixDiagnostics:
    """Keep a bounded sample of the latest fingerprint for each Agent."""

    def __init__(self, limit=32):
        self.latest = OrderedDict()
        self.limit = limit

    def capture(self, agent_id, run_id, payload, request_messages, *, baseline_id=None, model_key=''):
        previous = self.latest.get(agent_id)
        if previous:
            baseline = 'same_wake' if previous.run_id == run_id else 'previous_wake'
        else:
            previous = self.latest.get(baseline_id)
            baseline = 'source_agent' if previous else 'none'

        tools = {}
        messages = []
        for index, message in enumerate(payload.get('messages', [])):
            original = request_messages[index] if index < len(request_messages) else message
            for call in message.get('tool_calls') or []:
                if isinstance(call, dict) and isinstance(call.get('id'), str):
                    function = call.get('function')
                    if isinstance(function, dict):
                        tools[call['id']] = function.get('name') or 'tool'
            messages.append(MessageFingerprint(fingerprint(message), message.get('role', ''), message_origin(original, tools)))
        current = RequestFingerprint(
            run_id=run_id,
            model=(model_key, payload.get('model', '')),
            tools=fingerprint(payload.get('tools', [])),
            parameters=fingerprint({key: value for key, value in payload.items() if key not in ('model', 'messages', 'tools')}),
            messages=messages,
        )
        self.latest[agent_id] = current
        self.latest.move_to_end(agent_id)
        if len(self.latest) > self.limit:
            self.latest.popitem(last=False)

        version = request_messages[0].get('_prompt_version') if request_messages else None
        result = {'baseline': baseline, 'prompt_version': version}
        if previous is None:
            return result

        old = previous.messages
        shared = next(
            (index for index, (a, b) in enumerate(zip(old, messages)) if a.digest != b.digest),
            min(len(old), len(messages)),
        )
        difference = None
        if shared < max(len(old), len(messages)):
            difference = {
                'index': shared + 1,
                'previous': old[shared].label() if shared < len(old) else None,
                'current': messages[shared].label() if shared < len(messages) else None,
            }
        return {
            **result,
            'shared_messages': shared,
            'difference': difference,
            'model_changed': previous.model != current.model,
            'tools_changed': previous.tools != current.tools,
            'parameters_changed': previous.parameters != current.parameters,
        }
