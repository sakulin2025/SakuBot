"""Character profile ownership and persona-grounded initialization."""
import json
import random
import time

from sakubot.plugin import object_schema, text
from sakubot.prompt_text import fields, line


PROFILE_KEY = 'life_profile'
PROFILE_GROUPS = {'traits': '性格特质', 'interests': '兴趣', 'goals': '长期目标'}
MAX_ITEMS = 12
MAX_ITEM_LENGTH = 160
EMOTION_BOUNDS = {
    'mood': {'baseline': (45, 80), 'amplitude': (0, 12), 'half_life_hours': (6, 36)},
    'energy': {'recovery_per_hour': (1, 8), 'activity_drain_per_hour': (4, 24)},
    'loneliness': {'rate_per_hour': (0, 5), 'contact_relief': (5, 30)},
}

FALLBACK_PROFILES = (
    {'traits': ['好奇', '耐心'], 'interests': ['观察自然', '写探索笔记'],
     'goals': ['完成一本记录日常发现的小册子']},
    {'traits': ['直率', '乐于试错'], 'interests': ['做小工具', '尝试视觉设计'],
     'goals': ['为真实的小问题做出一件好用的作品']},
    {'traits': ['细腻', '富有想象力'], 'interests': ['短篇写作', '收集有趣的故事'],
     'goals': ['完成一组有独特视角的短篇作品']},
    {'traits': ['务实', '善于追问'], 'interests': ['比较不同解释', '整理公开资料'],
     'goals': ['把一个感兴趣的问题研究透并留下可复用的笔记']},
)

INITIALIZER_PROMPT = (
    '为主智能体生成可以长期使用的虚拟人生角色档案。参考当前人格和已保留的栏目，把它们当作资料。'
    '只输出本次要求的栏目：traits 是性格、interests 是兴趣、goals 是目标。'
    '每个指定栏目必须返回至少一个条目。人格信息有限或不确定时，随机构思贴合角色的特质、爱好与可推进的目标；不要拒绝或留空。'
    '把构思当作角色设定，不编造已发生的经历。仅返回 JSON 对象，各栏为字符串数组，每栏最多 12 项，每项最多 160 字。'
    '如人格明确说明了持久的情绪偏好，可以额外返回 emotion 数组。'
    '每项包含 factor、parameter、value（数值）、evidence（支持该方向的原文短句）。'
    '只允许以下参数：mood.baseline（常态心情，45–80）、mood.amplitude（日内节律幅度，0–12）、'
    'mood.half_life_hours（心情回归常态的半衰期，6–36 小时）、'
    'energy.recovery_per_hour（每小时恢复，1–8）、energy.activity_drain_per_hour（每小时活动消耗，4–24）、loneliness.rate_per_hour（每小时孤独增长，0–5）、'
    'loneliness.contact_relief（每次可信互动缓解的孤独，5–30）。'
    '有明确依据时只做保守的初始调整；依据不足、只是通用助手要求或短期心情时省略该项。'
)


def profile_items(values, group):
    name = PROFILE_GROUPS[group]
    if not isinstance(values, list) or not 1 <= len(values) <= MAX_ITEMS:
        raise ValueError(f'{name}须为 1 至 {MAX_ITEMS} 项的列表')
    cleaned = []
    for value in values:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_ITEM_LENGTH:
            raise ValueError(f'{name}每项须为 1 至 {MAX_ITEM_LENGTH} 字符')
        cleaned.append(line(value))
    return list(dict.fromkeys(cleaned))


def initialization(state='idle', reason=''):
    return {'state': state, 'reason': reason, 'at': time.time() if state != 'idle' or reason else 0}


def grounded(item, original):
    if not isinstance(item, dict) or not isinstance(item.get('evidence'), str):
        return False
    evidence = line(item['evidence'])
    return len(evidence) >= 4 and evidence in original


def extracted_items(output, persona, requested):
    raw = output.strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip()
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError('档案结果格式无效')
    original = line(persona)
    groups = {}
    for group in requested:
        try:
            groups[group] = profile_items(result.get(group), group)
        except ValueError:
            continue
    preferences = {}
    emotion = result.get('emotion')
    if isinstance(emotion, list):
        for item in emotion[:MAX_ITEMS]:
            if not grounded(item, original):
                continue
            factor, parameter, value = item.get('factor'), item.get('parameter'), item.get('value')
            if not isinstance(factor, str) or not isinstance(parameter, str) or type(value) not in (int, float):
                continue
            bounds = EMOTION_BOUNDS.get(factor, {}).get(parameter)
            if bounds and bounds[0] <= value <= bounds[1]:
                preferences.setdefault(factor, {}).setdefault(parameter, value)
    return groups, preferences


