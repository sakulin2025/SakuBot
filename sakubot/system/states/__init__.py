from pathlib import Path
from sakubot.plugin import Plugin,object_schema,text

class Extension(Plugin):
    name='states'
    def setup(self):
        self.trigger_source('changed.*','系统状态变化',event_schema=object_schema({'id':text('完整状态ID'),'previous':{},'value':{},'previous_status':text('valid/unknown/unavailable'),'status':text('valid/unknown/unavailable'),'at':{'type':'number'},'version':{'type':'integer'},'by':text('更新来源')}),id_description='states.changed.<插件ID>.<状态名>，值或有效性改变才触发；相同值续期不触发')
        self.function(self.manage,name='system_state')
        self.api('catalog',self.catalog)
        self.page('manage','系统状态',Path(__file__).parent/'web/dist',icon='activity',group_id='system',order=4)
    async def start(self):self.background(self.runtime.states.loop(self))
    async def catalog(self,request):return {'items':self.runtime.states.list()}
    async def manage(self,action:str='list',id:str='',value=None,expected_version:int=None):
        """查询或更新系统状态。只读状态仅提供者可写。状态值和有效性须一起判断，unknown/unavailable不能当作不等于条件成立。返回状态dict或数组：id/owner/name/type/values/access/value/status/updated_at/expires_at/version/metadata。

        Args:
            action(string): list/get/set。
            id(string): 完整插件ID.状态名。
            value: set的新JSON值，必须满足声明类型；get/list忽略。
            expected_version(integer): 可选乐观锁。
        """
        s=self.runtime.states
        if action=='list':return s.list()
        if action=='get':return s.read(id)
        if action=='set':return s.update(id,value,by='agent',expected_version=expected_version)
        raise ValueError('操作无效')
