"""Opt-in main-Agent interface to the core administration service."""



from sakubot.plugin import Plugin, object_schema, text


class Extension(Plugin):
    
    
    name = 'system_control'

    def setup(self):
        self.api('status', self.status)
        self.api('operations', self.operate, methods=('POST',))
        self.skill_handler('system_status','查看框架、插件、主智能体、重启支持和管理操作的状态；配置密钥被隐藏。',{'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False},self.status_tool,audience='main', skill='system-control', tool_exposure='internal')
        self.skill_handler('system_plugins','create 从源码目录编译创建插件，默认启用并自动开启开发状态、绑定目录。扫描发现插件（不会自动执行）、查询状态，或启用、停用、重载、删除、导入与导出插件。开发状态先 dev_enable，再 dev_bind 绑定目录，显式 dev_apply 才替换。退出须确认并指定 clear_data。dev_enable、dev_bind、dev_unbind 和本地插件 dev_exit 立即生效；其余变更在本轮结束后排队执行。',
            {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['list', 'scan', 'enable', 'disable', 'reload', 'delete', 'create', 'import', 'export', 'dev_status','dev_enable','dev_bind','dev_unbind','dev_apply','dev_exit','marketplace_candidates','convert_marketplace','marketplace_update'], 'description':'插件管理动作'},
             'id': text('插件 ID'), 'source_id': text('市场源 ID'), 'package_id': text('含发布者的完整包 ID'),
             'enabled': {'type':'boolean','description':'仅 create 可用，默认 true；false 初始禁用，仍开启开发状态并绑定源码'},
             'enter_development': {'type':'boolean','description':'普通插件转换时必填，已开发时省略'},
             'clear_data': {'type':'boolean','description':'退出时必填，是否清除市场插件配置和数据'},
             'path': {'type': 'string', 'description': '导入 ZIP 路径或 /share、/data/workspace 下的插件源码目录'}, 'force': {'type': 'boolean', 'description': '仅在已明确允许中断运行任务时为true；不能当作绕过业务校验的通用开关'}, 'purge': {'type': 'boolean', 'description': '删除时是否同时删除插件配置与业务数据，默认false'}, 'confirm': {'type': 'boolean', 'description': '仅在用户已明确确认本次删除或危险操作时为true'}, 'include_data': {'type': 'boolean', 'description': '导入/导出时是否包含配置和业务数据，默认false'}}, 'required': ['action'], 'additionalProperties': False},self.plugins_tool,audience='main', skill='system-control', tool_exposure='internal')
        self.skill_handler('system_config','读取或排队更新框架运行配置。使用框架 Settings 字段，模型和供应商配置在此统一管理；不会重启所有插件，正在运行的请求保留启动时模型配置。更新在本轮结束后应用。不要输出密钥。',
            {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['read', 'patch'], 'description': '本工具要执行的动作；仅接受枚举列出的操作'}, 'values': {'type': 'object', 'additionalProperties': True, 'description': '框架配置补丁，严格按 Settings 模型字段；密钥只用于设置，不应对外报告'}}, 'required': ['action'], 'additionalProperties': False},self.config_tool,audience='main', skill='system-control', tool_exposure='internal')
        self.skill_handler('system_operations','查询或取消持久化的系统管理操作。取消仅对未执行的操作有效。本轮提交的操作要等本轮结束才执行，不要循环查询等待。',
            {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['list', 'get', 'cancel'], 'description': '本工具要执行的动作；仅接受枚举列出的操作'}, 'id': {'type': 'string', 'description': '持久系统操作 ID，使用提交操作返回的 operation_id'}}, 'required': ['action'], 'additionalProperties': False},self.operations_tool,audience='main', skill='system-control', tool_exposure='internal')
        self.skill_handler('system_restart','安排本轮结束后重启 SakuBot 工作进程。若要由宿主机重启 Docker 容器且需要续办，先调用 system_startup_wake 的 schedule，确认预约成功后再重启容器。内部重启提供 resume 则重启后提交一次全新的主智能体唤醒，结合 progress 继续目标；不会恢复旧工具调用。不要在同一轮等待重启结果。续办唤醒恢复提交时的主会话源。send_result_to_source 默认继承当前轮，网页始终可见。',
            {'type': 'object', 'properties': {'reason': {'type': 'string', 'description': '本次受监督重启的原因'}, 'progress': {'type': 'string', 'description': '已完成动作、结果未知的动作、待处理事项'}, 'resume': {'type': 'string', 'description': '重启后继续的明确目标；留空不唤醒'}, 'send_result_to_source': {'type': 'boolean', 'description': '是否把本次唤醒结果或通知投递到当前主会话源；网页始终同步'}}, 'required': ['reason'], 'additionalProperties': False},self.restart_tool,audience='main', skill='system-control', tool_exposure='internal')

        self.skill_handler('system_startup_wake',
            '持久预约下一次 SakuBot 启动后唤醒主智能体一次。此工具只预约。'
            '如果任务需要在 Docker、Compose 或宿主机重启后继续，先调用本工具 action=schedule，'
            '填写 prompt，确认预约成功并记住预约 ID，然后才执行宿主机上的重启命令。'
            '预约保存当前主会话源及投递开关，恢复唤醒时同步两者。status 查看预约，cancel 取消尚未投递的预约。已有预约时不要重复提交。'
            '恢复唤醒时先核实实际状态，勿为同一次重启重复预约或重复执行结果未知的命令。',
            object_schema({
                'action': {'type': 'string', 'enum': ['schedule', 'status', 'cancel']},
                'prompt': {'type': 'string', 'minLength': 1, 'maxLength': 20000,
                           'description': 'schedule 时填写启动后应检查或继续的任务，可包括已完成进度'},
                'send_result_to_source': {'type': 'boolean', 'description': '唤醒结果是否投递主会话源，默认继承当前轮'},
            }, ('action',)), self.startup_wake_tool, audience='main', skill='system-control', tool_exposure='internal')

    @property
    def control_service(self):
        return self.runtime.control

    async def status(self, request):
        return self.control_service.status()

    async def status_tool(self, inv, args) :
        return self.control_service.status()

    async def operate(self, request):
        data=await request.json()
        return self.control_service.submit(data.get('action'),data.get('payload',{}))

    async def plugins_tool(self, inv, args) :
        action=args['action']
        if action=='list': return self.runtime.registry.installed_catalog()
        if action=='scan': return self.control_service.plugins.scan()
        if action in ('dev_status', 'marketplace_candidates'):
            from sakubot.control.development import status, candidates
            query = status if action == 'dev_status' else candidates
            return await query(self.runtime, args.get('id',''))
        allowed={'enable':('id','force'),'disable':('id','force'),'reload':('id','force'),'delete':('id','purge','confirm','force'),'create':('path','enabled'),'import':('path','include_data'),'export':('id','include_data'),'dev_enable':('id',),'dev_bind':('id','path'),
                 'dev_unbind':('id',),'dev_apply':('id',),'dev_exit':('id','confirm','clear_data'),
                 'marketplace_update':('id',),'convert_marketplace':('id','source_id','package_id','enter_development')}[action]
        payload={key:value for key,value in args.items() if key in allowed}
        if action in ('enable','disable'):
            payload['enabled']=action=='enable'
            action='toggle'
        from sakubot.control.development import is_immediate
        if is_immediate(self.runtime, action, payload):
            return await self.control_service.development_change(action, payload, invocation=inv)
        return self.control_service.submit('plugin.'+action,payload,invocation=inv)

    async def config_tool(self, inv, args) :
        if args['action']=='read': return self.runtime.config.public()
        return self.control_service.submit('config.patch',args.get('values',{}),invocation=inv)

    async def operations_tool(self,inv,args) :
        service=self.control_service.operations
        if args['action']=='list': return service.list()
        if args['action']=='cancel': return service.cancel(args['id'])
        return service.get(args['id'])

    async def restart_tool(self,inv,args) :
        return self.control_service.submit('system.restart',args,invocation=inv)

    async def startup_wake_tool(self, inv, args):
        self.runtime.tool_access.require_main(inv)
        startup_wake = self.control_service.startup_wake
        if args['action'] == 'status':
            return startup_wake.status()
        if args['action'] == 'cancel':
            return startup_wake.cancel()
        return startup_wake.schedule(args.get('prompt', ''),
            send_result_to_source=args.get('send_result_to_source', inv.send_result_to_source))
