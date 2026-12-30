import base64
import binascii
import hashlib
import re
from .components import PLUGIN_ID
import time
import uuid

from .components import visible_ids, migrate_saved


DEFAULT_PROMPT = "你是 SakuBot，主人的个人助手。自然、坦诚地与主人交流，持续记住共同经历。"
NOTICE_DEFAULTS = {
    "retry_notice": "刚刚开小差了，让我尝试重新集中注意力",
    "failure_notice": "没精力理你了…",
    "compression_notice": "稍等，脑子太乱了，给我点时间让我整理一下思绪",
}
_UNSET = object()
_AVATAR_PATTERN = re.compile(r'data:(image/(?:png|jpeg|webp));base64,([A-Za-z0-9+/]+={0,2})')


def extract_legacy_notices(settings):
    notices = {}
    if "compression_notice" in settings:
        notices["compression_notice"] = settings.pop("compression_notice")
    if isinstance(settings.get("request_retry"), dict):
        policy = settings["request_retry"] = dict(settings["request_retry"])
        if "retry_notice" in policy:
            notices["retry_notice"] = policy.pop("retry_notice")
        fatal = policy.pop("fatal_notice", NOTICE_DEFAULTS["failure_notice"])
        exhausted = policy.pop("exhausted_notice", "（睡着了）")
        if fatal != NOTICE_DEFAULTS["failure_notice"]:
            notices["failure_notice"] = fatal
        elif exhausted != "（睡着了）":
            notices["failure_notice"] = exhausted
    return notices


def avatar_url(identifier, value):
    if not value or not isinstance(value, str):
        return ''
    version = hashlib.sha256(value.encode()).hexdigest()[:24]
    return f'/api/personas/{identifier}/avatar/{version}'


def public_persona(row):
    return {**NOTICE_DEFAULTS, **row, "avatar": avatar_url(row["id"], row.get("avatar")),
            "visible_plugins": row.get("visible_plugins")}


def validate_avatar(value):
    if value in (None, ''):
        return ''
    if not isinstance(value, str) or len(value) > 300000:
        raise ValueError('头像文件过大')
    match = _AVATAR_PATTERN.fullmatch(value)
    if not match:
        raise ValueError('头像格式无效')
    try:
        content = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error):
        raise ValueError('头像数据无效') from None
    if not content or len(content) > 200000:
        raise ValueError('头像文件过大')
    mime = match.group(1)
    if ((mime == 'image/png' and not content.startswith(b'\x89PNG\r\n\x1a\n'))
            or (mime == 'image/jpeg' and not content.startswith(b'\xff\xd8\xff'))
            or (mime == 'image/webp' and not (content.startswith(b'RIFF') and content[8:12] == b'WEBP'))):
        raise ValueError('头像内容无效')
    return value


def managed_persona(prompt, visible_plugins=None, visible_mcp=None):
    """Validate plugin-owned runtime settings without storing a framework persona."""
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100000:
        raise ValueError('自管理人格内容无效')
    if visible_plugins is not None and (not isinstance(visible_plugins, list) or not all(
            isinstance(item, str) and re.fullmatch(PLUGIN_ID, item) for item in visible_plugins)):
        raise ValueError('插件列表无效')
    if visible_mcp is not None and (not isinstance(visible_mcp, list) or not all(
            isinstance(item, str) and re.fullmatch(r'[A-Za-z0-9_:.-]{1,128}', item) for item in visible_mcp)):
        raise ValueError('visible_mcp 须为 MCP 服务器 ID 数组或 null')
    return {'prompt': prompt, 'visible_plugins': visible_ids(sorted(set(visible_plugins))) if visible_plugins is not None else None,
            'visible_mcp': sorted(set(visible_mcp)) if visible_mcp is not None else None}


