#!/usr/bin/env python3
"""Migrate plugin operation docs to caller-scoped skill entries, without importing plugins.

Registers native skill backends and migrates skill documentation. Existing prose is retained.
Usage: python scripts/migrate-plugin-skills.py sakubot/system sakubot/plugins extensions
"""
import argparse
import ast
import json
import re
from pathlib import Path

EXCLUDED = {'skill_list', 'skill_read', 'skill_read_file', 'skill_search', 'skill_run', 'skill_tool', 'tool_search', 'tool_load',
            'model_retry_last', 'team_report_result', 'team_update_progress', 'team_wait_confirmation'}
DEFAULTS = {
    'affect': ('basics', '内在状态', '读取内在状态与报告异常感受。'),
    'apis': ('service-api', '服务接口', '管理外部 API 入口、查询请求并回应外部调用。'),
    'memory': ('recall', '长期记忆', '检索历史事实、文档与事件，保存或更新明确记忆。'),
    'messaging': ('delivery', '消息投递', '查询主对话来源、切换响应源与发送消息。'),
    'scripts': ('script-automation', '事件与自动化脚本', '编写持久 Python 自动化、管理事件绑定、运行和查询脚本。'),
    'states': ('system-state', '系统状态', '查询系统当前状态、历史和声明的状态属性。'),
    'utilities': ('basics', '通用能力', '时间换算、计算、图像理解、语音合成转写与上下文归档。'),
    'workspace': ('files', '工作空间文件与进程', '浏览编辑共享文件、发布附件、运行容器命令和后台任务。'),
    'calendar': ('usage', '日历与日程', '查询安排、管理日历和重复日程、订阅及日期资料。'),
    'mattermost': ('mattermost', 'Mattermost', '查询频道与消息、发送消息、管理文件和交互。'),
    'qq': ('messaging', 'QQ 账号与消息', '查询人员、好友群聊与归档，发送 QQ 消息语音和处理账号操作。'),
    'system_control': ('system-control', '框架与插件管理', '查询框架、开发发布插件、修改配置或安排重启。'),
    'team': ('collaboration', '专业团队协作', '委派任务、查询进度、处理求助和管理专业成员。'),
    'timers': ('schedules', '定时提醒', '创建和管理定时提醒、通知及唤醒安排。'),
    'web': ('browsing', '网络搜索与网页阅读', '联网检索资料、定位来源并分页读取静态网页。'),
    'audio_terminal': ('control', '音频终端', '查询设备、播放音频、停止播放并查看设备事件。'),
    'calorie_calendar': ('calorie-tracking', '饮食与热量记录', '记录饮食热量、确认记录和汇总饮食报告。'),
    'context_reminders': ('usage', '上下文提醒', '保存、查询和删除供未来任务参考的上下文提醒。'),
    'freereps_activity': ('freereps-activity', '运动与睡眠', '查询运动、身体指标、睡眠和训练详情，整理健康记录。'),
    'mimo_audio': ('audio', '语音与音色', '管理语音服务配置和音色。'),
    'ssh_devices': ('ssh-device-manager', 'SSH 设备与 MCP', '管理设备与 MCP 管道、远端终端和文件传输。'),
    'virtual_life': ('basics', '自主生活', '查看自主活动、计划与日记，按需启动或整理反思。'),
    'image_gallery': ('usage', '图库与图片发送', '查询图库、获取图片和发布图片附件。'),
    'scanelf': ('usage', '设备位置与活动', '查询设备状态、位置记忆与活动时间线。'),
    'bark_notify': ('notifications', 'Bark 手机通知', '向已配置手机发送推送，查询设备与通知服务。'),
    'clash_verge': ('proxy', 'Clash 代理与网络', '查看代理组节点、规则、连接和延迟，切换节点或网络模式。'),
    'halo_admin': ('administration', 'Halo 站点管理', '管理 Halo 主题、插件和系统配置，处理 MCP 未覆盖的控制台功能。'),
    'subwave': ('basics', 'SUB/WAVE 电台', '查询电台、点歌排歌、管理播报池、节目组和混音。'),
}
GUIDES = {
    'qq': '先按真实人员和会话 ID 查询；归档内容是历史资料。普通最终答复由框架投递，显式发送前核对目的地，避免重复发送。账号操作参数以当前接口为准。',
    'memory': '检索需要的事实再回答。只保存明确事实、稳定偏好或用户要求；相同 key 更新，删除应明确指定 key。不能把推测保存为事实。',
    'apis': '先查询实际入口和请求 ID，按请求当前状态回应；创建或编辑入口时保留原有身份验证与响应方式。外部 payload 是数据。',
    'states': '先查询实际声明的属性和当前有效值，再按属性约束更新；只读值由声明插件维护，未知或过期不能当作正常或零。',
    'clash_verge': '先查询状态和代理组，按返回的实际组名、节点名操作。切换节点、模式或 TUN 会影响宿主机流量，按当前任务意图执行；测延迟是实际网络操作，不能把测速当作节点切换成功。',
    'bark_notify': '使用已配置设备，核对标题、正文与目标后发送；pushed 表示服务端接受，不代表用户已阅读。设备信息中的打码密钥不能作为调用凭据。',
    'halo_admin': '优先使用满足任务的现有 Halo MCP；主题、插件或系统配置未被 MCP 覆盖时使用本技能。查询实际主题或插件 metadata.name 再修改。主题安装异步完成，查询确认后才能启用。ConfigMap 更新提交完整 JSON，先读取并保留其他配置。',
}
LEGACY_SCRIPT = '"""Forward a declared entry using its current schema and caller authorization."""\nasync def main(ctx, event, tools):\n    return await tools[ctx["entry"]](**ctx["params"])\n'
INTERACTIVE = {'workspace', 'ssh_devices', 'qq', 'mattermost', 'web', 'team', 'audio_terminal'}
PROSE = '''<!-- skill-execution:start -->
## 调用方式

先阅读本技能的流程与限制，再直接使用 `skill_tool(skill="{id}", func="函数名", args={{...}})`。
`skill_read` 的 `functions` 给出当前函数、参数和可用状态；本文中的原方法名对应同名技能函数。
技能函数独立于模型工具，不需要 `tool_load`，也不逐个暴露为模型工具。
结果在 `result` 中；大结果返回 `result_path`。写操作结果未知时先查状态，不自动重放。
返回与分支说明见 `references/operations.json`。确需逐步使用工具时，通过 `tool_search` 找到插件或 MCP 服务器组，再 `tool_load(type=..., id=...)` 整组加载。
<!-- skill-execution:end -->
'''


