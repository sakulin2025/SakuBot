"""Process-local JSON values for authenticated console sessions."""
import asyncio
import json
import secrets
from urllib.parse import urlsplit

from fastapi import WebSocket, WebSocketDisconnect


class ConsoleState:
    def __init__(self):
        self.values = {}
        self.listeners = {}

    def set(self, key, value):
        value = json.loads(json.dumps(value, allow_nan=False))
        if key in self.values and self.values[key] == value:
            return
        self.values[key] = value
        self._notify(key)

    def remove(self, key):
        if key in self.values:
            del self.values[key]
            self._notify(key)

    def _notify(self, key):
        for event, dirty in self.listeners.items():
            dirty.add(key)
            event.set()

    async def stream(self, socket, config):
        origin = socket.headers.get('origin')
        if origin and urlsplit(origin).netloc.lower() != socket.headers.get('host', '').lower():
            return await socket.close(code=4403)
        await socket.accept()
        event = asyncio.Event()
        dirty = set()
        try:
            auth = await asyncio.wait_for(socket.receive_json(), 10)
            token = auth.get('token') if isinstance(auth, dict) else None
            if not token or not isinstance(token, str) or not secrets.compare_digest(token.encode(), config.token.encode()):
                return await socket.close(code=4401)
            self.listeners[event] = dirty
            await socket.send_json({'type': 'snapshot', 'values': self.values})
            while True:
                try:
                    await asyncio.wait_for(event.wait(), 20)
                except asyncio.TimeoutError:
                    await socket.send_json({'type': 'ping'})
                if not secrets.compare_digest(token.encode(), config.token.encode()):
                    return await socket.close(code=4401)
                event.clear()
                while dirty:
                    key = dirty.pop()
                    await socket.send_json({'type': 'set' if key in self.values else 'remove',
                                            'key': key, 'value': self.values.get(key)})
        except (asyncio.TimeoutError, ValueError, WebSocketDisconnect, OSError):
            pass
        finally:
            self.listeners.pop(event, None)


def register_state(app, runtime, config):
    @app.websocket('/api/state/live')
    async def live(socket: WebSocket):
        await runtime.console_state.stream(socket, config)
