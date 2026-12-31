"""The small, permanent discovery and execution surface for agents."""
from sakubot.discovery import unavailable_skills
from sakubot.plugin import Plugin, ToolDisplay, object_schema, text
from sakubot.skill_search import lexical_score
from sakubot.tool_leases import lifetime_schema


class Extension(Plugin):
    name = 'skills'

    def setup(self):
        self.tool('skill_search', '按任务搜索技能，优先通过技能完成功能。mode=hybrid 默认结合关键词和语义，keyword 为简单匹配，semantic 为语义匹配；向量服务不可用时返回关键词降级说明。不可用时向用户说明 reason 和 remediation，勿索取密钥。可用时 skill_read 读取当前流程与入口。',
                  object_schema({'query': {**text('自然语言任务、名称或关键词'), 'minLength': 1, 'maxLength': 2000},
                    'mode': {'type': 'string', 'enum': ['keyword', 'semantic', 'hybrid']},
                    'limit': {'type': 'integer', 'minimum': 1, 'maximum': 20}}, ('query',)), self.search, exposure='core', display=ToolDisplay('搜索技能'))
        self.tool('skill_read', '读取技能当前正文、附属文件索引、functions 函数及参数定义。先阅读流程，再用 skill_tool 直接调用，无需 tool_load；available=false 表示后端不可用或未授权。读取不执行。',
                  object_schema({'id': text('完整技能 ID，如 office.documents、qweather.usage')}, ('id',)), self.read, exposure='core',
                  display=ToolDisplay('读取技能', icon='star',
                                      matched=lambda args, target: f"读取技能「{target['name']}」" if target else None))
        self.tool('skill_read_file', '按行读取技能参考资料或脚本；path 相对于技能目录，读取不执行。',
                  object_schema({'id': text('完整技能 ID'), 'path': text('技能内相对路径'),
                    'offset': {'type': 'integer', 'minimum': 0}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 500}}, ('id', 'path')),
                  self.read_file, exposure='core', display=ToolDisplay('读取技能文件'))
        self.tool('skill_tool', '统一调用技能函数，不需要 tool_load，也不把技能函数分别暴露给模型。先 skill_search、skill_read 取得 functions 的函数名与参数，再传 skill、func、args。直接执行后端，遵守当前 Agent 权限；失败或结果未知不自动重放。',
                  object_schema({'skill': text('完整技能 ID，如 qweather.usage'), 'func': text('functions 中的实际函数名'),
                    'args': {'type': 'object', 'additionalProperties': True, 'description': '该技能函数的参数，采用 skill_read 返回的 parameters'}}, ('skill', 'func')),
                  self.skill_tool, exposure='core', display=ToolDisplay('调用技能函数', icon='star'))
        self.tool('tool_search', '按插件或 MCP 服务器搜索工具组，返回组 ID、用途、工具数量和相关技能，不逐个搜索函数。ready=false 时说明原因和恢复步骤，勿索取密钥。query 留空浏览；技能函数直接 skill_tool，无需加载工具组。',
                  object_schema({'query': {**text('插件、设备、服务名或用途，可留空'), 'maxLength': 2000},
                    'type': {'type': 'string', 'enum': ['plugin', 'mcp']}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 30}}),
                  self.tool_search, audience='main', exposure='core', display=ToolDisplay('搜索工具组'))
        self.tool('tool_load', '按插件或 MCP 服务器将当前授权工具的定义整组提供给后续模型请求，用于按需了解参数并缩小上下文。type、id 使用 tool_search 返回值，不接受单个函数名。lifetime 默认 wake，支持30m、1h、2h、today（下一次系统时区的当地时间零点），定时呈现状态跨轮保存，不因使用续期。加载与到期只影响定义注入；已知名称和参数的已注册工具可直接调用，无需先加载，执行权限仍实时复核。技能函数直接 skill_tool。',
                  object_schema({'type': {'type': 'string', 'enum': ['plugin', 'mcp']}, 'id': text('实际插件 ID 或 MCP server_id'), 'lifetime': lifetime_schema()}, ('type', 'id')),
                  self.tool_load, audience='main', exposure='core',
                  display=ToolDisplay('加载工具组', icon='package', matched=self.load_label))
        self.tool('skill_list', '兼容的技能分页目录；日常任务优先 skill_search 检索，再 skill_read 阅读。',
                  object_schema({'query': text(), 'offset': {'type': 'integer', 'minimum': 0},
                    'limit': {'type': 'integer', 'minimum': 1, 'maximum': 100}}), self.list)

    @staticmethod
    def load_label(args, target):
        if target:
            kind = '插件' if target['type'] == 'plugin' else 'MCP'
            return f"加载{kind}「{target['name']}」"
        return None

    def visible(self, invocation):
        return self.runtime.registry.visible_plugin_ids(invocation)

    async def search(self, invocation, args):
        result = await self.runtime.skills.searcher.search(
            args['query'], self.visible(invocation), extra=unavailable_skills(self.runtime, invocation),
            mode=args.get('mode', 'hybrid'), limit=args.get('limit', 5))
        # Semantic lookup may have awaited a provider while permissions or availability changed.
        current = {row['id']: row for row in self.runtime.skills.catalog(self.visible(invocation))
                   + unavailable_skills(self.runtime, invocation)}
        result['items'] = [{**current[row['id']], **{k: v for k, v in row.items() if k.endswith('score')}}
                           for row in result['items'] if row['id'] in current]
        result['total'] = min(result['total'], len(current))
        result['has_more'] = result['total'] > len(result['items'])
        return result

    async def list(self, invocation, args):
        query = args.get('query', '').casefold()
        rows = [row for row in self.runtime.skills.catalog(self.visible(invocation)) + unavailable_skills(self.runtime, invocation)
                if not query or lexical_score(query, row['id'], row['name'], row['description'], row['keywords']) > 0]
        offset, limit = args.get('offset', 0), args.get('limit', 20)
        return {'items': rows[offset:offset + limit], 'total': len(rows), 'has_more': offset + limit < len(rows)}

    async def read(self, invocation, args):
        for row in unavailable_skills(self.runtime, invocation):
            if row['id'] == args['id']:
                return row
        return self.runtime.skills.read(args['id'], self.visible(invocation), invocation=invocation)

    async def read_file(self, invocation, args):
        return self.runtime.skills.read_file(args['id'], args['path'], args.get('offset', 0), args.get('limit', 200), self.visible(invocation))

    async def skill_tool(self, invocation, args):
        return await self.runtime.skills.call(invocation, args['skill'], args['func'], args.get('args', {}))

    async def tool_search(self, invocation, args):
        self.runtime.tool_access.require_main(invocation)
        from sakubot.tool_groups import catalog
        return catalog(self.runtime, invocation, query=args.get('query', '').strip(),
                       kind=args.get('type', ''), limit=args.get('limit', 5))

    async def tool_load(self, invocation, args):
        self.runtime.tool_access.require_main(invocation)
        from sakubot.tool_groups import load
        return await load(self.runtime, invocation, args['type'], args['id'], args.get('lifetime', 'wake'))
