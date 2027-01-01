"""Validation, discovery, and URL/data-URL helpers for custom plugin image icons."""
from __future__ import annotations

import base64
import binascii
import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote

MAX_ICON_BYTES = 64 * 1024
MAX_ICON_DATA_URL_LEN = 100_000
MAX_SVG_ELEMENTS = 1000
MAX_SVG_DEPTH = 32

DEFAULT_ICON_NAMES = (
    'icon.svg',
    'icon.png',
    'icon.webp',
    'icon.jpeg',
    'icon.jpg',
)
MIME_BY_SUFFIX = {
    '.svg': 'image/svg+xml',
    '.png': 'image/png',
    '.webp': 'image/webp',
    '.jpeg': 'image/jpeg',
    '.jpg': 'image/jpeg',
}
IGNORED_PATH_PARTS = frozenset({'__pycache__', '.git', '.venv', 'node_modules', '.DS_Store', '.env'})

_DATA_URL_RE = re.compile(r'^data:(image/(?:png|jpeg|webp|svg\+xml));base64,([A-Za-z0-9+/]+={0,2})$')
_XML_DECL_RE = re.compile(r'^\s*<\?xml(?:\s[^?]*)?\?>', re.IGNORECASE)
_XML_COMMENT_RE = re.compile(r'<!--.*?-->', re.DOTALL)
_CSS_COMMENT_RE = re.compile(r'/\*.*?\*/', re.DOTALL)
_FRAGMENT_REF_RE = re.compile(r'^#[A-Za-z_][A-Za-z0-9_.:-]*$')
_URL_CALL_RE = re.compile(r'url\s*\(([^)]*)\)', re.IGNORECASE)
_FORBIDDEN_CSS_RE = re.compile(
    r'@import\b|@charset\b|@namespace\b|@font-face\b|expression\s*\(|javascript\s*:|vbscript\s*:|data\s*:|behavior\s*:|-moz-binding|https?\s*:|//',
    re.IGNORECASE,
)
_COMPACT_FORBIDDEN_SCHEME_RE = re.compile(r'javascript:|vbscript:|data:', re.IGNORECASE)
_FORBIDDEN_ATTR_VAL_RE = re.compile(
    r'javascript\s*:|vbscript\s*:|data\s*:|expression\s*\(|https?\s*:|//',
    re.IGNORECASE,
)

SVG_NS = 'http://www.w3.org/2000/svg'
XLINK_NS = 'http://www.w3.org/1999/xlink'
XML_NS = 'http://www.w3.org/XML/1998/namespace'

ALLOWED_SVG_TAGS = frozenset({
    'svg', 'g', 'defs', 'symbol', 'use', 'clipPath', 'mask', 'pattern',
    'title', 'desc',
    'path', 'circle', 'ellipse', 'rect', 'line', 'polyline', 'polygon',
    'linearGradient', 'radialGradient', 'stop',
    'filter', 'feGaussianBlur', 'feOffset', 'feBlend', 'feColorMatrix',
    'feComposite', 'feFlood', 'feMerge', 'feMergeNode', 'feDropShadow',
    'text', 'tspan', 'style',
})
ALLOWED_HREF_TAGS = frozenset({'use', 'linearGradient', 'radialGradient', 'pattern', 'filter'})
FORBIDDEN_ATTR_NAMES = frozenset({
    'src', 'srcdoc', 'action', 'formaction', 'ping', 'poster', 'background', 'data',
})

SVG_SANDBOX_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox"


def _has_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _split_tag(name: str) -> tuple[str, str]:
    if name.startswith('{'):
        ns, _, local = name[1:].partition('}')
        return ns, local
    return '', name


def _validate_url_calls(text: str, label: str) -> None:
    lower = text.lower()
    if 'url(' not in lower and not re.search(r'url\s*\(', text, re.IGNORECASE):
        return
    # Reject unclosed url( calls or any url(...) other than a local #fragment reference.
    pos = 0
    for match in re.finditer(r'url\s*\(', text, re.IGNORECASE):
        end = text.find(')', match.end())
        if end < 0:
            raise ValueError(f'{label}包含未闭合的 url()')
        inner = text[match.end():end].strip()
        if len(inner) >= 2 and inner[0] == inner[-1] and inner[0] in ("'", '"'):
            inner = inner[1:-1].strip()
        if not _FRAGMENT_REF_RE.fullmatch(inner):
            raise ValueError(f'{label}仅允许站内片段引用 url(#id)')
        pos = end + 1
    if pos == 0:
        raise ValueError(f'{label}包含无效的 url()')


