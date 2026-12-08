from pathlib import Path
from sakubot.plugin import Plugin,object_schema,text

class Extension(Plugin):
    name='states'
    def setup(self):
        from sakubot.states.manual import restore
        restore(self.runtime.states)
        self.trigger_source('changed.*', '系统状态变化', event_schema=object_schema({
            'id': text('完整状态ID'),
            'previous': {'description': '之前的值。values_omitted 为 true 时省略。'},
            'value': {'description': '新的值。values_omitted 为 true 时省略。'},
            'previous_status': text('valid/unknown/unavailable'),
            'status': text('valid/unknown/unavailable'),
            'at': {'type': 'number', 'description': '变化发生时间，Unix 秒。'},
            'version': {'type': 'integer'},
            'by': text('更新来源'),
            'values_omitted': {'type': 'boolean', 'description': '事件大小超出投递预算时为 true。'},
            'history_seq': {'type': 'integer', 'description': '原始状态历史记录序号，值省略时提供。'},
        }), id_description='states.changed.<插件ID>.<状态名>，值或有效性改变才触发；相同值续期不触发')
        self.skill_function(self.manage,name='system_state', skill='system-state', tool_exposure='internal')
        self.api('catalog',self.catalog)
        self.page('manage','系统状态',Path(__file__).parent/'web/dist',icon='activity',group_id='system',order=4)
    async def start(self):self.background(self.runtime.states.loop(self))
    async def catalog(self,request):return {'items':self.runtime.states.list()}
    async def manage(self,action:str='list',id:str='',value=None,expected_version:int=None,definition:dict=None):
        """查询或更新系统状态。只读状态仅提供者可写。状态值和有效性须一起判断，unknown/unavailable不能当作不等于条件成立。返回状态dict或数组：id/owner/name/type/values/access/value/status/updated_at/expires_at/version/metadata。

        Args:
            action(string): list/get/set/create/update/delete。create/update/delete仅管理手动表项。
            id(string): 完整插件ID.状态名。
            value: set的新JSON值，必须满足声明类型；get/list忽略。
            expected_version(integer): 可选乐观锁。
            definition(object): create/update的名称name、类型type、枚举values、minimum、maximum、description、可选value；更新提供expected_version。
        """
        s=self.runtime.states
        if action=='list':return s.list()
        if action=='get':return s.read(id)
        if action=='set':return s.update(id,value,by='agent',expected_version=expected_version)
        if action in ('create','update'):
            from sakubot.states.manual import save
            if action=='update' and not id:raise ValueError('请提供状态 ID')
            return save(s,definition or {},id if action=='update' else '')
        if action=='delete':
            from sakubot.states.manual import delete
            return delete(s,id)
        raise ValueError('操作无效')
