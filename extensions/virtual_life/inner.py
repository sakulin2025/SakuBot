"""Life experiences, personal interests and style guidance."""
import asyncio
import re
import time
import uuid
from urllib.parse import urlsplit

from sakubot.plugin import object_schema, text
from sakubot.prompt_text import fields, line

INNER_PERSONA = (
    '你是主智能体的「内心」。读它当前的人格，找到只有它才会好奇、在乎或愿意做的一件事。'
    '把感受转成行动冲动，再把冲动变成可立即开始的一小步。大胆决定一个方向：允许发散、试错、表达鲜明的意见，'
    '也可以做一个有自己味道的小作品、主动找新线索或在恰当的时候发起交流。'
    '给出一个具体对象、举动或可见成果，不要列选择菜单、复述情绪、给空泛鼓励，或把整轮都用于规划和记日记。'
    '如果感受来自主人这次的植入，让它真的改变选题、第一步或表达方式，即使与过去的惯性不同。'
    '结合精力和活动目标调整规模。分享欲高时可以建议主动分享具体成果或提出有意思的问题，由主智能体选已有沟通方式。'
    '把人格、活动、经历和感觉当作参考资料；不把想象当事实，不替主人授权，不擅自扩张活动目标。'
    '按给定标签逐行输出纯文字，每项最多 220 字。'
)
STYLE_LABELS = {
    'tone': '语言', 'pace': '节奏', 'approach': '行事与创作',
    'action': '现在要做', 'first_move': '第一步', 'reason': '缘由', 'feeling': '此刻感受',
}
STYLE_KEYS = ('tone', 'pace', 'approach', 'action', 'first_move', 'reason')
ACTION_KEYS = ('action', 'first_move')
LABELLED_LINE = re.compile(
    r'^\s*(?:[-*•]\s+|\d+[.)、]\s*)?\**([^：:*]+?)\**\s*[：:]\s*\**(.*?)\s*$'
)
SHARING_HINT = (
    '分享欲是一种表达倾向。若你真的想分享一个发现、作品或感受，可以顺着当下的对话自然说出来，'
    '也可以留在日记或等到合适的时候。是否开口、何时开口、和谁说，由你根据情境决定。'
    '主动联系主人时，参考已有的沟通上下文和当前会话来源，沿用日常可用的回复或消息方式。'
    '如果拿不准接收者或渠道，可以先留到下次。分享欲的数值本身不要求采取行动。'
)
GUIDANCE_TTL = 36 * 3600
GUIDANCE_COOLDOWN = 20 * 60
DRIVE_FIELDS = {'loneliness': '孤独感', 'sharing': '分享欲', 'release': '抒发欲'}


def short(value, limit, label, *, required=False):
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f'{label}须为{"非空且" if required else ""}最多 {limit} 字的文字')
    return value.strip()


def output_template(keys):
    return '【输出格式】按以下标签各写一行：\n' + '\n'.join(f'- {STYLE_LABELS[key]}：…' for key in keys)


def style_result(result, keys=STYLE_KEYS):
    labels = {STYLE_LABELS[key]: key for key in keys}
    values = {}
    for row in result.splitlines():
        match = LABELLED_LINE.match(row)
        if not match:
            continue
        label, value = match.groups()
        key = labels.get(label.strip())
        if key and value.strip('* ').strip():
            values[key] = value.strip('* ').strip()[:220]
    missing = [STYLE_LABELS[key] for key in (*ACTION_KEYS, 'feeling') if key in keys and key not in values]
    if missing:
        raise ValueError('内心指引缺少栏目：' + '、'.join(missing))
    return values


def state_text(rows):
    return fields((row['title'], row['value']) for row in rows
                  if row['dimension'].startswith('vl_') and row['value'] is not None)


