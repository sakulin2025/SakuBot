from sakubot.plugin import object_schema, text
from sakubot.automation.bindings import BINDING_CHANGES


DEFINITION = object_schema({
    'name': text('定时源名称，新建必填'), 'enabled': {'type': 'boolean', 'description': '启用未来触发，默认true'},
    'timing': {'type': 'string', 'enum': ['once', 'interval', 'daily'], 'description': '时间规则，默认interval，每次只选一种'},
    'at': text('once的含时区ISO8601时间'),
    'interval_seconds': {'type': 'integer', 'minimum': 30, 'maximum': 31536000, 'description': 'interval的间隔秒数，默认300'},
    'daily_time': text('daily的HH:MM时间'), 'timezone': text('IANA时区，默认Asia/Shanghai'),
})
MANAGE = object_schema({
    'action': {'type': 'string', 'enum': ['list', 'get', 'save', 'delete', 'status', 'history']},
    'id': text('真实定时源ID，新建省略'), 'definition': DEFINITION, 'bindings': BINDING_CHANGES,
    'expected_version': {'type': 'integer', 'description': '编辑、删除必填，使用最近查询的version'},
    'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200},
    'before': {'type': 'number', 'description': 'history的next_before游标'},
}, ('action',))
EVENT = object_schema({
    'timer_id': text('稳定定时源ID'), 'name': text('生成时名称'),
    'timing': text('once/interval/daily'), 'timezone': text('规则的IANA时区'),
    'scheduled_at': {'type': 'number', 'description': '计划触发Unix秒'},
    'observed_at': {'type': 'number', 'description': '实际生成Unix秒'},
})