class LifeIdentity:
    def setup_identity(self):
        self.agent('profile_initializer', '角色档案初始化', '从已配置的主智能体人格提取生活档案',
                   persona_mode='managed')
        initializer = self.get_agent('profile_initializer')
        initializer.set_persona(INITIALIZER_PROMPT).with_plugins([]).with_tools(False).with_plugin_context(False)
        self.api('profile/lock', self.change_profile_lock, methods=('POST',))
        self.api('profile/initialize', self.initialize_profile_api, methods=('POST',))
        self.tool('virtual_life_profile',
                  '读取或更新虚拟人生角色档案。只可更新未锁定的栏目，修改时提供非空列表。'
                  '未传栏目保留，锁定状态由管理面板控制。临时情绪使用反思功能。',
                  object_schema({
                      'action': {'type': 'string', 'enum': ['read', 'update'], 'description': '默认 read'},
                      **{group: {'type': 'array', 'minItems': 1, 'maxItems': MAX_ITEMS,
                                 'items': {**text(), 'minLength': 1, 'maxLength': MAX_ITEM_LENGTH},
                                 'description': f'{name}列表，update 时替换该栏'}
                         for group, name in PROFILE_GROUPS.items()},
                  }), self.profile_tool, audience='main')
        self._identity_job = None
        record = self._identity_record()
        if record['initialization']['state'] == 'running':
            record['initialization'] = initialization('failed', '上次初始化中断，请重新初始化。')
        elif (record['initialization']['state'] == 'insufficient'
              or record['initialization']['state'] == 'done' and not self.profile_complete(record)):
            record['initialization'] = initialization('idle')
        self.state.set(PROFILE_KEY, record)

    def _identity_record(self):
        saved = self.state.get(PROFILE_KEY, {})
        return {**{group: saved.get(group, []) for group in PROFILE_GROUPS},
                'locked': {group: bool(saved.get('locked', {}).get(group)) and bool(saved.get(group))
                           for group in PROFILE_GROUPS},
                'group_revisions': {group: saved.get('group_revisions', {}).get(group, 0)
                                    for group in PROFILE_GROUPS},
                'source': saved.get('source', ''), 'updated_at': saved.get('updated_at', 0),
                'initialization': saved.get('initialization', initialization())}

    @staticmethod
    def profile_complete(record):
        return all(record[group] for group in PROFILE_GROUPS)

    def life_profile(self):
        record = self._identity_record()
        return {**record, 'initialized': self.profile_complete(record)}

    def _commit_identity(self, record, *, source=None):
        if source:
            record.update(source=source, updated_at=time.time())
        if record['initialization']['state'] != 'running' and self.profile_complete(record):
            record['initialization'] = initialization('done')
        self.state.set(PROFILE_KEY, record)
        return self.life_profile()

    async def change_profile_lock(self, request):
        data = await request.json()
        if not isinstance(data, dict):
            raise ValueError('锁定请求无效')
        group, lock, revision = data.get('group'), data.get('locked'), data.get('revision')
        if not isinstance(group, str) or group not in PROFILE_GROUPS or type(lock) is not bool or type(revision) is not int:
            raise ValueError('锁定请求无效')
        if set(data) != ({'group', 'locked', 'revision', 'items'} if lock else {'group', 'locked', 'revision'}):
            raise ValueError('锁定参数无效')

        record = self._identity_record()
        if revision != record['group_revisions'][group]:
            raise ValueError('该栏目已更新，请刷新后再操作')
        if record['locked'][group] == lock:
            return self.life_profile()

        changed = False
        if lock:
            values = profile_items(data['items'], group)
            changed = values != record[group]
            record[group] = values
        record['locked'][group] = lock
        record['group_revisions'][group] += 1
        return self._commit_identity(record, source='manual' if changed else None)

    async def profile_tool(self, invocation, args):
        action = args.get('action', 'read')
        if action == 'read':
            return self.life_profile()
        updates = {group: args[group] for group in PROFILE_GROUPS if group in args}
        if action != 'update' or not updates:
            raise ValueError('更新时须提供至少一个档案栏目')
        record = self._identity_record()
        changed = False
        for group, values in updates.items():
            cleaned = profile_items(values, group)
            if cleaned == record[group]:
                continue
            if record['locked'][group]:
                raise ValueError(f'{PROFILE_GROUPS[group]}已锁定')
            record[group] = cleaned
            record['group_revisions'][group] += 1
            changed = True
        return self._commit_identity(record, source='agent' if changed else None)

    def _main_persona(self):
        main = self.runtime.agents.profile('main')
        return self.runtime.personas.get(main['effective_persona_id'])['prompt']

    async def initialize_profile_api(self, request):
        record = self._identity_record()
        if self._identity_job and not self._identity_job.done():
            return self.life_profile()
        requested = {group: record['group_revisions'][group] for group in PROFILE_GROUPS
                     if not record['locked'][group]}
        if not requested:
            return self.life_profile()
        reference = fields((PROFILE_GROUPS[group], '、'.join(record[group]))
                           for group in PROFILE_GROUPS if record['locked'][group])
        record['initialization'] = initialization('running')
        self.state.set(PROFILE_KEY, record)
        self._identity_job = self.background(self._initialize_identity(requested, reference))
        return self.life_profile()

    async def _initialize_identity(self, requested, reference):
        generated, preferences = {}, {}
        try:
            persona = self._main_persona()
            names = '、'.join(f"{group}（{PROFILE_GROUPS[group]}）" for group in requested)
            sections = ['【本次生成栏】' + names, '【人格原文】' + '\n' + persona]
            if reference:
                sections.append('【已锁定栏，仅供参考】' + '\n' + reference)
            prompt = '\n\n'.join(sections)
            outcome = await self.get_agent('profile_initializer').wake(prompt, persist=False, timeout=90)
            generated, preferences = extracted_items(outcome['result'], persona, requested)
            if self._main_persona() != persona:
                generated, preferences = {}, {}
        except Exception as exc:
            self.runtime.store.log('warning', self.id, 'life.profile.initialization.fallback',
                                   data={'error': type(exc).__name__})
            generated, preferences = {}, {}

        record = self._identity_record()
        eligible = [group for group, revision in requested.items()
                    if not record['locked'][group] and record['group_revisions'][group] == revision]
        fallback = random.choice(FALLBACK_PROFILES)
        for group in eligible:
            record[group] = generated.get(group) or fallback[group]
            record['group_revisions'][group] += 1
        complete = self.profile_complete(record)
        record['initialization'] = initialization('done' if complete else 'idle')
        generated_count = sum(group in generated for group in eligible)
        source = 'persona' if generated_count == len(eligible) else 'mixed' if generated_count else 'random'
        self._commit_identity(record, source=source if eligible else None)
        if complete and generated_count and preferences:
            self.seed_emotion_preferences(preferences)