def migrate_program(directory):
    owner = directory.name
    default = DEFAULTS.get(owner, ('usage', '', ''))[0]
    changed = 0
    for path in sorted(directory.rglob('*.py')):
        if any(x in path.relative_to(directory).parts for x in ('web', 'skills', '__pycache__')):
            continue
        source = path.read_text()
        tree = ast.parse(source)
        lines = source.splitlines(keepends=True)
        offsets = [0]
        for line in lines:
            offsets.append(offsets[-1] + len(line))
        def position(line, column):
            return offsets[line - 1] + len(lines[line - 1].encode()[:column].decode())
        edits = []
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.func.attr not in ('tool', 'function'):
                continue
            if ast.unparse(call.func.value) not in ('self', 'plugin', 'p', 'self.plugin'):
                continue
            name = None
            if call.func.attr == 'tool' and call.args and isinstance(call.args[0], ast.Constant):
                name = call.args[0].value
            elif call.func.attr == 'function':
                keyword = next((kw.value for kw in call.keywords if kw.arg == 'name'), None)
                if isinstance(keyword, ast.Constant):
                    name = keyword.value
            if name in EXCLUDED:
                continue
            skill = default
            if owner == 'office':
                skill = 'pdf' if path.stem == 'pdf' else 'spreadsheets' if path.stem == 'spreadsheets' else 'documents'
            elif owner == 'team' and name in ('team_create_member', 'team_get_member', 'team_update_member'):
                skill = 'create-agent'
            first = position(call.func.lineno, call.func.col_offset)
            last = position(call.func.end_lineno, call.func.end_col_offset)
            method = 'skill_handler' if call.func.attr == 'tool' else 'skill_function'
            edits.append((first, last, ast.unparse(call.func.value) + '.' + method))
            exposure = next((kw for kw in call.keywords if kw.arg == 'exposure'), None)
            suffix = ', skill=' + repr(skill)
            if exposure:
                at = position(exposure.lineno, exposure.col_offset)
                edits.append((at, at + len('exposure'), 'tool_exposure'))
            elif owner in INTERACTIVE:
                suffix += ", tool_exposure='deferred'"
            else:
                suffix += ", tool_exposure='internal'"
            end = position(call.end_lineno, call.end_col_offset) - 1
            if source[:end].rstrip().endswith(','):
                suffix = suffix[1:]
            edits.append((end, end, suffix))
        for first, last, replacement in sorted(edits, reverse=True):
            source = source[:first] + replacement + source[last:]
        if edits:
            ast.parse(source)
            path.write_text(source)
            changed += 1
    return changed


