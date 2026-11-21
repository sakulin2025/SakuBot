import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from urllib.parse import urlsplit
from .prompt_templates import LEGACY_MAIN_DEFAULT, MAIN_DEFAULT, OLD_DEFAULT, validate_template
from sakubot.main_message_tools import rename_delivery_tools


class MainSession(BaseModel):
    model_config = ConfigDict(extra='forbid')
    type: Literal['group', 'private'] = 'private'
    number: str

    @field_validator('number', mode='before')
    @classmethod
    def identifier(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r'[0-9]{1,20}', value.strip()) or int(value) <= 0:
            raise ValueError('群号或 QQ 号须为有效数字，最多 20 位')
        return str(int(value.strip()))


class Settings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    owner_id: str = ''
    main_sessions: list[MainSession] = Field(default_factory=list, max_length=100)
    backend: Literal['napcat', 'snowluma'] = 'napcat'
    napcat_ws: str = 'ws://napcat:13001'
    napcat_token: str = ''
    snowluma_ws: str = 'ws://snowluma:3001'
    snowluma_token: str = ''
    image_model_id: str = ''
    speech_recognition: str = 'unimplemented'
    external_prompt: str = Field(MAIN_DEFAULT, max_length=10000)
    external_prompt_mode: Literal['temporary', 'context'] = 'temporary'
    reply_split_enabled: bool = True
    reply_split_regex: str = '。|'
    reply_remove_regex: str = '。'
    reply_trim: bool = True
    reply_merge_newlines: bool = True
    reply_interval_min: float = Field(3, ge=0, allow_inf_nan=False)
    reply_interval_max: float = Field(5, ge=0, allow_inf_nan=False)

    @model_validator(mode='before')
    @classmethod
    def migrate_main_sessions(cls, value):
        if isinstance(value, dict) and 'main_sessions' not in value:
            value = dict(value)
            owner = str(value.get('owner_id') or '').strip()
            value['main_sessions'] = [{'type': 'private', 'number': owner}] if owner else []
        return value

    @field_validator('main_sessions')
    @classmethod
    def unique_sessions(cls, values):
        keys = [(item.type, item.number) for item in values]
        if len(set(keys)) != len(keys):
            raise ValueError('主会话不能重复')
        return values

    @field_validator('reply_split_regex', 'reply_remove_regex')
    @classmethod
    def regex(cls, value):
        try:
            re.compile(value)
        except re.error:
            raise ValueError('正则表达式无效') from None
        return value

    @field_validator('external_prompt')
    @classmethod
    def prompt(cls, value):
        value = rename_delivery_tools(value)
        return validate_template(MAIN_DEFAULT if value in (OLD_DEFAULT, LEGACY_MAIN_DEFAULT) else value)

    @model_validator(mode='after')
    def intervals(self):
        if self.reply_interval_max < self.reply_interval_min:
            raise ValueError('最大间隔不能小于最小间隔')
        return self


    @field_validator('owner_id', mode='before')
    @classmethod
    def owner(cls, value):
        value = str(value).strip()
        if value and (not value.isdigit() or int(value) <= 0):
            raise ValueError('主人 QQ 必须是有效数字 ID')
        return value

    @property
    def connection_ws(self):
        return self.snowluma_ws if self.backend == 'snowluma' else self.napcat_ws

    @property
    def connection_token(self):
        return self.snowluma_token if self.backend == 'snowluma' else self.napcat_token

    @field_validator('napcat_ws', 'snowluma_ws')
    @classmethod
    def url(cls, value):
        if not value:
            return ''
        url = urlsplit(value)
        if url.scheme not in ('ws', 'wss') or not url.hostname or url.username or url.password or url.query or url.fragment:
            raise ValueError('WebSocket 地址格式不正确')
        return value.rstrip('/')
