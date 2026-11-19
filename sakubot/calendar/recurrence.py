"""Date-local recurrence expansion; stored objects remain ordinary dictionaries."""
from datetime import date,datetime,timedelta,time
from zoneinfo import ZoneInfo


def dt(value,zone):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def validate(data):
    if 'visible' in data and type(data['visible']) is not bool:raise ValueError('visible须为布尔值')
    zone=ZoneInfo(data.get('timezone','Asia/Shanghai'))
    start=dt(data['start'],zone)
    end=dt(data.get('end',data['start']),zone)
    if end<start:raise ValueError('结束时间不能早于开始时间')
    repeat=data.get('repeat') or {}
    if repeat.get('freq','none') not in ('none','daily','weekly','monthly','yearly'):raise ValueError('重复类型无效')
    if type(repeat.get('interval',1)) is not int or repeat.get('interval',1)<1:raise ValueError('重复间隔须为正整数')
    if repeat.get('count') is not None and (type(repeat['count']) is not int or repeat['count']<1):raise ValueError('重复次数须为正整数')
    if repeat.get('until'):date.fromisoformat(repeat['until'])
    if repeat.get('until_at'):dt(repeat['until_at'],zone)
    if any(type(day) is not int or day not in range(7) for day in repeat.get('weekdays',[])):raise ValueError('星期须为0至6')
    for day in repeat.get('exclude',[]):date.fromisoformat(day)
    if any(type(minutes) is not int or not 0<=minutes<=525600 for minutes in data.get('reminders',[])):raise ValueError('提醒分钟数须为0至525600')
    return start,end


def expand(row,begin,finish):
    data=row['data']
    start,end=validate(data)
    if data.get('cancelled'):return []
    repeat=data.get('repeat') or {}
    freq=repeat.get('freq','none');interval=repeat.get('interval',1)
    stop=min(finish,date.fromisoformat(repeat['until'])) if repeat.get('until') else finish
    day=start.date();count=0;result=[]
    if not repeat.get('count') and freq!='none':day=max(day,begin-timedelta(days=(end-start).days+1))
    # Start from the definition to keep COUNT semantics stable, never from the view window.
    while day<=stop:
        delta=(day-start.date()).days
        months=(day.year-start.year)*12+day.month-start.month
        matches=(freq=='none' and delta==0) or (freq=='daily' and delta%interval==0) or (freq=='weekly' and ((day-start.date()+timedelta(days=start.weekday())).days//7)%interval==0 and day.weekday() in repeat.get('weekdays',[start.weekday()])) or (freq=='monthly' and months%interval==0 and day.day==start.day) or (freq=='yearly' and (day.year-start.year)%interval==0 and (day.month,day.day)==(start.month,start.day))
        if matches:
            count+=1
            if repeat.get('count') and count>repeat['count']:break
            current=datetime.combine(day,start.timetz()).replace(tzinfo=start.tzinfo)
            if repeat.get('until_at') and current>dt(repeat['until_at'],start.tzinfo):break
            occurrence_end=current+(end-start)
            if day.isoformat() not in repeat.get('exclude',[]) and (occurrence_end.date()>begin or (occurrence_end.date()==begin and (occurrence_end.time()!=time(0) or occurrence_end==current))):
                result.append({'id':row['id']+'@'+day.isoformat(),'schedule_id':row['id'],'calendar_id':row['calendar_id'],
                    'subscription_id':row.get('subscription_id',''),'category':data.get('category',''),
                    'title':data.get('title',''),'start':current.isoformat(),'end':occurrence_end.isoformat(),
                    'all_day':data.get('all_day',False),'data':data,'version':row['version']})
        if freq=='none':break
        day+=timedelta(days=1)
    return result
