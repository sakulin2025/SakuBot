import asyncio

from fastapi.responses import FileResponse

from sakubot.plugin import Plugin, ToolDisplay, object_schema, text


class Extension(Plugin):
    
    
    name = 'workspace'

    def setup(self):
        wait_seconds = {'type': 'integer', 'minimum': 0, 'maximum': 30, 'default': 10, 'description': '本次等待秒数，默认10，最大30；0立即返回，超出等待时间任务仍继续运行'}
        self.skill_handler('workspace_list_sources', '列出可用的 Shell 工作空间和本轮当前目标。返回各目标的实际 ID、默认目录、Shell 类型和最近状态。',
            object_schema(), self.list_sources, skill='files', tool_exposure='core', display=ToolDisplay('获取工作空间列表'))
        workspace_id = {**text('workspace_list_sources 返回的工作空间 ID，local 表示本地容器'), 'minLength': 1}
        self.skill_handler('workspace_switch', '切换本次 Agent 运行的默认 Shell 工作空间。先查 workspace_list_sources，再传实际 ID。切回容器使用 local。',
            object_schema({'workspace_id': workspace_id}, ('workspace_id',)), self.switch, skill='files', tool_exposure='core',
            display=ToolDisplay('切换工作空间', matched=lambda args, target: f"将工作空间切换到「{target['name']}」" if target else None))
        self.skill_handler('workspace_shell', '在当前工作空间执行命令，也可用 workspace_id 指定本次目标。新一轮默认本地容器，远程先查询目标及 Shell 类型。必填 command 和一句话 description。cwd 是工作空间内的相对初始目录，每次命令使用独立进程。wait_seconds 默认10、最多30，0立即后台；到期返回原任务 id。timeout 是总运行上限，默认3600秒、最长7天。后台任务默认完成时唤醒主 Agent，notify=false 可关闭。远端 remote_state=unknown 时先核实执行结果。',
            object_schema({'command': {**text('目标 Shell 的完整命令'), 'minLength': 1}, 'description': {**text('用途：用一句话说明本次执行要完成什么'), 'minLength': 1, 'maxLength': 1000, 'pattern': '^[^\\r\\n]+$'},
                'workspace_id': workspace_id, 'cwd': text('相对工作空间的初始目录，默认根目录'), 'timeout': {'type': 'integer', 'minimum': 1, 'maximum': 604800, 'default': 3600, 'description': '命令总超时秒数，默认3600，最大604800'},
                'wait_seconds': wait_seconds, 'notify': {'type': 'boolean', 'default': True, 'description': '转后台后结束是否唤醒主 Agent'}}, ('command', 'description')),
            self.shell, skill='files', tool_exposure='core',
            display=ToolDisplay('执行 Shell 命令', matched=lambda args, _: args.get('description')))
        self.skill_handler('workspace_shell_wait', '等待已有 Shell 任务并返回状态、合并输出和退出码。必填 message 是要对主人说的进度消息；调用时先按 message_send 相同配置和路由提交到主会话，再等待。wait_seconds 默认10、最大30，0只读取；仍运行返回 running 和原 id。不要为等待重复启动命令，不重复发送 message。',
            object_schema({'id': {**text('workspace_shell 返回的任务 id'), 'minLength': 1}, 'message': {**text('向主人说明当前进度及等待原因，直接发送到主会话'), 'minLength': 1, 'maxLength': 20000}, 'wait_seconds': wait_seconds}, ('id', 'message')),
            self.shell_wait, audience='main', skill='files', tool_exposure='core', display=ToolDisplay('等待 Shell 任务'))
        self.skill_handler('workspace_shell_list', '列出有权查看的 Shell 任务及其工作空间、用途、状态、命令和时间。最近任务在前。', {'type': 'object', 'properties': {}, 'required': [], 'additionalProperties': False}, self.shell_list, skill='files', tool_exposure='core', display=ToolDisplay('查看 Shell 任务'))
        self.skill_handler('workspace_shell_stop', '停止指定后台 Shell 任务，返回状态和已有输出。远程任务 remote_state=unknown 表示服务端退出尚未确认。',
            {'type': 'object', 'properties': {'id': {'type': 'string', 'description': '后台任务 id'}}, 'required': ['id'], 'additionalProperties': False}, self.shell_stop, skill='files', tool_exposure='core', display=ToolDisplay('停止 Shell 任务'))
        self.skill_handler('workspace_publish', '将本地共享工作空间文件发布为框架附件；主 Agent 可直接向主对话发送图片、视频、语音或文件，网页始终同步，其他源按能力接收。协作 Agent 只返回附件信息供主 Agent 处理。path 为工作空间相对路径；kind=auto 按扩展名识别。URL 7天有效，源文件不删除。', {'type': 'object', 'properties': {'path': {'type': 'string', 'description': '工作空间相对文件路径'}, 'kind': {'type': 'string', 'enum': ['auto', 'image', 'video', 'audio', 'file'], 'description': '消息内容类型；auto 按文件扩展名识别'}, 'name': {'type': 'string', 'description': '可选显示文件名'}, 'send': {'type': 'boolean', 'default': True, 'description': '是否将附件作为主对话消息提交；false 只发布并返回附件信息'}}, 'required': ['path'], 'additionalProperties': False},self.publish_file, skill='files', tool_exposure='core')
        handlers = {'workspace_list': ('获取工作目录列表', self.workspace.list, {'path': text('相对目录，默认根目录'), 'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 200}, 'query': text()}, (), '分页浏览本地共享工作空间。顶层 path 和 version 对应当前列出的目录；items 中每项的 version 对应该子文件或子目录。移动、删除当前目录使用顶层 version，无需列出父目录。目录条目变化后需重新获取版本。'),
            'workspace_read': ('读取工作空间文件', self.workspace.read, {'path': text(), 'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500}}, ('path',), '按行读取本地共享文本文件，content 为原文，numbered_content 带从1开始的行号。局部修改使用 edit 或 patch，不要求 version 相同。二进制文件只返回属性。'),
            'workspace_write': ('写入工作空间文件', self.workspace.write, {'path': text(), 'content': text('完整正文'), 'version': text('可选读取版本；新文件省略'), 'base_content': text('可选读取时的完整原文；提供时按内容而非版本判断覆盖冲突')}, ('path', 'content'), '原子写入本地完整文本。新文件无需 version；覆盖现有文件可提供 base_content 进行正文比较，或提供 version。局部修改优先使用 edit/patch，避免整文件覆盖。'),
            'workspace_edit': ('编辑工作空间文件', self.workspace.edit, {'path': text(), 'old': text('唯一匹配的原文，包含必要上下文，不带行号前缀'), 'new': text('替换正文'), 'version': text('可选，仅用于报告是否已基于新版本修改')}, ('path', 'old', 'new'), '在本地按唯一原文匹配替换，不以旧 version 拦截。文件其他位置变化不影响修改；原文变化或多处匹配则冲突。插入时把相邻原文包含在 old/new 中。'),
            'workspace_patch': ('应用文件补丁', self.workspace.patch, {'path': text(), 'version': text('可选，仅报告版本漂移'), 'hunks': {'type': 'array', 'minItems': 1, 'maxItems': 100, 'items': object_schema({'start_line': {'type': 'integer', 'minimum': 1, 'description': '读取时的起始行号，漂移后按 old 唯一匹配重新定位'}, 'old': text('含上下文的非空原文，不带行号前缀'), 'new': text('替换正文，空字符串表示删除')}, ('start_line', 'old', 'new'))}}, ('path', 'hunks'), '在本地按带行号的修改块应用补丁。所有 old 块相对于同一份读取原文，行号只是定位提示；其他位置改动导致行号漂移仍可唯一匹配。全部块验证通过后一次写入，保留其他修改。原文不存在、多处匹配或修改块重叠会拒绝整个补丁。插入使用相邻原文作锚点。'),
            'workspace_mkdir': ('创建目录', self.workspace.mkdir, {'path': text()}, ('path',), '在本地共享工作空间创建目录，返回创建时的 version。随后新增、删除或重命名目录内条目会使目录版本失效；移动或删除前可调用 workspace_list(path=该目录) 取得顶层 version。'),
            'workspace_move': ('移动工作空间文件', self.workspace.move, {'path': text(), 'destination': text(), 'version': text()}, ('path', 'destination', 'version'), '移动或重命名本地文件、目录，不覆盖现有目标。文件使用读取或列表项中的 version；目录可调用 workspace_list(path=该目录) 使用顶层 version。版本冲突时重新读取或列出。'),
            'workspace_remove': ('删除工作空间文件', self.workspace.remove, {'path': text(), 'version': text(), 'recursive': {'type': 'boolean'}}, ('path', 'version'), '删除本地指定文件或目录；默认只删除空目录，recursive=true 可递归删除目录。文件使用读取或列表项 version，目录使用 workspace_list(path=该目录) 返回的顶层 version；冲突时重新获取。不会因 Agent 重置自动删除文件。')}
        for name, (label, method, schema, required, description) in handlers.items():
            async def handler(invocation, args, method=method):
                # Calls are bounded and synchronous; the shared lock protects versions and mutation.
                return method(**args)
            self.skill_handler(name, description, object_schema(schema, required), handler, skill='files', tool_exposure='core', display=ToolDisplay(label))
        self.api('sources', self.sources)
        self.api('files', self.files)
        self.api('file', self.document)
        self.api('file', self.write, methods=('POST',))
        self.api('mkdir', self.mkdir, methods=('POST',))
        self.api('move', self.move, methods=('POST',))
        self.api('remove', self.remove, methods=('POST',))
        self.api('upload', self.upload, methods=('PUT',))
        self.api('download', self.download)

    async def publish_file(self, invocation, args) :
        artifact=self.artifact(self.workspace.path(args['path'],allow_root=False),args.get('name') or None)
        kind=args.get('kind','auto')
        if kind=='auto':
            media=artifact['mime'].split('/')[0]
            kind=media if media in ('image','video','audio') else 'file'
        sent=bool(args.get('send',True) and self.runtime.tool_access.allowed(invocation, 'main', execute=True))
        if sent:
            await self.respond_main([{'type':kind,**artifact}],invocation=invocation)
        return {**artifact,'kind':kind,'sent':sent}

    async def sources(self, request):
        return self.runtime.workspaces.listing()

    async def list_sources(self, invocation, args):
        return self.runtime.workspaces.listing(invocation)

    async def switch(self, invocation, args):
        catalog = self.runtime.workspaces
        source = catalog.resolve(args['workspace_id'], invocation)
        self.tool_matched(invocation, 'workspace_switch', {'id': source.id, 'name': source.name})
        return catalog.switch(invocation, source)

    async def shell(self, invocation, args):
        options = dict(args)
        notify = options.pop('notify', True)
        catalog = self.runtime.workspaces
        source = catalog.effective(invocation, options.pop('workspace_id', None))
        completion = {'agent_id': invocation.agent_id, 'actor': invocation.actor, 'run_id': invocation.run_id} if notify else None
        return await self.workspace.shell_runner.submit(**options, _completion=completion,
                                                        _source=source, _observe=catalog.observe)

    async def shell_wait(self, invocation, args):
        runner = self.workspace.shell_runner
        # Reject invalid requests before submitting an irreversible message.
        self.check_job_access(invocation, await runner.job(args['id']))
        runner.validate_wait(args.get('wait_seconds', 10))
        if not args['message'].strip():
            raise ValueError('message 不能为空')
        response_id = await self.respond_main(args['message'], invocation=invocation, send_to_source=True)
        result = await runner.job(args['id'], args.get('wait_seconds', 10))
        return {**result, 'submitted': True, 'response_id': response_id}

    async def start(self):
        self.background(self.completion_loop())

    async def completion_loop(self):
        while True:
            for job in self.workspace.shell_runner.pending_notifications():
                origin = job["completion"]
                status = {
                    'completed': '已完成', 'failed': '失败', 'timed_out': '超时',
                    'cancelled': '已停止', 'interrupted': '已中断',
                }.get(job['status'], '已结束')
                details = [
                    {'key': 'task_status', 'label': '任务状态', 'value': status},
                    {'key': 'workspace', 'label': '工作空间', 'value': job['workspace_name']},
                ]
                if job.get('description'):
                    details.insert(0, {'key': 'task_description', 'label': '任务用途', 'value': job['description'][:200]})
                try:
                    await self.emit('wake', '后台 Shell 任务已结束。用 wake_event_info 确认任务，再检查结果并向主人汇报。',
                        merge='correlated', group=origin.get('run_id') or job['id'], insertion='boundary',
                        target='main', actor=origin.get('actor', ''), priority=40, uid='shell-result:' + job['id'],
                        message_tail=[{'name': 'source', 'source': self.id, 'fields': details}],
                        meta={'shell_job_id': job['id'], 'origin_agent': origin.get('agent_id', 'main'),
                              'origin_run': origin.get('run_id', ''), 'result_is_data': True})
                    self.workspace.shell_runner.mark_notified(job["id"])
                except Exception as exc:
                    self.runtime.store.log("error", self.id, "shell.notification.failed", data={"job_id": job["id"], "error": type(exc).__name__})
            await asyncio.sleep(1)

    def check_job_access(self, invocation, job):
        owner = job.get('workspace_owner', 'workspace')
        if owner != 'workspace' and owner not in self.runtime.registry.authorized_plugin_ids(invocation):
            raise ValueError('后台任务不存在或当前调用不可见')

    async def shell_list(self, invocation, args):
        owners = self.runtime.registry.authorized_plugin_ids(invocation)
        return {'items': [job for job in self.workspace.shell_runner.list_jobs()
                          if job['workspace_owner'] == 'workspace' or job['workspace_owner'] in owners]}

    async def shell_stop(self, invocation, args):
        runner = self.workspace.shell_runner
        self.check_job_access(invocation, await runner.job(args['id']))
        return await runner.cancel_job(**args)

    async def stop(self):
        await super().stop()
        await self.workspace.shell_runner.stop()

    async def files(self, request):
        q = request.query_params
        return self.workspace.list(q.get('path', ''), int(q.get('offset', 0)), int(q.get('limit', 100)), q.get('query', ''))

    async def document(self, request):
        params = request.query_params
        return self.workspace.document(params.get('path', ''), include_content=params.get('metadata_only') != 'true')

    async def write(self, request):
        return self.workspace.write(**await request.json())

    async def mkdir(self, request):
        return self.workspace.mkdir(**await request.json())

    async def move(self, request):
        return self.workspace.move(**await request.json())

    async def remove(self, request):
        return self.workspace.remove(**await request.json())

    async def upload(self, request):
        params = request.query_params
        return await self.workspace.write_stream(params.get('path', ''), request.stream(), params.get('version', ''))

    async def download(self, request):
        path = self.workspace.path(request.query_params.get('path', ''), allow_root=False)
        if not path.is_file():
            raise ValueError('文件不存在')
        return FileResponse(path, media_type='application/octet-stream', filename=path.name)
