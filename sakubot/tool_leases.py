"""Agent-scoped tool-definition presentation; deadlines never restrict execution."""
import time
from datetime import datetime, timedelta

from .local_time import local_zone

LIFETIMES = ('wake', '30m', '1h', '2h', 'today')
DURATIONS = {'30m': 1800, '1h': 3600, '2h': 7200}


def lifetime_schema():
    return {'type': 'string', 'enum': list(LIFETIMES), 'default': 'wake',
            'description': '工具定义呈现期限：wake 当前完整唤醒轮结束；30m/1h/2h 从加载成功计时；today 到下一次系统时区的当地时间零点。重复加载覆盖，不因使用续期；不限制已知工具按当前权限执行。'}


class ToolLeases:
    prefix = 'tool-group-leases:'

    def __init__(self, runtime):
        self.runtime = runtime
        # Clear expired records left by Agents that have not woken again.
        for row in runtime.store.rows('SELECT key FROM kv WHERE key LIKE ?', (self.prefix + '%',)):
            self._persistent(row['key'][len(self.prefix):])

    @staticmethod
    def validate(lifetime):
        if lifetime not in LIFETIMES:
            raise ValueError('lifetime 仅支持 wake、30m、1h、2h、today')

    def _save(self, agent_id, records):
        key = self.prefix + agent_id
        if records:
            self.runtime.store.kv_set(key, records)
        else:
            self.runtime.store.execute('DELETE FROM kv WHERE key=?', (key,))

    def clear_agent(self, agent_id):
        self._save(agent_id, {})

    def _persistent(self, agent_id):
        records = self.runtime.store.kv_get(self.prefix + agent_id, {})
        now = time.time()
        active = {key: row for key, row in records.items() if row['expires_at'] > now}
        if active != records:
            self._save(agent_id, active)
        return active

    def active(self, invocation):
        # Use the actual Agent ID, never source_of(): forks do not inherit grants.
        return {**self._persistent(invocation.agent_id), **invocation._tool_group_loads}

    def grant(self, invocation, kind, identifier, names, lifetime):
        self.validate(lifetime)
        now = time.time()
        expires = None
        if lifetime in DURATIONS:
            expires = now + DURATIONS[lifetime]
        elif lifetime == 'today':
            expires = (datetime.fromtimestamp(now, local_zone()).replace(hour=0, minute=0, second=0, microsecond=0)
                       + timedelta(days=1)).timestamp()
        row = {'type': kind, 'id': identifier, 'names': list(names), 'lifetime': lifetime,
               'loaded_at': now, 'expires_at': expires}
        key = kind + ':' + identifier
        records = self._persistent(invocation.agent_id)
        if lifetime == 'wake':
            records.pop(key, None)
            invocation._tool_group_loads[key] = row
        else:
            invocation._tool_group_loads.pop(key, None)
            records[key] = row
        self._save(invocation.agent_id, records)
        return {'lifetime': lifetime, 'loaded_at': now, 'expires_at': expires,
                'expires_at_iso': datetime.fromtimestamp(expires, local_zone()).isoformat() if expires is not None else None,
                'timezone': local_zone().key}

    def names(self, invocation, eligible):
        names = set()
        sources = self.runtime.mcp.sources()
        for row in self.active(invocation).values():
            source = sources.get(row['id']) if row['type'] == 'mcp' else None
            for name in row['names']:
                tool = eligible.get(name)
                if tool is None or tool.exposure == 'internal':
                    continue
                if row['type'] == 'plugin':
                    matches = tool.plugin_id == row['id'] and not (tool.plugin_id == 'mcp' and tool.group)
                else:
                    matches = source is not None and tool.plugin_id == 'mcp' and tool.group == source.group
                if matches:
                    names.add(name)
        return names
