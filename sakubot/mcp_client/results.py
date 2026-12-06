"""Convert MCP content into model text and persistent workspace artifacts."""
import base64
import json
import mimetypes
import uuid

from sakubot.plugin import ToolResultError


def write_base64(path, data):
    try:
        with path.open('wb') as target:
            for start in range(0, len(data), 1048576):
                target.write(base64.b64decode(data[start:start + 1048576], validate=True))
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def convert(plugin, invocation, server, result):
    raw = result.model_dump(mode='json', by_alias=True, exclude_none=True)
    folder = plugin.workspace.path('mcp_results/' + uuid.uuid4().hex, allow_root=False)
    folder.mkdir(parents=True, exist_ok=False)
    raw_path = folder / 'result.json'
    with raw_path.open('w', encoding='utf-8') as target:
        for part in json.JSONEncoder(ensure_ascii=False).iterencode(raw):
            target.write(part)
    output = {'server': server, 'isError': bool(raw.get('isError', False)), 'content': []}
    images = []
    budget = 10000
    for index, item in enumerate(raw.get('content', [])):
        kind = item.get('type')
        if kind == 'text':
            text = item.get('text', '')
            shown = text[:max(0, min(6000, budget))]
            budget -= len(shown)
            output['content'].append({'type': 'text', 'text': shown, **({'truncated': True} if len(shown) < len(text) else {})})
        elif kind in ('image', 'audio'):
            mime = item.get('mimeType', 'application/octet-stream')
            suffix = mimetypes.guess_extension(mime) or '.bin'
            path = folder / (str(index) + suffix)
            write_base64(path, item.get('data', ''))
            output['content'].append({'type': kind, 'path': path.relative_to(plugin.workspace.root).as_posix(),
                                      **plugin.artifact(path)})
            if kind == 'image':
                images.append(path)
        elif kind == 'resource':
            resource = dict(item.get('resource') or {})
            if 'blob' in resource:
                path = folder / (str(index) + (mimetypes.guess_extension(resource.get('mimeType', '')) or '.bin'))
                write_base64(path, resource.pop('blob'))
                resource.update(plugin.artifact(path))
                resource['path'] = path.relative_to(plugin.workspace.root).as_posix()
            if 'text' in resource:
                text = resource['text']
                resource['text'] = text[:max(0, min(4000, budget))]
                budget -= len(resource['text'])
            output['content'].append({'type': kind, 'resource': resource})
        elif kind == 'resource_link':
            output['content'].append(item)
        else:
            output['content'].append({'type': kind, 'stored': True})
    if 'structuredContent' in raw:
        structured = raw['structuredContent']
        encoded = json.dumps(structured, ensure_ascii=False)
        output['structuredContent'] = structured if len(encoded) <= 6000 else {'stored': True}
    output['full_result'] = {'path': raw_path.relative_to(plugin.workspace.root).as_posix(), **plugin.artifact(raw_path)}
    if len(json.dumps(output, ensure_ascii=False)) > 18000:
        output['content'] = [{'type': 'text', 'text': '结果较长，请读取 full_result 中的工作空间文件或附件。'}]
        output.pop('structuredContent', None)
    if output['isError']:
        message = next((x.get('text', '') for x in output['content'] if x.get('type') == 'text'), '')
        raise ToolResultError(message[:400] or 'MCP 工具执行失败', output)
    return output, images