def _validate_svg_css(css: str) -> None:
    if '\\' in css:
        raise ValueError('SVG 样式不能包含反斜杠转义')
    cleaned = _CSS_COMMENT_RE.sub('', css)
    if '/*' in cleaned or '*/' in cleaned:
        raise ValueError('SVG 样式注释无效')
    if _FORBIDDEN_CSS_RE.search(cleaned) or _COMPACT_FORBIDDEN_SCHEME_RE.search(re.sub(r'[\s\x00-\x1f]+', '', cleaned)):
        raise ValueError('SVG 样式包含不允许的规则或外部引用')
    _validate_url_calls(cleaned, 'SVG 样式')


def _validate_svg_attr_value(value: str) -> None:
    if _FORBIDDEN_ATTR_VAL_RE.search(value) or _COMPACT_FORBIDDEN_SCHEME_RE.search(re.sub(r'[\s\x00-\x1f]+', '', value)):
        raise ValueError('SVG 属性包含不允许的协议或外部引用')
    _validate_url_calls(value, 'SVG 属性')


def validate_svg_bytes(content: bytes) -> bytes:
    if not content or len(content) > MAX_ICON_BYTES:
        raise ValueError(f'SVG 图标大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间')
    if b'\x00' in content:
        raise ValueError('SVG 图标包含非法空字节')
    try:
        text = content.decode('utf-8-sig')
    except UnicodeError:
        raise ValueError('SVG 图标必须为有效 UTF-8 编码') from None

    stripped = _XML_DECL_RE.sub('', text, count=1)
    if '<?' in stripped:
        raise ValueError('SVG 图标不允许包含 XML 处理指令')
    if re.search(r'<!(?!--)', stripped):
        raise ValueError('SVG 图标不允许包含 DOCTYPE、ENTITY 或 CDATA 声明')
    no_comments = _XML_COMMENT_RE.sub('', stripped)
    if '<!--' in no_comments or '-->' in no_comments:
        raise ValueError('SVG 图标注释格式无效')

    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        raise ValueError('SVG 图标 XML 格式无效') from None

    root_ns, root_local = _split_tag(root.tag)
    if root_ns not in ('', SVG_NS) or root_local != 'svg':
        raise ValueError('SVG 图标根节点必须为 <svg>')

    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        elem, depth = stack.pop()
        count += 1
        if count > MAX_SVG_ELEMENTS:
            raise ValueError(f'SVG 图标元素数量超过 {MAX_SVG_ELEMENTS} 上限')
        if depth > MAX_SVG_DEPTH:
            raise ValueError(f'SVG 图标嵌套层级超过 {MAX_SVG_DEPTH} 上限')

        ns, local = _split_tag(elem.tag)
        if ns not in ('', SVG_NS) or local not in ALLOWED_SVG_TAGS:
            raise ValueError(f'SVG 图标包含不支持的元素：<{local}>')

        if local == 'style':
            if len(elem):
                raise ValueError('SVG <style> 不允许包含子元素')
            _validate_svg_css(elem.text or '')

        for raw_key, raw_val in elem.attrib.items():
            attr_ns, attr_local = _split_tag(raw_key)
            attr_lower = attr_local.lower()
            if attr_lower.startswith('on') or attr_lower in FORBIDDEN_ATTR_NAMES:
                raise ValueError(f'SVG 图标包含不允许的属性：{attr_local}')
            if attr_ns == '':
                pass
            elif attr_ns == XML_NS and attr_local in ('space', 'lang'):
                pass
            elif attr_ns == XLINK_NS and attr_local == 'href':
                pass
            else:
                raise ValueError(f'SVG 图标包含不允许的属性命名空间：{raw_key}')

            if attr_lower == 'href':
                if local not in ALLOWED_HREF_TAGS:
                    raise ValueError(f'SVG 元素 <{local}> 不允许使用 href')
                if not _FRAGMENT_REF_RE.fullmatch(raw_val.strip()):
                    raise ValueError('SVG href 仅允许站内片段引用（#id）')
            elif attr_lower == 'style':
                _validate_svg_css(raw_val)
            else:
                _validate_svg_attr_value(raw_val)

        for child in elem:
            stack.append((child, depth + 1))

    return content


def validate_icon_bytes(content: bytes, mime: str) -> bytes:
    if not content or len(content) > MAX_ICON_BYTES:
        raise ValueError(f'插件图标大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间')
    if mime == 'image/png':
        if not content.startswith(b'\x89PNG\r\n\x1a\n'):
            raise ValueError('PNG 图标文件头无效')
        return content
    if mime == 'image/jpeg':
        if not content.startswith(b'\xff\xd8\xff'):
            raise ValueError('JPEG 图标文件头无效')
        return content
    if mime == 'image/webp':
        if len(content) < 12 or not (content.startswith(b'RIFF') and content[8:12] == b'WEBP'):
            raise ValueError('WebP 图标文件头无效')
        return content
    if mime == 'image/svg+xml':
        return validate_svg_bytes(content)
    raise ValueError(f'不支持的插件图标类型：{mime}')


