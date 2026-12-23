"""SSH device authentication and plugin-owned SFTP operations."""
import asyncio
import contextlib
import hashlib
import json
import os
import ntpath
import posixpath
import shlex
import stat
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import asyncssh


TRANSFER_BLOCK_SIZE = 64 * 1024


class PluginError(ValueError):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def read_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise PluginError(f"无法读取 {path.name}，请恢复该数据文件；不会自动清空已有记录。") from None


def write_json(path, value):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(temporary, path)


def seconds(value, maximum=86400):
    if isinstance(value, bool):
        raise PluginError("超时必须是秒数，0 表示不限制。")
    try:
        parsed = int(value)
    except (ValueError, TypeError, OverflowError):
        raise PluginError("超时必须是秒数，0 表示不限制。") from None
    if parsed < 0 or parsed > maximum or parsed != float(value):
        raise PluginError(f"超时必须为 0 到 {maximum} 之间的整数秒。")
    return parsed


def error_message(exc):
    if isinstance(exc, PluginError):
        return str(exc)
    if isinstance(exc, asyncssh.HostKeyNotVerifiable):
        return '设备身份与之前保存的公钥不一致，已拒绝连接。请先核对设备地址和身份。'
    if isinstance(exc, asyncssh.PermissionDenied):
        return 'SSH 登录失败。请核对该设备的用户名，并让用户为这个账号添加插件公钥。'
    if isinstance(exc, asyncssh.SFTPBadMessage):
        return 'SFTP 收到了无效的协议消息；不能仅据此断定子系统未启用。请检查服务端 SFTP 配置或启动输出。终端仍可单独使用，不要自动修改 SSH 服务配置或重放文件写操作。'
    if isinstance(exc, asyncio.TimeoutError):
        return 'SSH 操作超时；操作可能已执行，请先检查结果，不要自动重试。'
    return f'SSH 操作失败（{type(exc).__name__}），请检查设备地址、网络、SSH 服务或文件权限。'


class FirstConnection(asyncssh.SSHClient):
    def validate_host_public_key(self, host, addr, port, key):
        return True


@dataclass
class FileTransfer:
    id: str
    workspace_id: str
    device: str
    action: str
    path: str
    stall_timeout: int
    status: str = "queued"
    bytes_done: int = 0
    total_bytes: int | None = None
    error: str = ""
    result: dict = field(default_factory=dict)
    task: asyncio.Task | None = None

    def snapshot(self):
        status = self.status
        if self.task.cancelled():
            status = "cancelled"
        elif not self.task.done() and self.task.cancelling():
            status = "cancelling"
        percent = None
        if status == "completed":
            percent = 100
        elif self.total_bytes is not None:
            percent = min(99.9, round(self.bytes_done * 100 / self.total_bytes, 1)) if self.total_bytes else 0
        return {
            "transfer_id": self.id, "workspace_id": self.workspace_id, "device": self.device,
            "action": self.action, "path": self.path, "status": status,
            "bytes": self.bytes_done, "total_bytes": self.total_bytes, "percent": percent,
            "stall_timeout": self.stall_timeout, "error": self.error, **self.result,
        }

    def cancel(self):
        if not self.task.done() and not self.task.cancelling():
            self.task.cancel()


