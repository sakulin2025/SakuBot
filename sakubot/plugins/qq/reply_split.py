"""Turn a QQ message into ordered batches; non-text segments keep their position."""
import re

from sakubot.reply_split import PairedText


def batches(content, segments, settings):
    message = segments or [{'type': 'text', 'data': {'text': content}}]
    if not settings.reply_split_enabled:
        return [message]
    delimiter = re.compile(settings.reply_split_regex)
    remove = re.compile(settings.reply_remove_regex) if settings.reply_remove_regex else None
    ignore_empty = delimiter.match('') is not None
    result, current = [], []
    values = [str(segment.get('data', {}).get('text', '')) if segment.get('type') == 'text' else None
              for segment in message]
    paired = PairedText(''.join(value for value in values if value is not None))

    def add(text, offset):
        cleaned = paired.remove_outside(remove, text, offset)
        if cleaned:
            current.append({'type': 'text', 'data': {'text': cleaned}})

    def flush():
        nonlocal current
        combined = []
        for segment in current:
            if segment.get('type') == 'text' and combined and combined[-1].get('type') == 'text':
                combined[-1]['data']['text'] += segment['data']['text']
            else:
                combined.append(segment)
        for index, segment in enumerate(combined):
            if segment.get('type') != 'text':
                continue
            value = segment['data']['text']
            if settings.reply_merge_newlines:
                value = value.replace('\r\n', '\n').replace('\r', '\n')
                value = re.sub(r'\n(?:[^\S\n]*\n)+', '\n', value)
            if settings.reply_trim:
                if index == 0:
                    value = value.lstrip()
                if index == len(combined) - 1:
                    value = value.rstrip()
            segment['data']['text'] = value
        combined = [segment for segment in combined if segment.get('type') != 'text' or segment['data']['text']]
        if any(segment.get('type') != 'text' or segment['data']['text'].strip() for segment in combined):
            result.append(combined)
        current = []

    position = 0
    for segment, value in zip(message, values):
        if value is None:
            current.append(segment)
            continue
        offset = 0
        for match in paired.outside_matches(delimiter, value, position):
            if match.end() <= offset or (ignore_empty and match.start() == match.end()):
                continue
            add(value[offset:match.end()], position + offset)
            flush()
            offset = match.end()
        add(value[offset:], position + offset)
        position += len(value)
    flush()
    return result
