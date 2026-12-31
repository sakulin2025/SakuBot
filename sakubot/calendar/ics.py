"""Basic, explicit ICS import. Unsupported recurrence rules fail rather than drift."""
from sakubot.local_time import local_zone
from datetime import datetime,timedelta
from io import StringIO, TextIOWrapper
import re
from tempfile import TemporaryFile

DAYS={'MO':0,'TU':1,'WE':2,'TH':3,'FR':4,'SA':5,'SU':6}


def unfold(lines):
    parts = []
    for raw in lines:
        line = raw.rstrip('\r\n')
        if parts and line.startswith((' ', '\t')):
            parts.append(line[1:])
            continue
        if parts:
            yield ''.join(parts)
        parts = [line]
    if parts:
        yield ''.join(parts)


def parse(content):
    if not isinstance(content, str):
        raise ValueError('ICS内容须为文本')
    with StringIO(content, newline=None) as source:
        return parse_lines(source)


def parse_lines(lines):
    rows=[];event=None;nested=0
    for line in unfold(lines):
        if line=='BEGIN:VEVENT':event={};nested=0;continue
        if event is not None and line.startswith('BEGIN:'):
            nested+=1;continue
        if nested:
            if line.startswith('END:'):nested-=1
            continue
        if line=='END:VEVENT':
            if not event or 'DTSTART' not in event:raise ValueError('ICS事件缺少DTSTART')
            def value(key):
                raw,params=event[key][0]
                if re.fullmatch(r'\d{8}',raw):return datetime.strptime(raw,'%Y%m%d').date().isoformat(),True,params.get('TZID',local_zone().key)
                if not re.fullmatch(r'\d{8}T\d{6}Z?',raw):raise ValueError('ICS时间格式不支持')
                return datetime.strptime(raw.rstrip('Z'),'%Y%m%dT%H%M%S').isoformat()+('+00:00' if raw.endswith('Z') else ''),False,params.get('TZID',local_zone().key)
            start,all_day,zone=value('DTSTART')
            end=value('DTEND')[0] if 'DTEND' in event else (datetime.fromisoformat(start)+timedelta(days=1 if all_day else 0)).isoformat()
            if 'RDATE' in event or 'EXRULE' in event:raise ValueError('ICS RDATE/EXRULE暂不支持')
            if 'DURATION' in event:raise ValueError('ICS DURATION请先转换为DTEND')
            data={'title':event.get('SUMMARY',[('',{})])[0][0].replace('\\n','\n').replace('\\,',','),'description':event.get('DESCRIPTION',[('',{})])[0][0].replace('\\n','\n'),'start':start,'end':end,'timezone':zone,'all_day':all_day,'reminders':[], 'category':'ics'}
            if 'RRULE' in event:
                rule=dict(pair.split('=',1) for pair in event['RRULE'][0][0].split(';'))
                if set(rule)-{'FREQ','INTERVAL','UNTIL','COUNT','BYDAY'}:raise ValueError('ICS包含暂不支持的重复规则，请简化后导入')
                freq=rule.get('FREQ','').lower()
                if freq not in ('daily','weekly','monthly','yearly'):raise ValueError('ICS重复频率不支持')
                repeat={'freq':freq,'interval':int(rule.get('INTERVAL',1))}
                if 'COUNT' in rule:repeat['count']=int(rule['COUNT'])
                if 'UNTIL' in rule:
                    raw=rule['UNTIL'];repeat['until']=datetime.strptime(raw[:8],'%Y%m%d').date().isoformat()
                    if 'T' in raw:repeat['until_at']=datetime.strptime(raw.rstrip('Z'),'%Y%m%dT%H%M%S').isoformat()+('+00:00' if raw.endswith('Z') else '')
                if 'BYDAY' in rule:
                    if freq!='weekly' or any(day not in DAYS for day in rule['BYDAY'].split(',')):raise ValueError('ICS仅支持每周BYDAY')
                    repeat['weekdays']=[DAYS[day] for day in rule['BYDAY'].split(',')]
                data['repeat']=repeat
            if 'RECURRENCE-ID' in event:raise ValueError('ICS实例覆盖暂不支持，请单独导入')
            if 'EXDATE' in event:
                data.setdefault('repeat',{'freq':'none'})['exclude']=[datetime.strptime(raw[:8],'%Y%m%d').date().isoformat() for text,_ in event['EXDATE'] for raw in text.split(',')]
            if event.get('STATUS',[('',{})])[0][0]=='CANCELLED':data['cancelled']=True
            uid=event.get('UID',[(None,{})])[0][0]
            if not uid:raise ValueError('ICS事件缺少稳定UID')
            rows.append({'source_key':uid,'data':data});event=None;continue
        if event is not None and ':' in line:
            header,text=line.split(':',1);parts=header.split(';');params=dict(item.split('=',1) for item in parts[1:] if '=' in item)
            event.setdefault(parts[0],[]).append((text,params))
    if event is not None:raise ValueError('ICS内容不完整')
    if not rows:raise ValueError('ICS中没有可导入事件')
    return {'items':rows,'coverage_start':'0001-01-01','coverage_end':'9999-12-31','version':'ics','source':'ICS'}


async def generate(subscription,begin,end):
    import httpx
    from urllib.parse import urlsplit
    url=subscription['data'].get('params',{}).get('url','')
    parsed=urlsplit(url)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password:raise ValueError('请提供HTTP/HTTPS订阅URL')
    with TemporaryFile() as content:
        async with httpx.AsyncClient(timeout=30,trust_env=False,follow_redirects=False) as client:
            async with client.stream('GET',url) as response:
                if response.status_code!=200:raise ValueError('ICS订阅HTTP '+str(response.status_code))
                async for chunk in response.aiter_bytes():
                    content.write(chunk)
        content.seek(0)
        with TextIOWrapper(content, encoding='utf-8-sig') as source:
            try:
                result = parse_lines(source)
            except UnicodeDecodeError:
                raise ValueError('ICS订阅须使用UTF-8编码') from None
    result['source'] = url
    return result
