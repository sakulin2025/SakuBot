"""Execute one named Python skill function; no model tools or automation privileges."""
import asyncio
import inspect
import json
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace


async def main():
    protocol = sys.stdout
    boot = json.loads(sys.stdin.readline())
    sys.stdout = sys.stderr
    sequence = 0
    lock = asyncio.Lock()

    def send(packet):
        protocol.write(json.dumps(packet, ensure_ascii=False, allow_nan=False) + '\n')
        protocol.flush()

    async def call(skill, func, args=None):
        nonlocal sequence
        async with lock:
            sequence += 1
            send({'op': 'call', 'id': sequence, 'skill': skill, 'func': func, 'args': args or {}})
            raw = await asyncio.to_thread(sys.stdin.readline)
            if not raw:
                raise RuntimeError('技能桥接已关闭')
            response = json.loads(raw)
            if response.get('id') != sequence or not response.get('ok'):
                raise RuntimeError(response.get('error') or '技能函数调用失败')
            return response.get('result')

    state = dict(boot['state'])
    def save_state(values):
        updated = dict(values)
        state.clear()
        state.update(updated)
        send({'op': 'state', 'values': state})
    ctx = SimpleNamespace(skill=boot['skill_id'], func=boot['func'], agent_id=boot['agent_id'],
                          run_id=boot['run_id'], workspace=boot['workspace'], data_dir=boot['data_dir'],
                          state=state, save_state=save_state, call=call,
                          log=lambda message: send({'op': 'log', 'message': str(message)}))
    try:
        sys.path.insert(0, str(Path(boot['code_path']).parent))
        namespace = {'__name__': '__sakubot_skill__', '__file__': boot['code_path']}
        exec(compile(boot['source'], boot['code_path'], 'exec'), namespace)
        function = namespace[boot['callable']]
        arguments = dict(boot['args'])
        if 'ctx' in inspect.signature(function).parameters:
            arguments['ctx'] = ctx
        result = function(**arguments)
        if inspect.isawaitable(result):
            result = await result
        send({'op': 'result', 'result': result})
    except BaseException as exc:
        traceback.print_exc(file=sys.stderr)
        send({'op': 'failed', 'error': str(exc)[:1000] or type(exc).__name__})
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main()))
