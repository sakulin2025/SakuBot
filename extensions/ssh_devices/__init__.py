import asyncio
import uuid

import asyncssh

from sakubot.plugin import Plugin
from sakubot.plugin_support import collection, field

from .client import SSHDevices, PluginError, error_message, seconds
from .mcp_sources import MCPSources, SECTION as MCP_SECTION


TRANSFER_SECTION = collection(
    'transfers', '文件传输', [], key='transfer_id', create=False, edit=False, remove=False,
    columns=[
        field('path', '远端路径'), field('device', '设备'),
        field('action', '方向', 'select', options=[
            {'value': 'upload', 'label': '上传'}, {'value': 'download', 'label': '下载'},
        ]),
        field('status', '状态', 'select', options=[
            {'value': 'queued', 'label': '排队中'}, {'value': 'connecting', 'label': '连接中'},
            {'value': 'running', 'label': '传输中'}, {'value': 'publishing', 'label': '生成附件'},
            {'value': 'cancelling', 'label': '正在取消'},
            {'value': 'completed', 'label': '已完成'}, {'value': 'failed', 'label': '失败'},
            {'value': 'timed_out', 'label': '超时'}, {'value': 'cancelled', 'label': '已取消'},
        ]),
        field('bytes', '已传字节'), field('total_bytes', '总字节'), field('progress', '进度'),
    ],
)


