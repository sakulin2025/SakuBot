from datetime import datetime
from zoneinfo import ZoneInfo
from sakubot.plugin import Plugin
from .tools import CalendarTools
from .triggers import register
from sakubot.calendar import holidays,ics
from sakubot.calendar.schedules import schedule_page


class Extension(CalendarTools,Plugin):
    name='calendar'

    def setup(self):
        self.calendars.ensure_calendar('personal','个人日历')
        self.calendar_provider('china_holidays','中国节假日',holidays.generate,
            parameters={'type':'object','properties':{'categories':{'type':'array','items':{'type':'string','enum':['holiday','statutory','adjusted_rest','makeup_work','weekend']},'default':['holiday','makeup_work'],'description':'订阅类别：放假、法定假日、调休休息、补班、周末'}},'additionalProperties':False},
            categories=['holiday','statutory','adjusted_rest','makeup_work','weekend'])
        self.calendar_provider('ics_url','ICS 订阅',ics.generate,parameters={'type':'object','properties':{'url':{'type':'string','description':'HTTP/HTTPS ICS 地址'}},'required':['url'],'additionalProperties':False},categories=['ics'])
        self.calendar_provider('ics_snapshot','ICS 导入',lambda sub,a,b:ics.parse(sub['data']['params']['content']),parameters={'type':'object','properties':{'content':{'type':'string','description':'UTF-8 ICS 全文'}},'required':['content'],'additionalProperties':False},categories=['ics'])
        for name,method in [('calendar_manage',self.manage),('calendar_schedule',self.schedule),('calendar_subscription',self.subscription),('calendar_data',self.data),('calendar_query',self.query)]:self.skill_function(method,name=name, skill='usage', tool_exposure='internal')
        self.api('state',self.page_state)
        self.api('schedules', self.page_schedules)
        self.api('action',self.page_action,methods=('POST',))
        register(self)
        if not self.state.get('china_holidays_preinstalled'):
            try:self.calendars.get('china_holidays')
            except ValueError:
                self.calendars.save('subscription',{'title':'中国节假日','provider':'calendar.china_holidays','params':{'categories':['holiday','makeup_work']},'enabled':True,'refresh_seconds':21600},key='china_holidays',calendar_id='personal')
            self.state.set('china_holidays_preinstalled',True)

    async def start(self):
        from sakubot.calendar.scheduler import run
        self.background(run(self))

    def providers(self):
        return [{k:v for k,v in row.items() if k not in ('generate','evaluate')} for row in self.calendars.providers.values()]

    async def page_state(self,request):
        now=datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
        begin=request.query_params.get('start',now);end=request.query_params.get('end',begin)
        calendar_id=request.query_params.get('calendar_id') or None
        return {'objects':self.calendars.list(),'providers':self.providers(),'occurrences':[row for row in self.calendars.occurrences(begin,end,calendar_id) if row.get('visible',True)],'documents':self.calendars.documents(),'today':now}

    async def page_action(self,request):
        payload=await request.json();tool=payload.pop('tool')
        if tool not in ('calendar_manage','calendar_schedule','calendar_subscription','calendar_data','calendar_query'):raise ValueError('日历操作无效')
        return await self.call_tool(tool,payload)

    async def page_schedules(self, request):
        params = request.query_params
        try:
            page = int(params.get('page', '1'))
        except ValueError:
            raise ValueError('页码无效') from None
        result = schedule_page(self.calendars, page=page, calendar_id=params.get('calendar_id') or None,
                               query=params.get('query', ''), include_cancelled=params.get('include_cancelled') == 'true',
                               start=params.get('start', ''), end=params.get('end', ''))
        return {**result, 'calendars': self.calendars.list('calendar')}
