from sakubot.plugin import Plugin
from .service import Arrangements
from .schemas import MANAGE, CONFIGURE, EVENT


class Extension(Plugin):
    name = 'arrangements'

    def setup(self):
        self.service = Arrangements(self)
        self.trigger_source('triggered.*', '安排触发', event_schema=EVENT,
                            id_description='arrangements.triggered.<安排ID>。每轮按权重抽选一个；仅产生事件，动作由独立绑定决定。')
        self.skill_handler('arrangement_manage',
            '管理安排事件源及执行器：list/get/save/delete/status/history。save 用 definition 部分更新，可同时用 bindings 新增、修改或删除唤醒/脚本绑定，一次原子保存，不立即执行。新建只需名称；编辑和删除携带 expected_version，编辑绑定另携带绑定版本。查询返回直接绑定及覆盖该源的通配绑定。每日次数按事件生成计，未绑定也计次。删除安排同时移除精确绑定，保留通配绑定和历史。',
            MANAGE, self.manage, skill='arrangements', tool_exposure='deferred')
        self.skill_handler('arrangement_config',
            '查询或保存统一安排配置，action=get/save。save 用 definition 部分更新并提供 expected_version。默认主区间09:00至23:00（系统时区，结束须晚于开始，不跨日）、轮询60分钟±15分钟。主 Agent 运行期间及结束后短暂暂停抽选。先主时间和全局条件，再单项条件与额度，最后按权重每轮抽一个。配置区间外及条件失败均重新随机计时；修改轮询参数或重新启用会重新计时。',
            CONFIGURE, self.configure, skill='arrangements', tool_exposure='deferred')
        self.api('catalog', self.catalog)
        self.api('config', self.read_config)
        self.api('config', self.write_config, methods=('POST',))
        self.api('manage', self.write_manage, methods=('POST',))

    async def start(self):
        self.background(self.service.loop())

    async def catalog(self, request):
        return {**self.service.evaluate(), 'states': self.runtime.states.list()}

    async def read_config(self, request):
        return self.service.config()

    async def write_config(self, request):
        return await self.call_tool('arrangement_config', await request.json())

    async def write_manage(self, request):
        return await self.call_tool('arrangement_manage', await request.json())

    async def configure(self, invocation, args):
        if args['action'] == 'get':
            return self.service.config()
        async with self.runtime.control.lock:
            return self.service.configure(args.get('definition', {}), args.get('expected_version'))

    async def manage(self, invocation, args):
        action, identifier = args['action'], args.get('id', '')
        if action == 'list':
            return self.service.evaluate()['items']
        if action == 'get':
            self.service.get(identifier)
            return next(item for item in self.service.evaluate()['items'] if item['id'] == identifier)
        if action == 'save':
            return self.service.save(identifier, args.get('definition', {}), args.get('expected_version'), args.get('bindings'))
        if action == 'delete':
            return self.service.delete(identifier, args.get('expected_version'))
        if action == 'status':
            return self.service.evaluate()
        if action == 'history':
            return self.service.history(identifier, args.get('limit', 50), args.get('before'))
        raise ValueError('操作无效')
