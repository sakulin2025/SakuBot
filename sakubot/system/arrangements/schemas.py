"""Agent-facing configuration fields and event documentation."""
from sakubot.plugin import object_schema, text
from sakubot.automation.bindings import BINDING_CHANGES


CONDITIONS = {
    'state_conditions': {'type': 'array', 'description': '状态判断；缺失、过期或不可用状态不匹配。空数组不限。',
        'items': object_schema({'state_id': text('状态表完整 ID'),
                                'operator': {'type': 'string', 'enum': ['eq', 'ne'], 'description': '是／非：等于／不等于'},
                                'value': {'description': '按状态真实类型填写的目标 JSON 值'}}, ('state_id', 'operator', 'value'))},
    'condition_mode': {'type': 'string', 'enum': ['all', 'any'], 'description': '全部／任一满足，默认 all'},
}
WINDOW = {'start_time': {'type': ['string', 'null'], 'description': '每日起点 HH:MM，包含；单项不限时两端均为 null'},
          'end_time': {'type': ['string', 'null'], 'description': '每日终点 HH:MM，不包含；支持跨午夜，两端相同为全天'}}
ITEM = object_schema({
    'name': text('安排名称，新建必填'), 'enabled': {'type': 'boolean', 'description': '启停，默认 true'},
    'priority': {'type': 'integer', 'enum': [1, 2, 3, 4, 5], 'description': '抽中概率依次为极低、低、均等、较高、最高，默认 3，按相对权重抽选'},
    'daily_max': {'type': ['integer', 'null'], 'minimum': 1, 'description': '每日事件生成上限，默认 1，null 不限次数'},
    **WINDOW, **CONDITIONS,
})
CONFIG = object_schema({
    'enabled': {'type': 'boolean', 'description': '总开关，默认 true'},
    'start_time': text('主区间每日起点 HH:MM，包含'),
    'end_time': text('主区间同日终点 HH:MM，不包含，必须晚于起点'),
    'interval_minutes': {'type': 'number', 'exclusiveMinimum': 0, 'description': '平均轮询间隔分钟，默认 60'},
    'jitter_minutes': {'type': 'number', 'minimum': 0, 'description': '间隔上下波动分钟，默认 15，须小于平均间隔'},
    **CONDITIONS,
})
MANAGE = object_schema({
    'action': {'type': 'string', 'enum': ['list', 'get', 'save', 'delete', 'status', 'history']},
    'id': text('查询取得的真实安排 ID；新建 save 省略，由框架生成'),
    'definition': ITEM,
    'bindings': BINDING_CHANGES,
    'expected_version': {'type': 'integer', 'description': '编辑或删除必填，从 get/list 查询'},
    'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200, 'description': 'history 条数，默认 50'},
    'before': {'type': 'number', 'description': 'history 翻页游标，使用上页 next_before'},
}, ('action',))
CONFIGURE = object_schema({
    'action': {'type': 'string', 'enum': ['get', 'save']},
    'definition': CONFIG,
    'expected_version': {'type': 'integer', 'description': 'save 必填，使用最近 get 的 version'},
}, ('action',))
EVENT = object_schema({
    'arrangement_id': text('稳定安排 ID'), 'name': text('生成时的安排名称'),
    'priority': {'type': 'number', 'description': '生成时权重'}, 'round_id': text('稳定轮次 ID'),
    'triggered_at': {'type': 'number', 'description': '事件生成时间，Unix 秒'},
    'scheduled_at': {'type': 'number', 'description': '本轮原定检查时间，Unix 秒'},
    'local_date': text('计次当地日期 YYYY-MM-DD'), 'timezone': text('统一 IANA 时区'),
    'today_count': {'type': 'integer', 'description': '包含本事件的当日累计次数'},
})
