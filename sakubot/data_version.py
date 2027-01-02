"""Protect the shared data directory before application initialization."""
import logging
import os
import re
import tempfile
from pathlib import Path

from packaging.version import Version

from . import __version__


def guard(data: Path, version: str, *, record=False):
    path = data / 'sakubot.version'
    try:
        try:
            previous = path.read_text(encoding='utf-8').strip()
        except FileNotFoundError:
            previous = None
        if previous is not None:
            if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', previous):
                raise ValueError('版本标识格式无效')
            if Version(previous) > Version(version):
                logging.warning(
                    'SakuBot 已阻止启动，以保护您的数据。这不是软件故障。\n'
                    '此数据目录曾由 v%s 运行，当前版本为 v%s。旧版本可能无法正确读取新数据。\n'
                    '如果是误操作，请使用 v%s 或更高版本重新启动。使用 Docker Compose 时，请先拉取最新镜像再重建容器。\n'
                    '如果您确实要降级，请先停止服务并完整备份数据目录，确认兼容性后仅删除版本标识文件 %s，再重新启动。'
                    '删除标识只会解除保护，不会转换数据格式。',
                    previous, version, previous, path)
                raise SystemExit(1)
            if previous == version:
                return
        if not record:
            return
        data.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w', dir=data, delete=False) as stream:
            tmp = Path(stream.name)
            try:
                stream.write(version + '\n')
                stream.flush()
                os.fsync(stream.fileno())
                stream.close()
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        logging.warning('无法安全读取或写入版本标识 %s，已停止启动。请检查文件内容和目录权限。原因：%s', path, exc)
        raise SystemExit(1) from None


def guard_worker():
    data = Path(os.environ.get('SAKUBOT_DATA', './data')).resolve()
    guard(data, __version__, record=not os.getenv('SAKUBOT_TRIAL'))
