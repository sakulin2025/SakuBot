"""Occurrence projection and single-instance overrides, separate from definitions."""
from sakubot.local_time import local_zone
from datetime import date,timedelta
from zoneinfo import ZoneInfo
from .recurrence import expand,dt

FIELDS={'title','description','start','end','cancelled','reminders','visible'}


def validate_override(definition,value):
    if not isinstance(value,dict) or set(value)-FIELDS:raise ValueError('实例覆盖只支持title/description/start/end/cancelled/reminders')
    if 'visible' in value and type(value['visible']) is not bool:raise ValueError('visible须为布尔值')
    zone=ZoneInfo(definition.get('timezone',local_zone().key))
    for key in ('start','end'):
        if key in value:dt(value[key],zone)
    if 'cancelled' in value and type(value['cancelled']) is not bool:raise ValueError('cancelled须为布尔值')
    if any(type(x) is not int or not 0<=x<=525600 for x in value.get('reminders',[])):raise ValueError('提醒分钟数无效')
    return value


def project(row,begin,finish,overrides):
    base={item['id']:item for item in expand(row,begin,finish)}
    prefix=row['id']+'@'
    for key,override in overrides.items():
        if not key.startswith(prefix):continue
        validate_override(row['data'],override)
        if key not in base and not override.get('cancelled') and ('start' in override or 'end' in override):
            original=date.fromisoformat(key[len(prefix):])
            base.update((item['id'],item) for item in expand(row,original,original) if item['id']==key)
    result=[]
    zone=ZoneInfo(row['data'].get('timezone',local_zone().key))
    lower=dt(begin.isoformat(),zone);upper=dt((finish+timedelta(days=1)).isoformat(),zone)
    for key,item in base.items():
        override=overrides.get(key,{})
        if override.get('cancelled'):continue
        value={**item,**{k:v for k,v in override.items() if k in ('title','start','end')}}
        value['data']={**item['data'],**override}
        value['visible']=value['data'].get('visible',True)
        start=dt(value['start'],zone);end=dt(value['end'],zone)
        if end<start:raise ValueError('实例结束时间不能早于开始时间')
        value['start']=start.isoformat();value['end']=end.isoformat()
        if start<upper and (end>lower or start==end==lower):result.append(value)
    return result
