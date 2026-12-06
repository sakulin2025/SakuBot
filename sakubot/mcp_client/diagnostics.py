"""Attempt-scoped progress and a source's rolling, decoded stderr tail."""
import codecs
import re
import time
import xml.etree.ElementTree as ET
from collections import deque


PHASES = {'queued': '等待连接', 'ssh_connect': 'SSH 认证', 'platform_detect': '识别远端系统',
          'process_start': '启动远端进程', 'http_tunnel': '建立 SSH 隧道',
          'mcp_initialize': 'MCP 初始化', 'tools_discovery': '发现工具', 'ready': '就绪',
          'retry_wait': '等待重试', 'stopped': '已停用'}


class StderrTail:
    def __init__(self):
        self.lines = deque(maxlen=200)
        self.pending = ''
        self.prefix = b''
        self.decoder = None
        self.xml = ''

    def feed(self, data, *, final=False):
        if self.decoder is None:
            self.prefix += data
            data = self.prefix
            if len(data) < 8 and not final:
                return
            if data.startswith((b'\xff\xfe', b'\xfe\xff')):
                encoding = 'utf-16'
            elif data.count(b'\0') >= 2:
                encoding = 'utf-16-be' if data[::2].count(b'\0') > data[1::2].count(b'\0') else 'utf-16-le'
            else:
                encoding = 'utf-8-sig'
                try:
                    codecs.getincrementaldecoder('utf-8')(errors='strict').decode(data, final=final)
                except UnicodeDecodeError:
                    # Non-ASCII UTF-16 may contain no NUL until its first newline.
                    if not final and len(data) < 64:
                        return
                    if len(data) % 2 == 0:
                        encoding = 'utf-16-le'
            self.decoder = codecs.getincrementaldecoder(encoding)(errors='replace')
            self.prefix = b''
        self.text(self.decoder.decode(data, final=final), final=final)

    def text(self, value, *, final=False):
        self.pending += value.replace('\ufeff', '')
        # A CLIXML record can span reads and can be followed by ordinary stderr.
        while self.pending:
            if self.xml or self.pending.lstrip().startswith(('<Objs', '<?xml')):
                self.xml += self.pending
                self.pending = ''
                end = self.xml.find('</Objs>')
                if end < 0:
                    if final:
                        self._plain(self.xml)
                        self.xml = ''
                    break
                document, self.pending = self.xml[:end + 7], self.xml[end + 7:]
                self.xml = ''
                try:
                    root = ET.fromstring(document.strip())
                    nodes = [n for n in root.iter() if n.tag.rsplit('}', 1)[-1] == 'S' and n.get('S') == 'Error']
                    if not nodes:
                        nodes = [n for n in root.iter() if n.tag.rsplit('}', 1)[-1] == 'ToString']
                    for node in nodes:
                        self._plain(re.sub(r'_x([0-9A-Fa-f]{4})_', lambda m: chr(int(m[1], 16)), ''.join(node.itertext())))
                except ET.ParseError:
                    self._plain(document)
                continue
            line = re.search(r'\r\n|\n|\r(?!$)', self.pending)
            if line:
                value, self.pending = self.pending[:line.start()], self.pending[line.end():]
                if value.strip() != '#< CLIXML':
                    self.lines.append(value)
            elif final:
                value, self.pending = self.pending.rstrip('\r'), ''
                if value and value.strip() != '#< CLIXML':
                    self.lines.append(value)
            else:
                break

    def _plain(self, text):
        self.lines.extend(text.replace('\r\n', '\n').replace('\r', '\n').splitlines())

    def value(self):
        lines = list(self.lines)
        if self.pending and self.pending.strip() != '#< CLIXML':
            lines.append(self.pending.rstrip('\r'))
        return '\n'.join(lines[-200:])


class Diagnostics:
    def __init__(self, timeout, *, secrets=(), previous_tail=''):
        self.started_at = time.time()
        self.deadline_at = self.started_at + timeout
        self.phase = 'queued'
        self.phase_started_at = self.started_at
        self.failure_phase = ''
        self.exit_code = None
        self.timed_out = False
        self.secrets = sorted({x for x in secrets if isinstance(x, str) and x}, key=len, reverse=True)
        self.stderr = StderrTail()
        self.previous_tail = previous_tail
        self.transport_hint = ''

    def set_phase(self, phase):
        if phase != self.phase:
            self.phase, self.phase_started_at = phase, time.time()

    def feed_stderr(self, data, *, final=False):
        self.stderr.feed(data, final=final)

    def set_exit_code(self, code):
        self.exit_code = code

    def set_hint(self, hint):
        self.transport_hint = hint

    def add_secrets(self, values):
        self.secrets = sorted(set(self.secrets) | {x for x in values if isinstance(x, str) and x}, key=len, reverse=True)

    def redact(self, text):
        for secret in self.secrets:
            text = text.replace(secret, '[redacted]')
        return text

    @property
    def stderr_tail(self):
        current = self.stderr.value()
        return self.redact('\n'.join((self.previous_tail + '\n' + current).splitlines()[-200:]).strip())

    @property
    def hint(self):
        if self.transport_hint:
            return self.redact(self.transport_hint)
        text = self.stderr_tail.lower()
        if 'session 0' in text or 'requires an interactive windows user session' in text:
            return ('远端程序需要交互桌面，当前 SSH 位于 Windows Session 0。请在已登录用户的交互会话中启动 daemon'
                    '（计划任务选择“仅当用户登录时运行”或使用交互会话代理）；Cua Driver 可使用该用户的 '
                    r'cua-driver autostart enable/kick，再将 MCP 参数改为 mcp --socket \\.\pipe\cua-driver。'
                    'SSH 与桌面 daemon 必须属于同一用户。也可连接该交互进程暴露的 Streamable HTTP 端点；'
                    '原始 TCP 服务需使用对应的 stdio/MCP 桥接。')
        return ''

    def failure(self, message, error=None):
        def causes(exc):
            if isinstance(exc, BaseExceptionGroup):
                return [part for child in exc.exceptions for part in causes(child)]
            if exc is None:
                return []
            return [type(exc).__name__ + (': ' + str(exc) if str(exc) else '')]
        parts = [message, '阶段：' + PHASES.get(self.failure_phase or self.phase, self.phase)]
        if self.exit_code is not None:
            parts.append('进程退出码：' + str(self.exit_code))
        parts.extend(causes(error))
        if self.stderr_tail:
            parts.append('stderr：\n' + self.stderr_tail)
        if self.hint:
            parts.append(self.hint)
        return self.redact('\n'.join(parts))

    def snapshot(self, *, ready=False, next_retry_at=None):
        elapsed = max(0, (self.deadline_at if self.timed_out else time.time()) - self.started_at)
        label = PHASES.get(self.phase, self.phase)
        progress = label if ready else f'{label} · 已等待 {elapsed:.0f} 秒'
        if not ready and not next_retry_at:
            progress += f' / 连接超时 {self.deadline_at - self.started_at:g} 秒'
        if self.timed_out:
            progress += ' · 已超时'
        if next_retry_at:
            progress += f' · {max(0, next_retry_at - time.time()):.0f} 秒后重试'
        return {'phase': self.phase, 'phase_started_at': self.phase_started_at,
                'started_at': self.started_at, 'deadline_at': self.deadline_at,
                'elapsed_seconds': round(elapsed, 1), 'next_retry_at': next_retry_at,
                'progress': progress, 'timed_out': self.timed_out, 'exit_code': self.exit_code,
                'stderr_tail': self.stderr_tail, 'hint': self.hint}
