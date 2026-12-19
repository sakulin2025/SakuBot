from sakubot.plugin import Plugin
from .service import TimerSources
from .schemas import MANAGE, EVENT
from .timing import next_daily


class Extension(Plugin):
    name = 'timers'
    next_daily = staticmethod(next_daily)

    def setup(self):
        self.service = TimerSources(self)
        self.trigger_source('triggered.*', '定时任务触发', event_schema=EVENT,
                            id_description='timers.triggered.<定时源ID>；同一源仅一个时钟，可绑定多个唤醒或脚本动作。')
        self.skill_handler('schedule_manage',
            '管理定时事件源及执行器：list/get/save/delete/status/history。definition 仅含名称、启停和once/interval/daily时间规则；bindings可一并新增/修改/删除唤醒或脚本动作。一次原子保存，不执行动作。新建省略id；编辑/删除须expected_version，编辑绑定另带绑定版本。查询返回event_source、next_at、completed、直接及通配绑定。暂停保留时钟，修改动作不重计时；停机最多补一次。删除源一并删除精确绑定，保留通配与历史。',
            MANAGE, self.manage, skill='schedules', tool_exposure='deferred')
        self.api('catalog', self.catalog)
        self.api('schedules', self.page_list)
        self.api('schedules', self.page_manage, methods=('POST',))

    async def start(self):
        self.background(self.service.loop())

    async def catalog(self, request):
        return {'items': self.service.items()}

    async def page_list(self, request):
        return self.service.items()

    async def page_manage(self, request):
        return await self.call_tool('schedule_manage', await request.json())

    async def manage(self, invocation, args):
        action, key = args['action'], args.get('id', '')
        if action in ('list', 'status'):
            return self.service.get(key) if key else self.service.items()
        if action == 'get':
            return self.service.get(key)
        if action == 'save':
            return self.service.save(key, args.get('definition', {}), args.get('expected_version'), args.get('bindings'))
        if action == 'delete':
            return self.service.delete(key, args.get('expected_version'))
        if action == 'history':
            return self.service.history(key, args.get('limit', 50), args.get('before'))
        raise ValueError('操作无效')
