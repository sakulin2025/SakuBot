"""Shared calendar objects and namespaced documents backed by the framework DB."""
import asyncio
import hashlib
import json
import re
import time
import uuid
from datetime import date,timedelta
from .recurrence import expand,validate
from sakubot.store import encode


class CalendarService:
    def __init__(self,runtime):
        self.runtime=runtime;self.db=runtime.store.db;self.providers={};self.sync_locks={}
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS calendar_objects(id TEXT PRIMARY KEY,kind TEXT NOT NULL,calendar_id TEXT NOT NULL,subscription_id TEXT NOT NULL DEFAULT '',source_key TEXT NOT NULL DEFAULT '',data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS calendar_kind ON calendar_objects(kind,calendar_id,subscription_id);
        CREATE UNIQUE INDEX IF NOT EXISTS calendar_source_key ON calendar_objects(subscription_id,source_key) WHERE subscription_id!='';
        CREATE TABLE IF NOT EXISTS calendar_documents(ref TEXT NOT NULL,namespace TEXT NOT NULL,key TEXT NOT NULL,data TEXT NOT NULL,version INTEGER NOT NULL,updated REAL NOT NULL,PRIMARY KEY(ref,namespace,key));
        CREATE TABLE IF NOT EXISTS calendar_outbox(id TEXT PRIMARY KEY,topic TEXT NOT NULL,data TEXT NOT NULL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS calendar_fired(id TEXT PRIMARY KEY,at REAL NOT NULL);
        ''')

    def get(self,key):
        row=self.db.execute('SELECT * FROM calendar_objects WHERE id=?',(key,)).fetchone()
        if not row:raise ValueError('日历对象不存在：'+str(key))
        result=dict(row);result['data']=json.loads(result['data']);return result

    def list(self,kind=None,calendar_id=None,subscription_id=None):
        rows=self.db.execute('SELECT * FROM calendar_objects WHERE (? IS NULL OR kind=?) AND (? IS NULL OR calendar_id=?) AND (? IS NULL OR subscription_id=?) ORDER BY updated,id',(kind,kind,calendar_id,calendar_id,subscription_id,subscription_id)).fetchall()
        return [{**dict(row),'data':json.loads(row['data'])} for row in rows]

    def ensure_calendar(self,key,title,**extra):
        try:return self.get(key)
        except ValueError:return self.save('calendar',{'title':title,'timezone':'Asia/Shanghai',**extra},key=key,calendar_id=key)

    def ensure_state(self,key,title,values,calendar_id='personal'):
        try:return self.get(key)
        except ValueError:return self.save('state',{'title':title,'values':values,'current':'','next_change':None},key=key,calendar_id=calendar_id)

    def set_state(self,key,value,*,at=None,next_change=None):
        row=self.get(key)
        if row['kind']!='state':raise ValueError('对象不是状态')
        if value not in row['data']['values']:raise ValueError('状态值未定义：'+str(value))
        data=row['data'];now=time.time() if at is None else at
        if data.get('current')==value and data.get('next_change')==next_change:return row
        changed=data.get('current')!=value
        updated={**data,'current':value,'next_change':next_change}
        if changed:updated.update(previous=data.get('current',''),since=now)
        with self.db:
            self.db.execute('UPDATE calendar_objects SET data=?,version=version+1,updated=? WHERE id=?',(encode(updated),time.time(),key))
            if changed:self.emit('state.changed.'+row['calendar_id']+'.'+key,{'state_id':key,'calendar_id':row['calendar_id'],'value':value,'previous':data.get('current',''),'at':now,'next_change':next_change})
        return self.get(key)

    def withdraw_schedules(self,subscription_id):
        # Bulk provider-kind migration; attached documents are retained, no per-object events.
        with self.db:
            return self.db.execute("DELETE FROM calendar_objects WHERE kind='schedule' AND subscription_id=?",(subscription_id,)).rowcount

    def emit(self,topic,payload,uid=None):
        if len(encode(payload).encode())>240000:
            payload=json.loads(encode(payload))
            for field in ('object','occurrence'):
                if field in payload:
                    payload[field]['data']={'_omitted':True}
                    if 'title' in payload[field]:payload[field]['title']=payload[field]['title'][:1000]
            payload['payload_truncated']=True
        self.db.execute('INSERT OR IGNORE INTO calendar_outbox VALUES (?,?,?,?)',(uid or uuid.uuid4().hex,topic,encode(payload),time.time()))

    def _save(self,kind,data,*,key=None,calendar_id='',subscription_id='',source_key='',expected_version=None):
        key=key or uuid.uuid4().hex
        if not re.fullmatch(r'[A-Za-z0-9_:-]{1,160}',key):raise ValueError('对象ID格式无效')
        old=self.db.execute('SELECT * FROM calendar_objects WHERE id=?',(key,)).fetchone()
        version=old['version'] if old else 0
        if old and (old['kind']!=kind or old['calendar_id']!=calendar_id):raise ValueError('对象类型或所属日历不能直接改变')
        if expected_version is not None and expected_version!=version:raise ValueError('对象版本已变化，请重新读取')
        if not isinstance(data,dict):raise ValueError('对象内容须为字典')
        if kind not in ('calendar','schedule','record','subscription','state'):raise ValueError('对象类型无效')
        if old:
            subscription_id=subscription_id or old['subscription_id']
            source_key=source_key or old['source_key']
        if kind=='subscription':
            if not data.get('provider'):raise ValueError('请选择订阅提供者')
            if not isinstance(data.get('params',{}),dict):raise ValueError('订阅参数须为字典')
            if type(data.get('refresh_seconds',21600)) is not int or data.get('refresh_seconds',21600)<300:raise ValueError('更新间隔不能少于300秒')
        if kind=='calendar':
            from zoneinfo import ZoneInfo
            ZoneInfo(data.get('timezone','Asia/Shanghai'))
        elif kind in ('schedule','record','subscription','state'):
            parent=self.get(calendar_id)
            if parent['kind']!='calendar':raise ValueError('所属对象不是日历')
            if kind=='schedule':validate(data)
            if kind=='state':
                values=data.get('values')
                if not isinstance(values,dict) or not values or any(not isinstance(k,str) or not k or not isinstance(v,str) for k,v in values.items()):raise ValueError('状态可选值须为非空字典：值→标题')
                if data.get('current') and data['current'] not in values:raise ValueError('当前状态值未在可选值中定义')
        self.db.execute('INSERT INTO calendar_objects VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated,subscription_id=excluded.subscription_id,source_key=excluded.source_key',(key,kind,calendar_id,subscription_id,source_key,encode(data),version+1,time.time()))
        result=self.get(key)
        self.emit(('schedule.' if kind=='schedule' else 'object.')+('updated.' if old else 'created.')+calendar_id+'.'+key,{'object':result})
        return result

    def save(self,kind,data,**kwargs):
        with self.db:return self._save(kind,data,**kwargs)

    def delete(self,key):
        row=self.get(key)
        if row['kind']=='calendar' and self.db.execute('SELECT 1 FROM calendar_objects WHERE calendar_id=? AND id!=? LIMIT 1',(key,key)).fetchone():raise ValueError('请先清理日历中的对象和订阅')
        with self.db:
            if row['kind']=='subscription':
                self.db.execute('UPDATE calendar_objects SET data=json_set(data,\'$.cancelled\',json(\'true\')) WHERE subscription_id=?',(key,))
            self.db.execute('DELETE FROM calendar_objects WHERE id=?',(key,))
            self.emit(('schedule.cancelled.' if row['kind']=='schedule' else 'object.deleted.')+row['calendar_id']+'.'+key,{'object':row})
        return {'deleted':key}

    def reference(self,calendar_id,kind='day',value=''):
        self.get(calendar_id)
        if kind not in ('day','month','year'):raise ValueError('日期节点须为day/month/year')
        parsed=date.fromisoformat(value if kind=='day' else value+'-01' if kind=='month' else value+'-01-01')
        canonical=parsed.isoformat() if kind=='day' else parsed.strftime('%Y-%m') if kind=='month' else str(parsed.year)
        if canonical!=value:raise ValueError('日期节点格式无效')
        return kind+':'+calendar_id+':'+value

    def document(self,ref,namespace,key,*,value=None,action='get',expected_version=None):
        if not all(isinstance(x,str) and x for x in (ref,namespace,key)):raise ValueError('ref、namespace和key不能为空')
        old=self.db.execute('SELECT * FROM calendar_documents WHERE ref=? AND namespace=? AND key=?',(ref,namespace,key)).fetchone()
        if action=='get':return {'ref':ref,'namespace':namespace,'key':key,'value':json.loads(old['data']) if old else None,'version':old['version'] if old else 0}
        if expected_version is not None and expected_version!=(old['version'] if old else 0):raise ValueError('资料已更新，请重新读取')
        if namespace=='calendar' and key=='override' and action in ('set','merge'):
            from .instances import validate_override
            base,sep,day=ref.rpartition('@')
            if not sep:raise ValueError('实例ID须来自日程查询结果')
            date.fromisoformat(day)
            row=self.get(base)
            if row['kind']!='schedule':raise ValueError('对象不是日程')
            effective={**(json.loads(old['data']) if old else {}),**value} if action=='merge' and isinstance(value,dict) else value
            validate_override(row['data'],effective)
            candidates=expand(row,date.fromisoformat(day),date.fromisoformat(day))
            instance=next((item for item in candidates if item['id']==ref),None)
            if not instance:raise ValueError('实例不属于当前重复规则')
            from .recurrence import dt
            from zoneinfo import ZoneInfo
            zone=ZoneInfo(row['data'].get('timezone','Asia/Shanghai'))
            if dt(effective.get('end',instance['end']),zone)<dt(effective.get('start',instance['start']),zone):raise ValueError('实例结束时间不能早于开始时间')
        with self.db:
            if action=='delete':self.db.execute('DELETE FROM calendar_documents WHERE ref=? AND namespace=? AND key=?',(ref,namespace,key))
            elif action in ('set','merge'):
                if action=='merge':
                    if not isinstance(value,dict):raise ValueError('merge需要字典')
                    previous=json.loads(old['data']) if old else {}
                    if not isinstance(previous,dict):raise ValueError('已有资料不是字典')
                    value={**previous,**value}
                self.db.execute('INSERT INTO calendar_documents VALUES (?,?,?,?,?,?) ON CONFLICT(ref,namespace,key) DO UPDATE SET data=excluded.data,version=excluded.version,updated=excluded.updated',(ref,namespace,key,encode(value),(old['version'] if old else 0)+1,time.time()))
            else:raise ValueError('资料操作无效')
            self.emit('data.changed',{'ref':ref,'namespace':namespace,'key':key,'action':action})
        return self.document(ref,namespace,key)

    def documents(self,ref=None,namespace=None):
        return [{'ref':row['ref'],'namespace':row['namespace'],'key':row['key'],'value':json.loads(row['data']),'version':row['version']} for row in self.db.execute('SELECT * FROM calendar_documents WHERE (? IS NULL OR ref=?) AND (? IS NULL OR namespace=?) ORDER BY ref,namespace,key',(ref,ref,namespace,namespace))]

    def occurrences(self,start,end,calendar_id=None):
        begin=date.fromisoformat(start);finish=date.fromisoformat(end)
        if not 0<=(finish-begin).days<=366:raise ValueError('查询范围须为0至366天')
        result=[]
        parents={row['id']:row for row in self.list('calendar')}
        subscriptions={row['id']:row for row in self.list('subscription')}
        overrides={row['ref']:row['value'] for row in self.documents(namespace='calendar') if row['key']=='override'}
        for row in self.list('schedule',calendar_id):
            parent=parents[row['calendar_id']]
            if parent['data'].get('enabled',True) is False:continue
            if row['subscription_id']:
                sub=subscriptions.get(row['subscription_id'])
                if not sub:continue
                if not sub['data'].get('enabled',True) or sub['data'].get('provider') not in self.providers:continue
            from .instances import project
            result.extend(project(row,begin,finish,overrides))
        from datetime import datetime
        return sorted(result,key=lambda row:datetime.fromisoformat(row['start']).timestamp())

    def provider(self,owner,key,name,generate,parameters=None,categories=(),kind='schedule',evaluate=None):
        full=owner+'.'+key
        if full in self.providers:raise ValueError('订阅提供者ID重复')
        self.providers[full]={'id':full,'owner':owner,'name':name,'generate':generate,'parameters':parameters or {},'categories':list(categories),'kind':kind,'evaluate':evaluate}
        return full

    def remove_owner(self,owner):
        self.providers={key:value for key,value in self.providers.items() if value['owner']!=owner}

    async def sync(self,key):
        async with self.sync_locks.setdefault(key,asyncio.Lock()):
            return await self._sync(key)

    async def _sync(self,key):
        import inspect
        sub=self.get(key)
        if sub['kind']!='subscription':raise ValueError('对象不是订阅')
        provider=self.providers.get(sub['data']['provider'])
        if not provider:raise ValueError('订阅提供者不可用')
        from datetime import datetime
        from zoneinfo import ZoneInfo
        today=datetime.now(ZoneInfo('Asia/Shanghai')).date();begin=today-timedelta(days=7);end=today+timedelta(days=365)
        if provider.get('kind')=='state':
            try:
                self.withdraw_schedules(key)
                result=provider['evaluate'](sub,datetime.now(ZoneInfo('Asia/Shanghai')))
                if inspect.isawaitable(result):result=await result
                if result:self.set_state(sub['data'].get('params',{}).get('state_id',''),result['value'],next_change=result.get('next_change'))
                sub['data'].update(last_sync=time.time(),error='',coverage_start=(result or {}).get('coverage_start'),coverage_end=(result or {}).get('coverage_end'),source=(result or {}).get('source'),source_version=(result or {}).get('version'))
                self.save('subscription',sub['data'],key=key,calendar_id=sub['calendar_id'])
                return self.get(key)
            except Exception as exc:
                current=self.db.execute('SELECT version FROM calendar_objects WHERE id=?',(key,)).fetchone()
                if current and current['version']==sub['version']:
                    self.save('subscription',{**sub['data'],'error':str(exc)[:300],'last_attempt':time.time()},key=key,calendar_id=sub['calendar_id'])
                with self.db:self.emit('subscription.failed.'+key,{'subscription_id':key,'error':type(exc).__name__})
                raise
        try:
            result=provider['generate'](sub,begin,end)
            if inspect.isawaitable(result):result=await result
            if self.get(key)['version']!=sub['version'] or self.providers.get(sub['data']['provider']) is not provider:raise ValueError('订阅或提供者已变化，请重新同步')
            rows=result['items'];wanted=set()
            if len({row['source_key'] for row in rows})!=len(rows):raise ValueError('订阅来源键重复')
            with self.db:
                for item in rows:
                    source_key=item['source_key'];wanted.add(source_key)
                    identifier='sub_'+hashlib.sha256((key+'\0'+source_key).encode()).hexdigest()[:32]
                    old=self.db.execute('SELECT data FROM calendar_objects WHERE id=?',(identifier,)).fetchone()
                    if old and json.loads(old['data'])==item['data']:continue
                    self._save('schedule',item['data'],key=identifier,calendar_id=sub['calendar_id'],subscription_id=key,source_key=source_key)
                # Retain old objects and attachments; only withdraw items in the authoritative coverage window.
                for old in self.list('schedule',subscription_id=key):
                    day=old['data']['start'][:10]
                    if result.get('coverage_start','9999')<=day<=result.get('coverage_end','0000') and old['source_key'] not in wanted and not old['data'].get('cancelled'):
                        self._save('schedule',{**old['data'],'cancelled':True},key=old['id'],calendar_id=old['calendar_id'],subscription_id=key,source_key=old['source_key'])
                sub['data'].update(last_sync=time.time(),error='',coverage_start=result.get('coverage_start'),coverage_end=result.get('coverage_end'),source=result.get('source'),source_version=result.get('version'))
                self._save('subscription',sub['data'],key=key,calendar_id=sub['calendar_id'])
                self.emit('subscription.updated.'+key,{'subscription_id':key,'count':len(rows)})
            return self.get(key)
        except Exception as exc:
            current=self.db.execute('SELECT version FROM calendar_objects WHERE id=?',(key,)).fetchone()
            if current and current['version']==sub['version']:
                self.save('subscription',{**sub['data'],'error':str(exc)[:300],'last_attempt':time.time()},key=key,calendar_id=sub['calendar_id'])
            with self.db:self.emit('subscription.failed.'+key,{'subscription_id':key,'error':type(exc).__name__})
            raise
