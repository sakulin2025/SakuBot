"""Versioned official pricing state; no balance/model network calls."""
from datetime import datetime,time,timedelta
from zoneinfo import ZoneInfo
from sakubot.calendar.holidays import day_info,ARRANGEMENTS
from sakubot.calendar.recurrence import dt

SOURCE='https://api-docs.deepseek.com/zh-cn/quick_start/pricing/'
VERSION='deepseek-pricing-2026-11-17'
STATE_ID='deepseek_pricing'
ZONE=ZoneInfo('Asia/Shanghai')


def periods(day,policy='statutory'):
    if policy not in ('statutory','arrangement'):raise ValueError('节假日口径须为statutory或arrangement')
    info=day_info(day)
    if not info['known']:return None
    off=day.weekday()>=5 or info['statutory' if policy=='statutory' else 'holiday']
    ranges=[('off_peak',0,24)] if off else [('off_peak',0,9),('peak',9,12),('off_peak',12,14),('peak',14,18),('off_peak',18,24)]
    midnight=datetime.combine(day,time(),ZONE)
    return [{'category':kind,'start':(midnight+timedelta(hours=start)).isoformat(),'end':(midnight+timedelta(hours=end)).isoformat(),'holiday':info,'holiday_policy':policy,'source':SOURCE,'rule_version':VERSION} for kind,start,end in ranges]


def upcoming(now,policy,category):
    for offset in range(15):
        future=periods(now.date()+timedelta(days=offset),policy)
        if future is None:break
        change=next((row['start'] for row in future if dt(row['start'],ZONE)>now and row['category']!=category),None)
        if change:return change
    return None


def coverage():
    return {'coverage_start':str(min(ARRANGEMENTS))+'-01-01','coverage_end':str(max(ARRANGEMENTS))+'-12-31','source':SOURCE,'version':VERSION}


def evaluate(subscription,now):
    policy=subscription['data'].get('params',{}).get('holiday_policy','statutory')
    rows=periods(now.date(),policy)
    if rows is None:return None
    item=next(row for row in rows if dt(row['start'],ZONE)<=now<dt(row['end'],ZONE))
    return {'value':item['category'],'next_change':upcoming(now,policy,item['category']),**coverage()}


def register(plugin):
    plugin.state_provider('peak_periods','DeepSeek 峰谷状态',evaluate,
        parameters={'type':'object','properties':{
            'state_id':{'type':'string','default':STATE_ID,'description':'目标状态对象ID，须事先定义peak/off_peak可选值'},
            'holiday_policy':{'type':'string','enum':['statutory','arrangement'],'default':'statutory','description':'statutory按官网法定节假日字面口径；arrangement包括整个官方放假区间。调休周末始终空闲。'}},'required':['state_id'],'additionalProperties':False})
    service=plugin.calendars
    service.ensure_state(STATE_ID,'DeepSeek 计费时段',{'peak':'高峰','off_peak':'空闲'})
    full=plugin.id+'.peak_periods'
    for sub in service.list('subscription'):
        if sub['data'].get('provider')!=full:continue
        count=service.withdraw_schedules(sub['id'])
        if count:plugin.runtime.store.log('info',plugin.id,'calendar.peak_schedules_withdrawn',data={'count':count})
        params=sub['data'].get('params',{})
        if params.get('state_id')!=STATE_ID or 'categories' in params:
            service.save('subscription',{**sub['data'],'params':{'state_id':STATE_ID,'holiday_policy':params.get('holiday_policy','statutory')}},key=sub['id'],calendar_id=sub['calendar_id'])
    plugin.function(current,name='deepseek_pricing_period')


async def current(at:str='',holiday_policy:str='statutory'):
    """查询DeepSeek官方API的高峰/空闲时段及下次边界，不请求余额、不消耗模型额度、不改变模型。返回known/category/start/end/next_change/holiday_policy/source/rule_version；未知年份只返回known=false，不推断价格。

    Args:
        at(string): 可选ISO日期时间，默认现在；不带时区按Asia/Shanghai。
        holiday_policy(string): statutory（默认）按法定假日；arrangement按完整放假区间。周六日始终空闲，即使调休补班。工作日9-12、14-18高峰，其余空闲。边界和官方调价以官网为准。
    """
    now=dt(at,ZONE) if at else datetime.now(ZONE)
    rows=periods(now.date(),holiday_policy)
    if rows is None:return {'known':False,'at':now.isoformat(),'source':SOURCE,'rule_version':VERSION}
    item=next(row for row in rows if dt(row['start'],ZONE)<=now<dt(row['end'],ZONE))
    return {'known':True,'at':now.isoformat(),**item,'next_change':upcoming(now,holiday_policy,item['category']),'models':['deepseek-flash','deepseek-v4-pro']}