"""Private, owner-scoped reference audio for reusable cloned voices."""

import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory


VOICE_ID = re.compile(r'voice-[a-f0-9]{32}')
PROVIDER_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')


def _write_private(path, content):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, 'wb') as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def _read_private(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, 'rb') as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError('克隆音色文件格式无效')
        return stream.read()


class VoiceStore:
    def __init__(self, plugin):
        self.root = plugin.data_dir / 'speech-voices'

    def _owner_dir(self, owner):
        if not isinstance(owner, str) or not owner:
            raise ValueError('缺少克隆音色的所属 Agent')
        folder = self.root / hashlib.sha256(owner.encode('utf-8')).hexdigest()
        if self.root.is_symlink() or folder.is_symlink():
            raise ValueError('克隆音色存储目录无效')
        return folder

    def _folder(self, owner, voice_id):
        if not isinstance(voice_id, str) or not VOICE_ID.fullmatch(voice_id):
            raise ValueError('克隆音色 ID 无效')
        folder = self._owner_dir(owner) / voice_id
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError('克隆音色不存在')
        return folder

    @staticmethod
    def _profile(folder):
        try:
            profile = json.loads(_read_private(folder / 'metadata.json'))
            if profile['id'] != folder.name or not isinstance(profile['name'], str):
                raise ValueError()
            if not PROVIDER_ID.fullmatch(profile['provider_id']):
                raise ValueError()
            # Listing a voice need not load a reference recording into memory.
            if not stat.S_ISREG((folder / 'sample').lstat().st_mode):
                raise ValueError()
            return {key: profile[key] for key in ('id', 'name', 'provider_id')}
        except (OSError, KeyError, TypeError, ValueError):
            raise ValueError('克隆音色记录无法读取') from None

    def list(self, owner):
        folder = self._owner_dir(owner)
        try:
            items = list(folder.iterdir())
        except FileNotFoundError:
            return []
        except OSError:
            raise ValueError('克隆音色列表无法读取') from None
        profiles = []
        for item in items:
            if VOICE_ID.fullmatch(item.name) and not item.is_symlink() and item.is_dir():
                try:
                    profiles.append(self._profile(item))
                except ValueError:
                    continue
        return sorted(profiles, key=lambda item: (item['name'].casefold(), item['id']))

    def create(self, owner, name, provider_id, audio):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
            raise ValueError('克隆音色名称须为 1–100 字符')
        if not isinstance(provider_id, str) or not PROVIDER_ID.fullmatch(provider_id):
            raise ValueError('克隆音色的供应商 ID 无效')
        if not isinstance(audio, bytes) or not audio:
            raise ValueError('参考音频为空')
        folder = self._owner_dir(owner)
        voice_id = 'voice-' + uuid.uuid4().hex
        profile = {'id': voice_id, 'name': name.strip(), 'provider_id': provider_id}
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            folder.mkdir(mode=0o700, exist_ok=True)
            with TemporaryDirectory(prefix='.create-', dir=folder) as staging:
                draft = Path(staging) / 'voice'
                draft.mkdir(mode=0o700)
                _write_private(draft / 'sample', audio)
                _write_private(draft / 'metadata.json', json.dumps(profile, ensure_ascii=False).encode('utf-8'))
                draft.rename(folder / voice_id)
        except OSError:
            raise ValueError('无法保存克隆音色') from None
        return profile

    def get(self, owner, voice_id):
        return self._profile(self._folder(owner, voice_id))

    def read(self, owner, voice_id):
        sample = self._folder(owner, voice_id) / 'sample'
        try:
            return _read_private(sample)
        except OSError:
            raise ValueError('参考音频无法读取') from None

    def delete(self, owner, voice_id):
        folder = self._folder(owner, voice_id)
        try:
            with TemporaryDirectory(prefix='.delete-', dir=folder.parent) as staging:
                folder.rename(Path(staging) / 'voice')
        except FileNotFoundError:
            raise ValueError('克隆音色不存在') from None
        except OSError:
            raise ValueError('无法删除克隆音色') from None