class Personas:
    def __init__(self, store, config):
        self.store, self.config = store, config
        migrate_saved(store)
        if store.kv_get("personas") is None:
            now = time.time()
            store.kv_set("personas", {"default": {"id": "default", "name": "小凛",
                "prompt": config.legacy_persona or DEFAULT_PROMPT, "created": now, "updated": now, "visible_plugins": None}})

        if legacy := getattr(config, "legacy_notices", None):
            records = store.kv_get("personas")
            for row in records.values():
                for key, value in legacy.items():
                    row.setdefault(key, value)
            store.kv_set("personas", records)
            config.save(config.settings, require_ready=False)
            config.legacy_notices = {}

    def list(self):
        return [public_persona(row) for row in
            sorted(self.store.kv_get("personas", {}).values(), key=lambda row: row["created"])]

    def get(self, identifier):
        row = self.store.kv_get("personas", {}).get(identifier)
        if row is None:
            raise ValueError("人格不存在")
        return public_persona(row)

    def save(self, name, prompt, identifier="", visible_plugins=_UNSET, avatar=_UNSET, **notices):
        if not isinstance(name, str) or not name.strip() or len(name) > 100:
            raise ValueError("人格名称无效")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100000:
            raise ValueError("人格内容无效")
        records = self.store.kv_get("personas", {})
        if identifier and identifier not in records:
            raise ValueError("人格不存在")
        if notices.keys() - NOTICE_DEFAULTS.keys():
            raise ValueError("未知人格提示")
        for key, default in NOTICE_DEFAULTS.items():
            value = notices.setdefault(key, records.get(identifier, {}).get(key, default))
            if not isinstance(value, str) or len(value) > 2000:
                raise ValueError("人格提示无效")
        if visible_plugins is _UNSET:
            visible_plugins = records.get(identifier, {}).get("visible_plugins")
        if avatar is _UNSET:
            avatar = records.get(identifier, {}).get("avatar", "")
        else:
            avatar = validate_avatar(avatar)
        if visible_plugins is not None and (not isinstance(visible_plugins, list) or not all(
                isinstance(item, str) and re.fullmatch(PLUGIN_ID, item) for item in visible_plugins)):
            raise ValueError("插件列表无效")
        identifier = identifier or uuid.uuid4().hex[:12]
        now = time.time()
        records[identifier] = {**notices, "id": identifier, "name": name.strip(), "prompt": prompt,
            "created": records.get(identifier, {}).get("created", now), "updated": now,
            "avatar": avatar,
            "visible_plugins": visible_ids(sorted(set(visible_plugins))) if visible_plugins is not None else None}
        self.store.kv_set("personas", records)
        self.store.log("info", "personas", "persona.saved", data={"persona_id": identifier})
        if getattr(self, "changed", None):
            self.changed(identifier)
        return public_persona(records[identifier])

    def delete(self, identifier):
        if identifier == self.config.settings.main_persona_id or (getattr(self, "in_use", None) and self.in_use(identifier)):
            raise ValueError("人格正在使用")
        records = self.store.kv_get("personas", {})
        if identifier not in records:
            raise ValueError("人格不存在")
        records.pop(identifier)
        self.store.kv_set("personas", records)
        self.store.log("info", "personas", "persona.deleted", data={"persona_id": identifier})
        if getattr(self, "changed", None):
            self.changed(identifier)

    def resolve(self, identifier=""):
        return self.get(identifier or self.config.settings.main_persona_id)

    def avatar(self, identifier):
        row = self.store.kv_get("personas", {}).get(identifier) if isinstance(identifier, str) and identifier else None
        return avatar_url(identifier, row.get("avatar")) if isinstance(row, dict) else ""

    def avatar_resource(self, identifier, version):
        row = self.store.kv_get("personas", {}).get(identifier)
        value = row.get("avatar") if row else None
        if not value or avatar_url(identifier, value).rsplit('/', 1)[-1] != version:
            return None
        match = _AVATAR_PATTERN.fullmatch(value)
        if not match:
            return None
        return match[1], base64.b64decode(match[2], validate=True)
