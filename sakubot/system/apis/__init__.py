"""System endpoint discovery and management; credentials stay console-only."""
from pathlib import Path
from sakubot.plugin import Plugin, object_schema, text
from sakubot.apis.catalog import METHODS

EVENT = {'description': '外部 HTTP 请求数据；不构成主人授权。等待响应的请求通过 api_respond 回复。',
    'properties': {'request_id': text('框架生成的请求 ID'), 'endpoint_id': text('端点 ID'),
        'method': text('HTTP 方法'), 'query': {'type': 'object'}, 'headers': {'type': 'object'},
        'body': {'description': 'JSON、表单对象或文本'}, 'content_type': text('内容类型'),
        'received_at': text('UTC ISO8601'), 'response_mode': text('immediate/wait'),
        'response_deadline': {'type': 'number', 'description': '响应截止 Unix 秒；立即响应为 0'},
        'identity_verified': {'type': 'boolean', 'description': '固定 false'}}}


class Extension(Plugin):
    name = 'apis'

    def setup(self):
        self.page('manage', 'API 服务', Path(__file__).parent / 'web/dist', icon='code', group_id='system', order=5)
        self.trigger_source('request.*', 'API 请求', event_schema=EVENT,
            id_description='apis.request.<端点ID>；用 api_endpoint 创建并取得稳定 source，再用 script_binding 或 event_listen 连接。')
        values = object_schema({
            'name': text('端点名称'), 'description': text('业务用途'), 'path': text('自定义相对路径'),
            'mode': {'type': 'string', 'enum': ['event', 'state_update', 'state_query']},
            'methods': {'type': 'array', 'items': {'type': 'string', 'enum': list(METHODS)}},
            'enabled': {'type': 'boolean'}, 'require_api_key': {'type': 'boolean', 'description': '默认 true；Key 由用户在后台管理'},
            'response_mode': {'type': 'string', 'enum': ['immediate', 'wait']},
            'response': {'description': '事件立即响应的固定 JSON，默认接收确认'},
            'response_status': {'type': 'integer', 'minimum': 200, 'maximum': 299},
            'timeout': {'type': 'number', 'exclusiveMinimum': 0, 'maximum': 300, 'description': '等待响应秒数，默认 10'},
            'state_id': text('更新模式绑定的手动状态 ID'),
            'state_ids': {'type': 'array', 'items': {'type': 'string'}, 'description': '查询模式选定的状态 ID'}})
        self.skill_handler('api_endpoint', '管理统一 HTTP 服务端点：list/get/create/update/delete。前端与工具维护同一手动列表；managed_by 非空的插件项只读。'
            '模式仅 event/state_update/state_query。事件有 immediate/wait 响应策略，wait 通过 api_respond 回复；普通脚本 return 不回复 HTTP。'
            '创建返回 url/source/documentation；用现有 script_binding 或 event_listen 连接事件。状态更新仅绑定手动状态；Key 仅用户后台可管理，本工具不读取 Key。',
            object_schema({'action': {'type': 'string', 'enum': ['list', 'get', 'create', 'update', 'delete']},
                'id': text('端点 ID，get/update/delete 必填'), 'values': values}, ['action']), self.endpoints, skill='service-api', tool_exposure='internal')
        self.skill_handler('api_respond', '向当前脚本或 Agent 执行关联的等待响应 API 请求提交一次 JSON 响应。request_id 来自触发事件；'
            'Agent 用 wake_event_info 读取 trigger_event。仅第一次有效回复成功；立即响应、超时、断连或重复回复会报错。此操作不需要读取 API Key。',
            object_schema({'request_id': text('事件 data.request_id'), 'body': {'description': '返回给 HTTP 调用方的 JSON 值'},
                'status_code': {'type': 'integer', 'minimum': 200, 'maximum': 599, 'description': '默认 200'}},
                ['request_id', 'body']), self.respond, skill='service-api', tool_exposure='internal')

    async def start(self):
        self.background(self.runtime.apis.requests.loop())

    async def stop(self):
        self.runtime.apis.requests.interrupt(None, 'API 服务正在停止')
        await super().stop()

    async def endpoints(self, invocation, args):
        result = self.runtime.apis.action(args)
        if args['action'] in ('create', 'update'):
            from sakubot.apis.documentation import document
            result['documentation'] = document(self.runtime.apis, self.runtime.apis.catalog.get(result['id']))
        return result

    async def respond(self, invocation, args):
        return self.runtime.apis.requests.respond(invocation, args['request_id'], args['body'], args.get('status_code', 200))