class SSHDevices:
    OUTPUT_LIMIT = 16000

    def __init__(self, data_dir):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.data_dir.chmod(0o700)
        self.state_path = self.data_dir / "state.json"
        self.pins_path = self.data_dir / "host_keys.json"
        self.state = read_json(self.state_path, {"devices": {}})
        self.pins = read_json(self.pins_path, {})
        if (not isinstance(self.state, dict) or not isinstance(self.state.get("devices"), dict)
                or not isinstance(self.pins, dict)):
            raise PluginError("SSH 数据文件格式不正确，请恢复备份。")
        self.devices = self.state["devices"]
        self.file_tasks = {}
        self.transfers = {}
        self.pin_locks = {}
        self.key = self.load_key()

    def save(self):
        write_json(self.state_path, self.state)

    def load_key(self):
        path = self.data_dir / "id_ed25519"
        if path.exists():
            try:
                key = asyncssh.read_private_key(path)
                path.chmod(0o600)
                return key
            except (asyncssh.KeyImportError, OSError, ValueError):
                raise PluginError("插件私钥文件无法读取，请恢复 id_ed25519；不会自动替换已有密钥。") from None
        key = asyncssh.generate_private_key("ssh-ed25519")
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return self.load_key()
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(key.export_private_key())
        return key

    def public_key(self):
        public = self.key.export_public_key().decode().strip()
        quoted = shlex.quote(public)
        command = ('mkdir -p "$HOME/.ssh" && chmod 700 "$HOME/.ssh" && '
                   'touch "$HOME/.ssh/authorized_keys" && chmod 600 "$HOME/.ssh/authorized_keys" && '
                   '(grep -qxF -- ' + quoted + ' "$HOME/.ssh/authorized_keys" || '
                   "printf '\\n%s\\n' " + quoted + ' >> "$HOME/.ssh/authorized_keys")')
        return {"public_key": public, "fingerprint": self.key.get_fingerprint(), "trust_command": command,
                "next": "给用户公钥和可选信任命令，再收集设备名字、描述、地址和用户名；不要主动询问端口，未提供时使用22。"}

    @staticmethod
    def find(records, reference, label, field_name):
        if not isinstance(reference, str):
            raise PluginError(f"请使用{label} ID 或名字。")
        if reference in records:
            return records[reference]
        matches = [item for item in records.values() if item[field_name].casefold() == reference.strip().casefold()]
        if len(matches) == 1:
            return matches[0]
        raise PluginError(f"{label}不存在或名称不唯一，请先列出记录并使用对应 ID。")

    def device(self, reference):
        return self.find(self.devices, reference, "设备", "name")

    async def device_action(self, action, reference="", details=None):
        details = {} if details is None else details
        if not isinstance(details, dict):
            raise PluginError("details 必须是包含设备字段的对象。")
        if action == "list":
            return {"devices": list(self.devices.values())}
        if action == "get":
            return dict(self.device(reference))
        if action == "remove":
            record = self.device(reference)
            self.devices.pop(record["id"])
            try:
                self.save()
            except BaseException:
                self.devices[record["id"]] = record
                raise
            await self.cancel_files({record["id"]})
            return {"removed": record["id"], "name": record["name"]}
        if action not in ("add", "update"):
            raise PluginError("设备 action 只能是 list/get/add/update/remove。")
        allowed = {"name", "description", "address", "username", "port", "file_timeout"}
        if set(details) - allowed:
            raise PluginError("设备字段只支持 name、description、address、username、port、file_timeout。")
        old = dict(self.device(reference)) if action == "update" else None
        record = {**(old or {"id": uuid.uuid4().hex[:12], "port": 22, "created_at": timestamp()}), **details}
        for name in ("name", "description", "address", "username"):
            value = record.get(name)
            if not isinstance(value, str) or not value.strip() or "\x00" in value:
                raise PluginError(f"请提供设备的 {name}；端口未说明时直接使用22。")
            record[name] = value.strip()
        if any(d["id"] != record["id"] and d["name"].casefold() == record["name"].casefold() for d in self.devices.values()):
            raise PluginError("设备名字已存在，请使用 update 修改原设备，或选择另一个名字。")
        port = seconds(record.get("port", 22), 65535)
        if not port:
            raise PluginError("端口必须在 1 到 65535 之间。")
        record.update(port=port, file_timeout=seconds(record.get("file_timeout", 60)), updated_at=timestamp())
        self.devices[record["id"]] = record
        try:
            self.save()
        except BaseException:
            if old:
                self.devices[record["id"]] = old
            else:
                self.devices.pop(record["id"], None)
            raise
        if old and self.revision(old) != self.revision(record):
            await self.cancel_files({record["id"]})
        return {"saved": True, "device": dict(record), "connected": False}

    @staticmethod
    def revision(device):
        values = [device["address"], device["port"], device["username"]]
        return hashlib.sha256(json.dumps(values).encode()).hexdigest()

    @staticmethod
    async def close_connection(ssh):
        ssh.close()
        with contextlib.suppress(asyncssh.Error, OSError, TimeoutError):
            await asyncio.wait_for(ssh.wait_closed(), 5)

    async def terminate(self):
        await self.cancel_files()

    async def handshake(self, device, pinned):
        return await asyncssh.connect(
            device["address"], port=device["port"], username=device["username"],
            client_keys=[self.key], agent_path=None, password_auth=False, kbdint_auth=False,
            known_hosts=([asyncssh.import_public_key(pinned)], [], []) if pinned else b"",
            client_factory=asyncssh.SSHClient if pinned else FirstConnection,
            connect_timeout=10, keepalive_interval=30, keepalive_count_max=3)

    async def open_device(self, reference, *, revision=None):
        """Authenticate a device without creating an interactive terminal/session record."""
        device = dict(self.device(reference))
        target = json.dumps([device['address'], device['port']])
        signature = self.revision(device)
        if revision is not None and signature != revision:
            raise PluginError("设备配置已更新，请重新选择工作空间。")
        ssh = None
        try:
            if target not in self.pins:
                async with self.pin_locks.setdefault(target, asyncio.Lock()):
                    if target not in self.pins:
                        ssh = await self.handshake(device, None)
                        self.pins[target] = ssh.get_server_host_key().export_public_key().decode().strip()
                        try:
                            write_json(self.pins_path, self.pins)
                        except BaseException:
                            self.pins.pop(target, None)
                            raise
            if ssh is None:
                ssh = await self.handshake(device, self.pins[target])
            current = self.devices.get(device['id'])
            if current is None or any(current[key] != device[key] for key in ('address', 'port', 'username')):
                raise PluginError('认证期间设备已被修改或移除，请重新选择设备。')
            return ssh, signature
        except BaseException:
            if ssh:
                await self.close_connection(ssh)
            raise

    @contextlib.asynccontextmanager
    async def lease_device(self, device_id, revision):
        try:
            ssh, _ = await self.open_device(device_id, revision=revision)
        except (asyncssh.Error, OSError) as exc:
            raise PluginError(error_message(exc)) from None
        try:
            yield ssh
        finally:
            await self.close_connection(ssh)

    @contextlib.asynccontextmanager
    async def file_connection(self, device_id, revision, timeout):
        task = asyncio.current_task()
        self.file_tasks[task] = device_id
        try:
            async with self.lease_device(device_id, revision) as ssh:
                sftp = await asyncio.wait_for(ssh.start_sftp_client(), timeout)
                try:
                    home = await asyncio.wait_for(sftp.realpath("."), timeout)
                    yield sftp, home
                finally:
                    sftp.exit()
        finally:
            self.file_tasks.pop(task, None)

    @staticmethod
    def remote_path(home, path):
        path = path or "."
        if not isinstance(path, str) or "\x00" in path:
            raise PluginError("文件路径必须是不含空字符的文本。")
        if ntpath.splitdrive(home.lstrip("/"))[0]:
            path = path.replace("\\", "/")
            base = home.lstrip("/") if home.startswith("/") and home[2:3] == ":" else home
            if path == "~" or path.startswith("~/"):
                path = base + path[1:]
            if path.startswith("/") and path[2:3] == ":":
                path = path[1:]
            return ntpath.normpath(ntpath.join(base, path)).replace("\\", "/")
        if path == "~":
            return home
        if path.startswith("~/"):
            path = path[2:]
        return posixpath.normpath(posixpath.join(home, path))

    def start_transfer(self, workspace_id, device_id, action, path, local_path, publish=None):
        record = self.device(device_id)
        if action == "upload" and not local_path.is_file():
            raise PluginError("上传需要本地共享工作空间中的文件。")
        for finished in [job for job in self.transfers.values() if job.task.done()][:-99]:
            self.transfers.pop(finished.id)
        job = FileTransfer(uuid.uuid4().hex, workspace_id, record["name"], action, path,
                           record.get("file_timeout", 60))
        job.task = asyncio.create_task(self.run_transfer(job, device_id, self.revision(record), local_path, publish),
                                       name="ssh-transfer:" + job.id)
        self.transfers[job.id] = job
        return job

    def transfer(self, workspace_id, transfer_id):
        job = self.transfers.get(transfer_id)
        if job is None or job.workspace_id != workspace_id:
            raise PluginError("传输任务不存在，请使用启动时返回的 workspace_id 和 transfer_id。")
        return job

    async def cancel_files(self, device_ids=None):
        tasks = {task for task, device_id in self.file_tasks.items() if device_ids is None or device_id in device_ids}
        tasks.update(job.task for job in self.transfers.values() if not job.task.done()
                     and (device_ids is None or job.workspace_id.split(":", 1)[1] in device_ids))
        for task in tasks:
            if not task.done() and not task.cancelling():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def run_transfer(self, job, device_id, revision, local_path, publish):
        try:
            job.status = "connecting"
            timeout = job.stall_timeout or None
            async with self.file_connection(device_id, revision, timeout) as (sftp, home):
                job.path = self.remote_path(home, job.path)
                job.status = "running"
                if job.action == "upload":
                    await self.upload(sftp, job, local_path, timeout)
                else:
                    await self.download(sftp, job, local_path, timeout)
            if publish:
                job.status = "publishing"
                job.result = await asyncio.to_thread(publish)
            job.total_bytes = job.bytes_done
            job.status = "completed"
        except asyncio.CancelledError:
            job.status = "cancelled"
            raise
        except TimeoutError:
            job.error = "建立 SSH/SFTP 连接超时。" if job.status == "connecting" else "SFTP 等待数据或操作响应超时。"
            job.status = "timed_out"
        except Exception as exc:
            job.status = "failed"
            job.error = error_message(exc)

    @staticmethod
    @contextlib.asynccontextmanager
    async def transfer_file(sftp, path, mode, timeout):
        remote = await asyncio.wait_for(sftp.open(path, mode), timeout)
        try:
            yield remote
        except BaseException:
            with contextlib.suppress(asyncssh.Error, OSError, TimeoutError):
                await asyncio.wait_for(remote.close(), 5)
            raise
        else:
            await asyncio.wait_for(remote.close(), timeout)

    async def upload(self, sftp, job, local_path, timeout):
        block_size = min(TRANSFER_BLOCK_SIZE, sftp.limits.max_write_len)
        with local_path.open("rb") as source:
            job.total_bytes = os.fstat(source.fileno()).st_size
            async with self.transfer_file(sftp, job.path, "wb", timeout) as remote:
                while chunk := source.read(block_size):
                    await asyncio.wait_for(remote.write(chunk), timeout)
                    job.bytes_done += len(chunk)

    async def download(self, sftp, job, local_path, timeout):
        block_size = min(TRANSFER_BLOCK_SIZE, sftp.limits.max_read_len)
        temporary = local_path.with_suffix(".part")
        try:
            async with self.transfer_file(sftp, job.path, "rb", timeout) as remote:
                with contextlib.suppress(asyncssh.SFTPOpUnsupported, asyncssh.SFTPPermissionDenied):
                    attrs = await asyncio.wait_for(remote.stat(), timeout)
                    job.total_bytes = attrs.size
                with temporary.open("wb") as output:
                    while chunk := await asyncio.wait_for(remote.read(block_size), timeout):
                        output.write(chunk)
                        job.bytes_done += len(chunk)
            temporary.replace(local_path)
        finally:
            temporary.unlink(missing_ok=True)

    async def files(self, workspace_id, device_id, action, path=".", content="", target=""):
        actions = {"list", "stat", "read", "write", "mkdir", "rename", "remove"}
        if action not in actions:
            raise PluginError("未知文件操作。")
        record = self.device(device_id)
        timeout = record.get("file_timeout", 60) or None
        async with self.file_connection(device_id, self.revision(record), timeout) as (sftp, home):
            result = await asyncio.wait_for(self.file_operation(sftp, home, action, path, content, target), timeout)
            return {"workspace_id": workspace_id, **result}

    async def file_operation(self, sftp, home, action, path, content, target):
        path = self.remote_path(home, path)
        if action == "list":
            items = []
            async for entry in sftp.scandir(path):
                if entry.filename in (".", ".."):
                    continue
                items.append({"name": entry.filename, "size": entry.attrs.size,
                              "directory": stat.S_ISDIR(entry.attrs.permissions or 0)})
                if len(items) >= 200:
                    return {"path": path, "items": items, "truncated": True}
            return {"path": path, "items": items, "truncated": False}
        if action == "stat":
            attrs = await sftp.stat(path)
            return {"path": path, "size": attrs.size, "mtime": attrs.mtime,
                    "directory": stat.S_ISDIR(attrs.permissions or 0), "permissions": attrs.permissions}
        if action == "read":
            cap = self.OUTPUT_LIMIT
            async with sftp.open(path, "rb") as remote:
                data = await remote.read(cap + 1)
            if b"\x00" in data:
                raise PluginError("请使用 download 下载二进制文件。")
            return {"path": path, "content": data[:cap].decode("utf-8", errors="replace"), "truncated": len(data) > cap}
        if action == "write":
            if not isinstance(content, str):
                raise PluginError("write 的 content 必须是文本。")
            data = content.encode("utf-8")
            async with sftp.open(path, "wb") as remote:
                await remote.write(data)
            return {"path": path, "bytes": len(data)}
        if action == "mkdir":
            await sftp.makedirs(path, exist_ok=True)
        elif action == "rename":
            if not target:
                raise PluginError("rename 需要目标路径 target。")
            target = self.remote_path(home, target)
            await sftp.rename(path, target)
        elif action == "remove":
            attrs = await sftp.lstat(path)
            if stat.S_ISDIR(attrs.permissions or 0):
                await sftp.rmdir(path)
            else:
                await sftp.remove(path)
        return {"success": True, "path": path, "target": target}