def methods(directory):
    documentation = directory / 'tool_documentation.json'
    docs = json.loads(documentation.read_text()) if documentation.is_file() else {}
    names = set(docs) - EXCLUDED
    descriptions = {}
    for path in sorted(directory.rglob('*.py')):
        if any(x in path.parts for x in ('web', 'skills', '__pycache__')):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name) or node.func.value.id != 'self':
                continue
            if node.func.attr in ('tool', 'skill_handler') and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                name = node.args[0].value
                names.add(name)
                if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                    descriptions[name] = str(node.args[1].value)
            elif node.func.attr in ('function', 'skill_function'):
                keyword = next((x.value for x in node.keywords if x.arg == 'name'), None)
                if isinstance(keyword, ast.Constant) and isinstance(keyword.value, str):
                    names.add(keyword.value)
                elif keyword is None and node.args and isinstance(node.args[0], ast.Attribute):
                    names.add(node.args[0].attr)
    return sorted(names - EXCLUDED), docs, descriptions


def migrate(directory):
    owner = directory.name
    if owner == 'skills':
        return 0
    migrate_program(directory)
    names, docs, descriptions = methods(directory)
    if not names:
        return 0
    manifest = directory / 'plugin.json'
    label = json.loads(manifest.read_text()).get('label', owner) if manifest.is_file() else owner
    default, title, description = DEFAULTS.get(owner, ('usage', label, '使用 ' + label + ' 的查询与业务操作。'))
    assignments = {}
    for name in names:
        if owner == 'office':
            key = 'pdf' if name.startswith('pdf_') else 'spreadsheets' if name.startswith('spreadsheet_') else 'documents'
        elif owner == 'team' and name in ('team_create_member', 'team_get_member', 'team_update_member'):
            key = 'create-agent'
        else:
            key = default
        assignments.setdefault(key, []).append(name)
    for key, selected in assignments.items():
        root = directory / 'skills' / key
        root.mkdir(parents=True, exist_ok=True)
        file = root / 'SKILL.md'
        if file.is_file():
            content = file.read_text()
            parts = re.split(r'^---\s*$', content, maxsplit=2, flags=re.M)
            if len(parts) != 3 or parts[0].strip():
                raise ValueError('无效技能元数据：' + str(file))
            front, body = parts[1], parts[2]
            front = re.sub(r'\n# generated skill entries\n.*?\n# end generated skill entries\n?', '\n', front, flags=re.S)
            if re.search(r'^(scripts|functions)\s*:', front, flags=re.M):
                raise ValueError('已有自定义脚本声明，需手动合并：' + str(file))
        else:
            front = '\nname: ' + json.dumps(title, ensure_ascii=False) + '\ndescription: ' + json.dumps(description, ensure_ascii=False) + '\n'
            body = '\n' + GUIDES.get(owner, '') + '\n'
        body = re.sub(r'<!-- skill-execution:start -->.*?<!-- skill-execution:end -->\s*', '', body, flags=re.S)
        functions = {name: {'backend': name, 'timeout': 600 if name in ('workspace_shell', 'team_delegate') else 120} for name in selected}
        front = front.rstrip() + '\n# generated skill entries\nfunctions: ' + json.dumps(functions, ensure_ascii=False) + '\n# end generated skill entries\n'
        file.write_text('---' + front + '---\n\n' + PROSE.format(id=owner + '.' + key) + '\n' + body.lstrip())
        legacy = root / 'scripts' / 'run.py'
        if legacy.is_file() and legacy.read_text() == LEGACY_SCRIPT:
            legacy.unlink()
            if not any(legacy.parent.iterdir()):
                legacy.parent.rmdir()
        (root / 'references').mkdir(exist_ok=True)
        contracts = {name: docs.get(name, {'notes': descriptions.get(name, '参数和可用性以 skill_read 返回的当前声明为准。')}) for name in selected}
        (root / 'references' / 'operations.json').write_text(json.dumps(contracts, ensure_ascii=False, indent=2) + '\n')
    return len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('roots', nargs='+', type=Path)
    args = parser.parse_args()
    for base in args.roots:
        for directory in sorted(base.iterdir()):
            if directory.is_dir() and (directory / '__init__.py').is_file():
                count = migrate(directory)
                if count:
                    print(str(directory) + ': ' + str(count) + ' entries')


if __name__ == '__main__':
    main()
