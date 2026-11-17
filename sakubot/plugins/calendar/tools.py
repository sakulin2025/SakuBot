from datetime import date
from sakubot.calendar.holidays import day_info


class CalendarTools:
    async def manage(self,action:str='list',id:str='',data:dict=None,expected_version:int=None):
        """管理日历及通用记录。所有内容持久化。使用 calendar_query 查询日程实例，calendar_data 存任意附加结构体。先查当前插件文档，不猜字段。返回对象包含id、kind、calendar_id、subscription_id、source_key、data、version、updated；list返回对象数组，delete返回deleted。

        Args:
            action(string): list/get/save/delete/record_list/record_save。save创建或全量替换日历；record_save创建或全量替换通用记录。
            id(string): get/delete/编辑提供对象ID；新增可省略。ID仅字母数字下划线冒号连字符。删除日历前须清空所属对象。
            data(object): save为{title,timezone,enabled}，默认timezone=Asia/Shanghai；record_save为{calendar_id,data:{任意业务字段}}。保留未知字段。数据源刷新不会改附加资料。
            expected_version(integer): 可选乐观锁，0表示只允许新建；使用get返回的version防止覆盖其他Agent的修改。
        """
        service=self.calendars
        if action in ('list','record_list'):return service.list('calendar' if action=='list' else 'record', (data or {}).get('calendar_id'))
        if action=='get':return service.get(id)
        if action=='delete':return service.delete(id)
        if action not in ('save','record_save'):raise ValueError('日历操作无效')
        data=data or {}
        if action=='record_save':return service.save('record',data['data'],key=id or None,calendar_id=data['calendar_id'],expected_version=expected_version)
        identifier=id or __import__('uuid').uuid4().hex
        return service.save('calendar',data,key=identifier,calendar_id=identifier,expected_version=expected_version)

    async def schedule(self,action:str='list',id:str='',calendar_id:str='personal',data:dict=None,expected_version:int=None):
        """管理日程定义和实例覆盖；不会自动唤醒或发送消息，按日程事件绑定脚本或wake。返回日程对象或对象数组；override返回版本化资料。订阅日程请使用override，避免刷新覆盖手动修改。

        Args:
            action(string): list/get/save/delete/override。override只影响某一次实例，不改系列。
            id(string): 日程ID；override为实例ID（schedule_id@YYYY-MM-DD），实例ID来自calendar_query，不猜测。
            calendar_id(string): 所属日历ID，默认personal。编辑时应与原日历一致。
            data(object): save全量内容：title(string)、description(string)、start/end(ISO日期时间或全天YYYY-MM-DD)、timezone(IANA，默认Asia/Shanghai)、all_day(bool)、category(string)、repeat:{freq:none/daily/weekly/monthly/yearly,interval:正整数,count:可选正整数,until:可选YYYY-MM-DD,weekdays:可选0周一至6周日数组,exclude:日期数组}、reminders:提前分钟整数数组、cancelled(bool)。结束时间不早于开始；全天end为不含的结束日；不设置repeat表示一次性。月/年不存在日期跳过；count含排除日期。override内容为title/start/end/cancelled等覆盖字典。
            expected_version(integer): 编辑对象或实例覆盖资料的可选版本号。
        """
        s=self.calendars
        if action=='list':return s.list('schedule',calendar_id or None)
        if action=='get':return s.get(id)
        if action=='delete':return s.delete(id)
        if action=='override':
            base,sep,day=id.rpartition('@')
            if not sep:raise ValueError('实例ID须来自日程查询结果')
            date.fromisoformat(day)
            if s.get(base)['kind']!='schedule':raise ValueError('实例所属对象不是日程')
            override=data or {}
            return s.document(id,'calendar','override',action='set',value=override,expected_version=expected_version)
        if action!='save':raise ValueError('日程操作无效')
        if id and s.get(id)['subscription_id']:raise ValueError('订阅日程请修改订阅参数或使用实例override')
        return s.save('schedule',data or {},key=id or None,calendar_id=calendar_id,expected_version=expected_version)

    async def subscription(self,action:str='list',id:str='',calendar_id:str='personal',data:dict=None,expected_version:int=None):
        """管理订阅和插件声明的订阅提供者。订阅本身不直接调用模型。sync显式更新；后台默认6小时更新。返回对象/对象数组；providers返回提供者元数据。提供者卸载后保留数据和附加资料，但其日程停止参与查询/触发，恢复提供者后重新可用。sync失败保留旧数据并记录error。

        Args:
            action(string): list/providers/get/save/delete/sync/import_ics。
            id(string): 订阅ID，新增省略。import_ics传已有快照订阅ID可更新同一快照。
            calendar_id(string): 所属日历ID，默认personal。
            data(object): save:{title,provider:从providers读取的ID,params:提供者参数字典,enabled:bool,refresh_seconds:整数默认21600最小300}。import_ics:{title,content:ICS全文}，无外部访问。支持基础VEVENT/每日周月年重复，不支持的RRULE/实例覆盖直接报错，绝不静默忽略。
            expected_version(integer): 可选版本号。
        """
        s=self.calendars
        if action=='list':return s.list('subscription',calendar_id or None)
        if action=='providers':return self.providers()
        if action=='get':return s.get(id)
        if action=='delete':return s.delete(id)
        if action=='sync':return await s.sync(id)
        if action=='import_ics':
            from sakubot.calendar.ics import parse
            data=data or {};parse(data['content'])
            row=s.save('subscription',{'title':data.get('title','ICS 导入'),'provider':'calendar.ics_snapshot','params':{'content':data['content']},'enabled':True},key=id or None,calendar_id=calendar_id,expected_version=expected_version)
            return await s.sync(row['id'])
        if action!='save':raise ValueError('订阅操作无效')
        return s.save('subscription',data or {},key=id or None,calendar_id=calendar_id,expected_version=expected_version)

    async def states(self,action:str='list',id:str='',calendar_id:str='personal',data:dict=None,value:str='',expected_version:int=None):
        """管理状态定义与当前值。状态须先定义可选值才能变动；订阅的状态提供者按时间自动切换，也可手动set。状态变动发出calendar.state.changed事件，不产生日程。返回状态对象或对象数组；对象data含title、values:{值:标题}、current、previous、since:Unix秒、next_change:ISO或null。

        Args:
            action(string): list/get/save/delete/set。save创建或全量替换定义；set切换当前值。
            id(string): 状态对象ID；新增可省略。
            calendar_id(string): 所属日历ID，默认personal。
            data(object): save为{title,values:{值:标题},...}；values须为非空字典。编辑先get保留current等字段；current必须仍在values中。
            value(string): set的目标值，必须已在values中定义。
            expected_version(integer): 可选乐观锁。
        """
        s=self.calendars
        if action=='list':return s.list('state',calendar_id or None)
        if action=='get':return s.get(id)
        if action=='delete':return s.delete(id)
        if action=='set':return s.set_state(id,value)
        if action!='save':raise ValueError('状态操作无效')
        return s.save('state',data or {},key=id or None,calendar_id=calendar_id,expected_version=expected_version)

    async def data(self,action:str='get',ref:str='',namespace:str='',key:str='',value=None,expected_version:int=None):
        """读写任意日历元素的持久资料。插件和Agent共用，订阅刷新不覆盖这些资料。get返回{ref,namespace,key,value,version}，不存在value=null/version=0；list返回数组；set/merge/delete返回更新后资料。

        Args:
            action(string): get/set/merge/delete/list。merge仅顶层字典合并。
            ref(string): 对象ID（日历、日程、记录、订阅）；或day:日历ID:YYYY-MM-DD、month:日历ID:YYYY-MM、year:日历ID:YYYY；实例为schedule_id@YYYY-MM-DD；订阅子分类为category:订阅ID:分类ID。日期节点按需建立，不必逐日创建对象。
            namespace(string): 插件ID或业务命名空间，避免覆盖其他插件；calendar/override为框架实例覆盖保留空间。
            key(string): 命名空间内的键。
            value: 任意JSON值，set整体替换，merge合并字典，get/list/delete忽略。
            expected_version(integer): 可选乐观锁，0表示仅新建。
        """
        if action=='list':return self.calendars.documents(ref or None,namespace or None)
        return self.calendars.document(ref,namespace,key,action=action,value=value,expected_version=expected_version)

    async def query(self,start:str='',end:str='',calendar_id:str='',date_value:str=''):
        """查询展开后的日程实例、状态及中国节假日信息；返回{start,end,occurrences,states,holidays,subscriptions}，occurrences每项含id/schedule_id/calendar_id/subscription_id/category/title/start/end/all_day/data/version；时间带时区。states为状态对象数组，data含values/current/previous/since/next_change。holidays含known/weekend/holiday/statutory/adjusted_rest/makeup_work/workday/name/source。未知年份known=false、workday=null，不代表工作日。subscriptions含覆盖范围和错误信息。

        Args:
            start(string): 开始日期YYYY-MM-DD，默认今天；含此日。
            end(string): 结束日期YYYY-MM-DD，默认同start；含此日，最长366天。
            calendar_id(string): 可选日历ID；省略查询所有已启用日历。
            date_value(string): 可替代start/end只查询一天。
        """
        from datetime import datetime,timedelta
        from zoneinfo import ZoneInfo
        begin=date_value or start or datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat();finish=date_value or end or begin
        occurrences=self.calendars.occurrences(begin,finish,calendar_id or None)
        first=date.fromisoformat(begin);last=date.fromisoformat(finish)
        return {'start':begin,'end':finish,'occurrences':occurrences,'states':self.calendars.list('state',calendar_id or None),'holidays':[day_info(first+timedelta(days=i)) for i in range((last-first).days+1)],'subscriptions':self.calendars.list('subscription',calendar_id or None)}