def validate_icon_data_url(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > MAX_ICON_DATA_URL_LEN:
        return ''
    match = _DATA_URL_RE.fullmatch(value)
    if not match:
        return ''
    mime, payload = match.group(1), match.group(2)
    try:
        content = base64.b64decode(payload, validate=True)
        validate_icon_bytes(content, mime)
    except (ValueError, binascii.Error):
        return ''
    return value


def encode_icon_data_url(mime: str, content: bytes) -> str:
    validate_icon_bytes(content, mime)
    return f'data:{mime};base64,{base64.b64encode(content).decode("ascii")}'


def validate_icon_relative_path(raw: object) -> str:
    if not isinstance(raw, str):
        raise ValueError('plugin.json 的 icon_file 必须是字符串')
    path = raw.strip()
    if not path:
        return ''
    if (len(path) > 200 or _has_control(path) or '\\' in path or ':' in path
            or path.startswith('/') or path.endswith('/')):
        raise ValueError(f'plugin.json 的 icon_file 路径无效：{raw!r}')
    parts = path.split('/')
    if any(not part or part in ('.', '..') or part in IGNORED_PATH_PARTS for part in parts):
        raise ValueError(f'plugin.json 的 icon_file 路径无效：{raw!r}')
    if parts[0] == 'web':
        raise ValueError('plugin.json 的 icon_file 不能位于 web/ 目录下，请放在插件根目录或非 web 资源目录')
    suffix = Path(parts[-1]).suffix.lower()
    if suffix not in MIME_BY_SUFFIX:
        raise ValueError('plugin.json 的 icon_file 仅支持 .svg、.png、.webp、.jpeg、.jpg')
    return '/'.join(parts)


def _read_checked_icon(package_dir: Path, rel_path: str) -> tuple[str, bytes]:
    parts = rel_path.split('/')
    current = package_dir
    if current.is_symlink():
        raise ValueError('插件目录不能是符号链接')
    for part in parts:
        current = current / part
        if current.is_symlink():
            raise ValueError(f'插件图标不能是符号链接：{rel_path}')
    if not current.is_file():
        raise ValueError(f'插件图标文件不存在：{rel_path}')
    root_resolved = package_dir.resolve()
    file_resolved = current.resolve()
    if not file_resolved.is_relative_to(root_resolved):
        raise ValueError(f'插件图标路径越界：{rel_path}')
    size = current.stat().st_size
    if size <= 0 or size > MAX_ICON_BYTES:
        raise ValueError(f'插件图标 {rel_path} 大小须在 1 字节至 {MAX_ICON_BYTES // 1024} KiB 之间')
    mime = MIME_BY_SUFFIX[current.suffix.lower()]
    content = current.read_bytes()
    validate_icon_bytes(content, mime)
    return mime, content


def resolve_icon_file(package_dir: Path, metadata: object, *, strict: bool = False) -> tuple[str, bytes] | None:
    """Resolve and validate a plugin's custom icon image from explicit icon_file or root icon.*."""
    if not isinstance(metadata, dict):
        metadata = {}
    try:
        if 'icon_file' in metadata and metadata['icon_file'] is not None:
            rel_path = validate_icon_relative_path(metadata['icon_file'])
            if not rel_path:
                return None
            return _read_checked_icon(package_dir, rel_path)

        for candidate in DEFAULT_ICON_NAMES:
            path = package_dir / candidate
            if path.is_symlink() or path.exists():
                return _read_checked_icon(package_dir, candidate)
        return None
    except (OSError, ValueError):
        if strict:
            raise
        return None


def icon_style(metadata, is_svg, *, strict=False):
    """Only expose validated color literals and flags, never arbitrary CSS."""
    try:
        background = metadata.get('icon_background')
        mono = metadata.get('icon_monochrome', False)
        if type(mono) is not bool:
            raise ValueError('icon_monochrome 必须为布尔值')
        if 'icon_background' in metadata:
            if not isinstance(background, str) or not re.fullmatch(r'#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?', background):
                raise ValueError('icon_background 必须为 #RGB 或 #RRGGBB')
            if mono:
                raise ValueError('icon_background 与 icon_monochrome=true 不能同时使用')
            return {'icon_background': background}
        if mono:
            if not is_svg:
                raise ValueError('icon_monochrome 仅适用于 SVG 图标')
            return {'icon_monochrome': True}
    except ValueError:
        if strict:
            raise
    return {}


def validate_manifest_icon(package, metadata):
    icon = resolve_icon_file(package, metadata, strict=True)
    icon_style(metadata, bool(icon and icon[0] == 'image/svg+xml'), strict=True)


def icon_version(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()[:24]


def icon_url(plugin_id: str, content: bytes) -> str:
    return f'/api/plugins/{quote(plugin_id, safe="@")}/icon/{icon_version(content)}'