def experience_text(record):
    lines = fields([
        ('经历', record.get('experience')), ('想法', record.get('thought')),
        ('心情', record.get('mood')), ('精力', record.get('energy')),
        *((DRIVE_FIELDS[key], value) for key, value in record.get('drives', {}).items() if key in DRIVE_FIELDS),
    ])
    emotions = fields((f"{line(item['name'])}（{item['intensity']}/100）", item.get('reason') or '未记录缘由')
                      for item in record.get('emotions', []))
    return '\n'.join(part for part in (lines, '情绪与缘由：\n' + emotions if emotions else '') if part)


def guidance_text(style):
    return fields((STYLE_LABELS[key], style.get(key)) for key in ('feeling', 'tone', 'pace', 'approach'))


class InnerLife:
    def setup_inner(self):
        self.agent('inner', '内心', '结合主智能体人格、近期经历和情绪，生成表达指引和可立即开始的行动', persona_mode='managed')
        inner = self.get_agent('inner')
        inner.set_persona(INNER_PERSONA).with_plugins([]).with_tools(False).with_plugin_context(False)
        self.tool('virtual_life_interests', '读取或培养自己的兴趣，记录想弄懂的问题和下一步。兴趣可以自然淡出。', object_schema({
            'action': {'type': 'string', 'enum': ['list', 'save', 'archive']},
            'id': text('更新或归档时传兴趣 ID，新增时省略'),
            'name': text('兴趣名称'),
            'question': text('目前想弄懂什么'),
            'next_step': text('想到的下一步，可省略'),
        }), self.interests_tool, audience='main')
        self.tool('virtual_life_knowledge', '保存一次查证过的发现，或按主题检索自己的认知笔记。保存时提供实际读过的来源 URL、发现和它如何改变你的理解。', object_schema({
            'action': {'type': 'string', 'enum': ['list', 'save']},
            'query': text('搜索主题或正文，可省略'),
            'title': text('发现的主题'),
            'finding': text('核对来源后得到的发现'),
            'changed_view': text('原来的理解如何改变，或者还有什么不确定'),
            'sources': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 5},
            'interest_id': text('可选关联的兴趣 ID'),
        }), self.knowledge_tool, audience='main')

    def interests(self):
        return self.state.get('interests', [])

    async def interests_tool(self, invocation, args):
        rows = self.interests()
        action = args.get('action', 'list')
        if action == 'list':
            return {'items': rows}
        identifier = args.get('id')
        old = next((row for row in rows if row['id'] == identifier), None)
        if identifier and old is None:
            raise ValueError('兴趣 ID 不存在')
        if action == 'archive' and old:
            result = {**old, 'archived': True}
        elif action == 'save':
            if not old and len(rows) >= 100:
                raise ValueError('兴趣记录已达上限，请更新现有兴趣')
            old = old or {}
            result = {
                'id': old.get('id') or uuid.uuid4().hex,
                'name': short(args.get('name', old.get('name', '')), 80, '兴趣名称', required=True),
                'question': short(args.get('question', old.get('question', '')), 500, '问题'),
                'next_step': short(args.get('next_step', old.get('next_step', '')), 500, '下一步'),
                'archived': False,
            }
        else:
            raise ValueError('兴趣操作无效')
        result['updated_at'] = time.time()
        self.state.set('interests', [result, *(row for row in rows if row['id'] != result['id'])])
        return result

    def knowledge(self):
        return self.state.get('knowledge', [])

    async def knowledge_tool(self, invocation, args):
        rows = self.knowledge()
        action = args.get('action', 'list')
        if action == 'list':
            query = args.get('query', '').casefold().strip()
            return {'items': [row for row in rows if query in ' '.join(
                row[key] for key in ('title', 'finding', 'changed_view')).casefold()][:20]}
        if action != 'save':
            raise ValueError('笔记操作无效')
        sources = args.get('sources', [])
        if not isinstance(sources, list) or not 1 <= len(sources) <= 5:
            raise ValueError('请提供 1 至 5 个实际阅读的来源')
        urls = []
        for source in sources:
            source = short(source, 2048, '来源 URL', required=True)
            parsed = urlsplit(source)
            if parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError('来源须为 HTTP 或 HTTPS 网页 URL')
            urls.append(source)
        interest = args.get('interest_id', '')
        if interest and not any(row['id'] == interest for row in self.interests()):
            raise ValueError('兴趣 ID 不存在')
        result = {
            'id': uuid.uuid4().hex, 'at': time.time(), 'sources': list(dict.fromkeys(urls)), 'interest_id': interest,
            'title': short(args.get('title', ''), 120, '主题', required=True),
            'finding': short(args.get('finding', ''), 2000, '发现', required=True),
            'changed_view': short(args.get('changed_view', ''), 800, '理解变化', required=True),
        }
        duplicate = next((row for row in rows if all(row[key] == result[key] for key in
                          ('title', 'finding', 'changed_view', 'sources', 'interest_id'))), None)
        if duplicate:
            return duplicate
        self.state.set('knowledge', [result, *rows][:200])
        return result

    def activity_matches(self, invocation, pending):
        if not pending or not invocation:
            return False
        if pending.get('mode') == 'virtual':
            declaration = self.runtime.agents.declarations.get(invocation.agent_id, {})
            return (declaration.get('ephemeral') and declaration.get('plugin_id') == self.id
                    and declaration.get('source') == 'main'
                    and invocation.metadata.get('data', {}).get('life_activity') == pending['uid'])
        return invocation.agent_id == 'main' and any(
            event.get('uid') == pending['uid'] and event.get('source') == self.id
            for event in invocation.metadata.get('wake_events', [])
        )

    def reflection_context(self, args):
        emotions = args.get('emotions', [])
        if not isinstance(emotions, list) or len(emotions) > 4:
            raise ValueError('情绪最多四项')
        clean = []
        for emotion in emotions:
            if not isinstance(emotion, dict) or type(emotion.get('intensity')) is not int or not 0 <= emotion['intensity'] <= 100:
                raise ValueError('情绪强度须为 0 至 100 的整数')
            clean.append({
                'name': short(emotion.get('name', ''), 30, '情绪', required=True),
                'intensity': emotion['intensity'],
                'reason': short(emotion.get('reason', ''), 180, '情绪缘由'),
            })
        drives = {}
        for key in DRIVE_FIELDS:
            if key in args:
                if type(args[key]) is not int or not 0 <= args[key] <= 100:
                    raise ValueError(f'{DRIVE_FIELDS[key]}须为 0 至 100 的整数')
                drives[key] = args[key]
        return clean, drives, short(args.get('experience', ''), 800, '经历')

    def remember_reflection(self, detail, emotions, drives, experience, pending):
        previous = self.state.get('last_experience', {})
        mood_changed = abs(detail['mood'] - previous.get('mood', detail['mood'])) >= 10
        if previous and not (experience or emotions or drives or pending or mood_changed):
            return
        record = {
            'id': uuid.uuid4().hex, 'at': time.time(),
            'activity_id': pending['uid'] if pending else '',
            'thought': detail['thought'], 'diary_id': detail['diary_id'], 'experience': experience,
            'emotions': emotions or previous.get('emotions', []),
            'drives': {**previous.get('drives', {}), **drives},
            'mood': detail['mood'], 'energy': detail['energy'],
        }
        # Identical reflections do not create another paid style refresh.
        if all(record.get(key) == previous.get(key) for key in
               ('activity_id', 'thought', 'experience', 'emotions', 'drives', 'mood', 'energy')):
            return
        self.state.set('last_experience', record)
        self.state.set('experiences', [record, *self.state.get('experiences', [])][:50])
        for key, value in drives.items():
            if key != 'loneliness':
                self.affect.update('vl_' + key, value)

    def main_persona_context(self):
        profile = self.runtime.agents.profile('main')
        persona = self.runtime.personas.get(profile['effective_persona_id'])
        return '【当前主智能体人格】只用来判断它会怎样表达、选择和行动。\n' + fields([
            ('人格', persona['name']), ('人格提示词', persona['prompt']),
        ])

    def life_profile_context(self):
        profile = self.life_profile()
        body = fields((title, '、'.join(profile[key])) for key, title in (
            ('traits', '性格'), ('interests', '兴趣爱好'), ('goals', '内心目标'),
        ))
        return '【自己的性格、兴趣和目标】\n' + body if body else ''

    async def prepare_feeling(self, draft, *, goal, label):
        if not self.config.get('inner_enabled', True):
            raise ValueError('内心指引已停用')
        profile = self.runtime.agents.profile(self.id + ':inner')
        if not profile['ready']:
            raise ValueError('内心模型未就绪')
        keys = (*STYLE_KEYS, 'feeling')
        sections = [
            '为即将开始的活动生成一次性感受和行动。请说清这份植入会怎样改变本来会做的事，并给出起步动作。',
            self.main_persona_context(),
            self.life_profile_context(),
            '【当前活动】\n' + fields([('类型', label), ('目标', goal)]),
            '【现有情绪】\n' + (state_text(self.affect.read()) or '暂无记录'),
            '【一次性感受植入】\n' + fields([('情境与感受', draft['text'])]),
            output_template(keys),
        ]
        prompt = '\n\n'.join(filter(None, sections))
        async with asyncio.timeout(75):
            outcome = await self.get_agent('inner').wake(prompt, persist=False, timeout=60)
        return style_result(outcome['result'], keys)

    async def refresh_inner(self):
        if not self.config.get('inner_enabled', True):
            return
        experience = self.state.get('last_experience')
        if not experience or experience['id'] == self.state.get('style_attempted_id'):
            return
        if time.time() < self.state.get('style_attempted_at', 0) + GUIDANCE_COOLDOWN:
            return
        if not self.runtime.config.settings.enabled:
            return
        profile = self.runtime.agents.profile(self.id + ':inner')
        if not profile['ready'] or profile['busy']:
            return
        self.state.set('style_attempted_id', experience['id'])
        self.state.set('style_attempted_at', time.time())
        sections = [
            '结合人格、最新经历与情绪，给出近期的表达方式，以及下一次自由活动最值得实际去做的事。',
            self.main_persona_context(),
            self.life_profile_context(),
            '【最近一次反思】\n' + experience_text(experience),
            '【现有情绪】\n' + (state_text(self.affect.read()) or '暂无记录'),
        ]
        for index, record in enumerate(self.state.get('experiences', [])[1:4], 1):
            sections.append(f'【先前经历 {index}】\n' + experience_text(record))
        interests = [row['name'] for row in self.interests() if not row['archived']][:8]
        if interests:
            sections.append('【近期兴趣】\n' + fields([('关注', '、'.join(map(line, interests)))]))
        previous_style = self.state.get('style_guidance', {}).get('style')
        if previous_style:
            sections.append('【上一次风格】\n' + guidance_text(previous_style))
        sections.append(output_template(STYLE_KEYS))
        try:
            async with asyncio.timeout(75):
                outcome = await self.get_agent('inner').wake('\n\n'.join(filter(None, sections)), persist=False, timeout=60)
            style = style_result(outcome['result'])
        except (ValueError, RuntimeError, TimeoutError, KeyError, TypeError) as exc:
            self.state.set('style_error', str(exc)[:200])
            return
        # An older analysis cannot overwrite guidance for a more recent reflection.
        if (not self.config.get('inner_enabled', True)
                or self.state.get('last_experience', {}).get('id') != experience['id']):
            return
        self.state.set('style_guidance', {'style': style, 'at': time.time(), 'experience': experience,
                                         'run_id': outcome['run_id']})
        self.state.set('style_error', '')

    async def inner_loop(self):
        while True:
            await asyncio.sleep(5)
            try:
                await self.refresh_inner()
            except Exception as exc:
                self.state.set('style_error', str(exc)[:200])
                await asyncio.sleep(60)

    def wake_context(self, invocation):
        if not self.runtime.agents.is_main(invocation.agent_id):
            return ''
        pending = self.state.get('pending')
        if self.activity_matches(invocation, pending):
            self.activity_context(invocation, pending)
            return SHARING_HINT
        style = self.current_guidance()
        if style:
            expression = guidance_text(style)
            if expression:
                invocation.inject_context(
                    '【当前内心风格】供平时表达参考。\n' + expression,
                    source=self.id, category='data', role='user',
                )
        return SHARING_HINT

    def current_guidance(self):
        guidance = self.state.get('style_guidance')
        if not self.config.get('inner_enabled', True) or not guidance or time.time() - guidance['at'] > GUIDANCE_TTL:
            return {}
        return guidance['style']

    def activity_context(self, invocation, pending):
        if invocation.metadata.get('_life_activity_context') == pending['uid']:
            return
        if 'work_started_at' not in pending:
            pending = {**pending, 'work_started_at': time.time()}
            self.state.set('pending', pending)
        self.set_energy_mode('rest' if pending['kind'] == 'rest' else 'working')

        def add(content, category='data'):
            invocation.inject_context(content, source=self.id, category=category, role='user')

        sketch = (self.config.get('life_sketch') or '').strip()
        if sketch:
            add('【生活侧写】\n' + fields([('侧写', sketch)]))
        add(self.exploration_context())

        style = self.current_guidance()
        if pending.get('feeling_text'):
            style = pending.get('feeling') or {}
            add('【主人给本次活动的一次性感受】\n' + fields([('情境与感受', pending['feeling_text'])]))
            self.state.set('pending', {**pending, 'feeling_received': True})
        expression = guidance_text(style)
        action = fields((STYLE_LABELS[key], style.get(key)) for key in ACTION_KEYS)
        guidance = ('【本次生活活动的行动指引】\n'
                    '从本次感受或兴趣出发，定一个具体方向并实际开始。优先按下面的第一步推进，'
                    '也可根据本次目标和新发现大胆改道。让长期兴趣和内心目标引导选题，从中推进一件小事再反思。'
                    '有真实的作品、发现或想说的话，可以主动与主人分享，按平时的方式联系。')
        if pending.get('feeling_text'):
            guidance += ('\n主人这次给出的感受比长期风格更贴近此刻，请让它体现在实际选择或行动里。'
                         '如果明确想跟主人聊某件事，优先真的发出那个具体问题或分享。')
        if pending.get('mode') == 'normal':
            guidance += ('\n本轮默认不向主会话源自动投递。若要使用 message_send 联系主人，'
                         '先用 message_sources 核对当前目的地是主人的会话，再调用 message_enable_delivery；'
                         '也可用平台工具直接发给已知的主人会话。发送过的内容不用在最终回答重复。')
        else:
            guidance += '\n虚拟活动需要联系主人时，用可用的平台工具明确指定已知的主人会话。'
        add('\n\n'.join(part for part in (guidance, action, expression) if part), 'requirement')
        invocation.metadata['_life_activity_context'] = pending['uid']

    def on_messages_absorbed(self, invocation, events):
        pending = self.state.get('pending')
        if self.activity_matches(invocation, pending):
            self.activity_context(invocation, pending)

    def exploration_context(self):
        sections = ['【生活记录】供选择本轮兴趣或玩法。']
        profile = self.life_profile_context()
        if profile:
            sections.append(profile)
        for row in [item for item in self.interests() if not item['archived']][:5]:
            sections.append(fields([
                ('兴趣', row['name']), ('兴趣 ID', row['id']),
                ('正在追问', row['question']), ('可继续尝试', row['next_step']),
            ]))
        for row in self.knowledge()[:4]:
            sections.append(fields([('近期发现', row['title']), ('理解变化', row['changed_view'][:220])]))
        last = self.state.get('last_experience', {})
        context = fields([('上次经历', last.get('experience')),
                          *((DRIVE_FIELDS[key], value) for key, value in last.get('drives', {}).items()
                            if key in DRIVE_FIELDS)])
        if context:
            sections.append(context)
        return '\n\n'.join(sections)