class Extension(Plugin):
    name = 'ssh_devices'

    def setup(self):
        self.client = SSHDevices(self.data_dir)
        self.mcp = MCPSources(self)
        self.publish_workspaces()
        for name, handler in (
            ('ssh_mcp', self.mcp_tool),
            ('ssh_public_key', self.public_key_tool),
            ('ssh_device', self.device_tool),
            ('ssh_file', self.file_tool),
        ):
            self.skill_function(handler, name=name, skill='ssh-device-manager', tool_exposure='deferred')
        devices = collection('devices', '设备', [
            field('name', '名称', required=True),
            field('description', '描述', 'text', required=True, placeholder='说明设备用途，例如实验室 Windows 主机'),
            field('address', '地址', required=True),
            field('username', '用户名', required=True),
            field('port', '端口', 'number', default=22, min=1, max=65535),
            field('file_timeout', '文件响应超时 · 秒', 'number', default=60, min=0, max=86400,
                  placeholder='传输等待单次响应的时限，0 表示不限'),
        ])
        self.management(
            'SSH 设备', [devices, TRANSFER_SECTION, MCP_SECTION, {'id': 'key', 'label': '公钥', 'kind': 'text'}],
            self.view, self.manage, group_id='network',
        )

    def publish_workspaces(self):
        entries = []
        for device in self.client.devices.values():
            identifier = device['id']
            if identifier in self.mcp.suspended:
                continue
            revision = self.client.revision(device)
            entries.append(dict(id=identifier, name=device['name'], description=device['description'],
                                kind='ssh', directory='~', shell='auto', revision=revision,
                                open_connection=lambda key=identifier, version=revision: self.client.lease_device(key, version)))
        self.manage_workspaces(entries)

    async def stop(self):
        await super().stop()
        if hasattr(self, "mcp"):
            await self.mcp.close()
        if hasattr(self, "client"):
            await self.client.terminate()

    def prompt_context(self, invocation):
        return ('访问设备优先复用已配置、可用且能完成任务的 MCP 管道。'
                '需要 Shell 时通过 workspace_list_sources 查找设备，然后用 workspace_switch 和 workspace_shell。'
                '远程文件操作使用同一 workspace_id 调用 ssh_file。')

    async def view(self):
        transfers = []
        for job in reversed(self.client.transfers.values()):
            row = job.snapshot()
            percent = row['percent']
            transfers.append({**row, 'progress': f'{percent:g}%' if percent is not None else None})
        key = self.client.public_key()
        return {'data': {
            'devices': [{'file_timeout': 60, **device} for device in self.client.devices.values()],
            'transfers': transfers,
            'mcp': self.mcp.view(),
            'key': key['public_key'] + '\n\n' + key['trust_command'],
        }}

    async def manage(self,data):
        section,key,value=data['section'],data.get('key',''),dict(data.get('value',{}))
        if section=='devices':
            return await self.mcp.device_action('remove' if data['action']=='remove' else 'update' if key else 'add',key,value)
        if section=='mcp':
            action=data['command'] if data['action']=='command' else 'remove' if data['action']=='remove' else 'update' if key else 'add'
            return await self.mcp.action(action, source_id=key, details=value)
        raise ValueError('操作无效')

    async def file_tool(self, invocation, workspace_id: str, action: str, path: str='.',
                        content: str='', target: str='', local_path: str='',
                        transfer_id: str='', wait_seconds: int=5):
        """通过 SFTP 操作工作空间源对应的远端文件。upload/download 每次传一个完整文件，后台自动分块。
        返回 workspace_id、transfer_id、status、bytes、total_bytes 和 percent。completed 时传输成功，下载附带 workspace_path 和 artifact。
        设备的文件响应超时限制单次 SFTP 响应等待，持续传输时可跨越该时限。上传失败或取消可能留下部分文件，先核实远端状态。

        Args:
            workspace_id(string): workspace_list_sources 返回的 SSH 工作空间 ID，查询进度时使用传输结果里的同一 ID。
            action(string): list/stat/read/write/mkdir/rename/remove/upload/download/transfer_status/transfer_cancel。
            path(string): 远端路径，相对路径基于远端账号的 SFTP 默认目录。
            content(string): write 的完整文本。
            target(string): rename 的目标路径。
            local_path(string): upload 的本地共享工作空间相对文件路径。
            transfer_id(string): transfer_status 与 transfer_cancel 必填，使用启动结果里的 ID。
            wait_seconds(integer): 传输动作本次最多等待 0–30 秒，默认 5 秒，0 立即返回。
        """
        if action in ('transfer_status', 'transfer_cancel'):
            job = self.client.transfer(workspace_id, transfer_id)
            wait_seconds = seconds(wait_seconds, 30)
            if action == 'transfer_cancel':
                job.cancel()
            return await self.wait_transfer(job, wait_seconds)
        source = self.runtime.workspaces.resolve(workspace_id, invocation, owner=self.id)
        device_id = source.id.split(':', 1)[1]
        if action in ('upload', 'download'):
            wait_seconds = seconds(wait_seconds, 30)
            if action == 'upload':
                local = self.workspace.path(local_path, allow_root=False)
                job = self.client.start_transfer(workspace_id, device_id, action, path, local)
            else:
                folder = self.workspace.path('artifacts/ssh')
                folder.mkdir(parents=True, exist_ok=True)
                local = folder / uuid.uuid4().hex
                name = path.replace('\\', '/').rsplit('/', 1)[-1] or 'download'

                def publish():
                    return {
                        'artifact': self.artifact(local, name),
                        'workspace_path': local.relative_to(self.workspace.root).as_posix(),
                    }

                job = self.client.start_transfer(workspace_id, device_id, action, path, local, publish)
            return await self.wait_transfer(job, wait_seconds)
        return await self.result(self.client.files(workspace_id, device_id, action, path, content, target))

    @staticmethod
    async def wait_transfer(job, wait_seconds):
        if wait_seconds and not job.task.done():
            await asyncio.wait({job.task}, timeout=wait_seconds)
        return job.snapshot()

    async def result(self, operation):
        try:
            return await operation
        except (PluginError, asyncssh.Error, OSError, ValueError, TypeError) as exc:
            raise RuntimeError(error_message(exc)) from None

    async def public_key_tool(self) :
        """用户获取插件自动生成、持久保存的 SSH 公钥和信任命令。用户索要公钥后给出公钥，再收集设备名字、描述、地址、用户名；不要主动问端口，未说明时使用22。由用户在目标设备添加公钥，AI 用 ssh_device 保存信息，无需插件页面配置。不索要私钥或密码。"""
        return self.client.public_key()

    async def device_tool(self, action: str='list', device: str='', details: dict=None) :
        """用户记录和管理通用 SSH 设备。设备名字、描述、地址、用户名由用户提供，端口默认22，不主动追问；用户明确说明非默认端口时保存。添加设备只保存记录，不代表连接成功。更新或移除设备会关闭受影响的连接。先用设备列表中的实际 ID 或唯一名字，不猜目标。配置全部通过本工具完成。

            Args:
                action(string): list/get/add/update/remove。
                device(string): get/update/remove 的设备 ID 或唯一名字；list/add 留空。
                details(object): add 提供 name、description、address、username，可选 port（默认22）和 file_timeout（默认60秒，0不限）；update 只提供要修改的字段，其他动作传空对象。
            """
        return await self.result(self.mcp.device_action(action, device, details))

    async def mcp_tool(self, action: str='list', source_id: str='', device: str='', details: dict=None):
        """优先查询、复用已配置且可用的 MCP 管道；能力足够时用 mcp_tools(action="load",server_id=source_id) 加载并直接调用。仅在无适用 MCP、连接不可用或能力不足时再通过框架工作空间执行 Shell。管理通过 SSH 认证访问远端 stdio 进程或 HTTP(S) 服务的 MCP 声明，不需要手填框架 MCP 页面。复用 ssh_device 中实际设备 ID；新建不自动安装远端软件，也不索要私钥。首次公钥信任沿用 SSH 设备流程。

        HTTP 模式连接预先运行的 Streamable HTTP 服务，url 包含完整端点路径，例如 http://127.0.0.1:8765/mcp。
        回环地址与 localhost 从 SSH 服务端所在网络环境访问。Windows HTTP 模式不启动 PowerShell，不使用 stdio 的启动字段。
        SSH 服务须允许 TCP 转发；HTTP 认证配置在 headers_json，转发失败及 HTTP/TLS 错误查看 hint。

        Args:
            action: list/get/add/update/remove/connect/disconnect/reconnect。
            source_id: 已有连接的本地 ID、唯一名称或完整 ssh_devices:ID；list/add 留空。返回 source_id 用于框架 mcp_tools。
            device: add 的实际设备 ID 或唯一名称；list 可按设备筛选；update 可更换设备。
            details: add/update 配置。name 必填；mode 为 stdio（默认）或 streamable-http；stdio 填 command（远端可执行命令）、args_json（JSON 字符串数组），可选 cwd/env_json/platform(auto/posix/windows)；HTTP 填 url、可选 headers_json。enabled 默认 false，请求立即连接时设 true。allowed_agents/tools 接受逐行字符串或字符串数组（如 ["*"]），* 表示全部；connect_timeout/call_timeout/refresh_interval 为 1～86400 的数值秒数，不能传字符串或布尔值。空密钥字段保留，{} 字符串清空。查询返回 ready、tool_count、phase/progress、deadline_at、next_retry_at、stderr_tail（最近200行）、exit_code 和 hint；连接中先看阶段和截止时间，不把 tool_count=0 当成就绪。Windows Session 0 错误应按 hint 使用交互桌面 daemon；Cua Driver 使用 mcp --socket 连接同用户 named pipe，不要反复裸启动。macOS 首次 TCC 授权归属实际 CuaDriver app/daemon，需在桌面完成。Windows 使用 node.exe/python.exe 等解释器和脚本参数，避免 cmd/ps1 包装器。
        """
        return await self.result(self.mcp.action(action, source_id, device, details))
