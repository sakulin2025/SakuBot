"""Strict JSON on the public HTTP/event boundary."""
import json


def encode(value):
    try:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    except (TypeError, ValueError, RecursionError):
        raise ValueError('数据须为可序列化的有限 JSON 值') from None
