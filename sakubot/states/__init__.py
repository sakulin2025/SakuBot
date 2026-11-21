"""Persistent plugin properties, validity, conditions and transactional change events."""
import asyncio
import copy
import json
import math
import re
import time
import uuid
from sakubot.store import encode

class States:
    def __init__(self,runtime):
        self.runtime=runtime;self.db=runtime.store.db;self.declarations={};self.computes={}
        self._events_enabled = True
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS system_states(id TEXT PRIMARY KEY,owner TEXT NOT NULL,spec TEXT NOT NULL,value TEXT NOT NULL DEFAULT 'null',quality TEXT NOT NULL DEFAULT 'unknown',updated REAL NOT NULL DEFAULT 0,expires REAL NOT NULL DEFAULT 0,version INTEGER NOT NULL DEFAULT 0,active INTEGER NOT NULL DEFAULT 0,observed TEXT NOT NULL DEFAULT 'unavailable',metadata TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS system_state_history(seq INTEGER PRIMARY KEY,id TEXT NOT NULL,old_value TEXT NOT NULL,value TEXT NOT NULL,status TEXT NOT NULL,at REAL NOT NULL,by TEXT NOT NULL,metadata TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS state_history_id ON system_state_history(id,seq);
        CREATE TABLE IF NOT EXISTS system_state_outbox(uid TEXT PRIMARY KEY,id TEXT NOT NULL,data TEXT NOT NULL);
        ''')
        with self.db:self.db.execute('UPDATE system_states SET active=0')
        from .migration import migrate
        migrate(self)

    def pause_events(self):
        self._events_enabled = False

    def establish_baseline(self):
        """Sample initial values and validity before publishing runtime changes."""
        self.refresh_computed()
        self.reconcile()
        self._events_enabled = True

    def refresh_computed(self):
        for identifier, compute in list(self.computes.items()):
            row = self.read(identifier)
            try:
                self.update(identifier, compute(), by=row['owner'])
            except Exception:
                self.update(identifier, row['value'], by=row['owner'], status='unknown')

    def declare(self,owner,key,name,*,type='string',values=None,access='readonly',minimum=None,maximum=None,description='',compute=None):
        identifier=owner+'.'+key
        if not re.fullmatch(r'[a-z][a-z0-9_]*\.[A-Za-z0-9_:-]+',identifier):raise ValueError('状态ID须为插件ID.状态名')
        if type not in ('string','number','boolean','json') or access not in ('readonly','readwrite'):raise ValueError('状态类型或访问方式无效')
        old=self.db.execute('SELECT owner FROM system_states WHERE id=?',(identifier,)).fetchone()
        if values is not None and not isinstance(values,dict):raise ValueError('values须为字典')
        if compute is not None and not callable(compute):raise ValueError('compute须为函数')
        if old and old['owner']!=owner:raise ValueError('状态归属冲突')
        spec={'name':name,'type':type,'values':values or {},'access':access,'minimum':minimum,'maximum':maximum,'description':description}
        with self.db:
            self.db.execute('INSERT INTO system_states(id,owner,spec,active) VALUES (?,?,?,1) ON CONFLICT(id) DO UPDATE SET spec=excluded.spec,active=1',(identifier,owner,encode(spec)))
        self.declarations[identifier]=spec
        if compute:self.computes[identifier]=compute
        self.reconcile(identifier)
        return identifier

    def read(self,identifier):
        row=self.db.execute('SELECT * FROM system_states WHERE id=?',(identifier,)).fetchone()
        if not row:raise ValueError('状态不存在：'+str(identifier))
        status='unavailable' if not row['active'] else 'unknown' if row['quality']!='valid' or row['expires'] and row['expires']<=time.time() else 'valid'
        return {'id':row['id'],'owner':row['owner'],**json.loads(row['spec']),'value':json.loads(row['value']),'status':status,'updated_at':row['updated'],'expires_at':row['expires'] or None,'version':row['version'],'metadata':json.loads(row['metadata'])}

    def list(self):return [self.read(row[0]) for row in self.db.execute('SELECT id FROM system_states ORDER BY id').fetchall()]

    def update(self,identifier,value,*,by,expires_at=None,status='valid',expected_version=None,metadata=None):
        row=self.read(identifier)
        if identifier not in self.declarations:raise ValueError('状态提供者未加载')
        if row['access']=='readonly' and by!=row['owner']:raise ValueError('状态只读，仅声明插件可更新')
        if expected_version is not None and expected_version!=row['version']:raise ValueError('状态版本已变化')
        if status not in ('valid','unknown'):raise ValueError('状态有效性无效')
        if status=='valid':
            valid={'string':isinstance(value,str),'boolean':type(value) is bool,'number':type(value) in (int,float) and math.isfinite(value) if isinstance(value,(int,float)) else False,'json':True}[row['type']]
            if not valid:raise ValueError('状态值类型无效')
            if row['values'] and value not in row['values']:raise ValueError('状态值未在枚举中声明')
            if row['type']=='number' and (row['minimum'] is not None and value<row['minimum'] or row['maximum'] is not None and value>row['maximum']):raise ValueError('状态值超出范围')
        raw=encode(value)
        if metadata is not None and not isinstance(metadata,dict):raise ValueError('metadata须为字典')
        meta={**row['metadata'],**(metadata or {})}
        if not isinstance(meta,dict):raise ValueError('metadata须为字典')
        if expires_at is not None and (isinstance(expires_at,bool) or not isinstance(expires_at,(int,float)) or not math.isfinite(expires_at)):raise ValueError('expires_at须为Unix秒')
        now=time.time();old_status=row['status']
        with self.db:
            changed=row['value']!=value or row['metadata']!=meta or old_status!=status
            self.db.execute('UPDATE system_states SET value=?,quality=?,updated=?,expires=?,version=version+?,metadata=? WHERE id=?',(raw,status,now,expires_at or 0,int(changed),encode(meta),identifier))
            self.reconcile(identifier,previous=row,by=by)
        return self.read(identifier)

    def reconcile(self,identifier=None,previous=None,by='framework'):
        rows=self.db.execute('SELECT id,observed FROM system_states'+(' WHERE id=?' if identifier else ''),(identifier,) if identifier else ()).fetchall()
        with self.db:
            for old in rows:
                row=self.read(old['id']);before=previous if previous and previous['id']==row['id'] else None
                if old['observed']==row['status'] and (before is None or before['value']==row['value']):continue
                payload={'id':row['id'],'previous':before['value'] if before else row['value'],'value':row['value'],'previous_status':before['status'] if before else old['observed'],'status':row['status'],'at':time.time(),'version':row['version'],'by':by}
                legacy=row['metadata'].get('legacy_calendar_object')
                if legacy:payload.update(state_id=legacy['id'],calendar_id=legacy['calendar_id'])
                self.db.execute('UPDATE system_states SET observed=? WHERE id=?',(row['status'],row['id']))
                self.db.execute('INSERT INTO system_state_history(id,old_value,value,status,at,by,metadata) VALUES (?,?,?,?,?,?,?)',(row['id'],encode(payload['previous']),encode(row['value']),row['status'],payload['at'],by,encode(row['metadata'])))
                if self._events_enabled:
                    self.db.execute('INSERT INTO system_state_outbox VALUES (?,?,?)',(uuid.uuid4().hex,row['id'],encode(payload)))

    def remove_owner(self,owner):
        self.declarations={k:v for k,v in self.declarations.items() if not k.startswith(owner+'.')}
        self.computes={k:v for k,v in self.computes.items() if not k.startswith(owner+'.')}
        with self.db:self.db.execute('UPDATE system_states SET active=0 WHERE owner=?',(owner,));self.reconcile()

    def conditions(self,rules,mode='all',unknown='block'):
        if mode not in ('all','any') or unknown not in ('allow','block'):raise ValueError('条件组合或未知处理无效')
        results=[]
        for rule in rules:
            if rule.get('operator') not in ('eq','ne') or not isinstance(rule.get('state_id'),str):raise ValueError('状态条件格式无效')
            try:row=self.read(rule['state_id'])
            except ValueError:row={'status':'unknown','value':None}
            ok=unknown=='allow' if row['status']!='valid' else (row['value']==rule.get('value') if rule['operator']=='eq' else row['value']!=rule.get('value'))
            results.append({'state_id':rule['state_id'],'operator':rule['operator'],'expected':rule.get('value'),'value':row['value'],'status':row['status'],'matched':ok})
        return {'matched':not results or (all(r['matched'] for r in results) if mode=='all' else any(r['matched'] for r in results)),'items':results}

    async def loop(self,plugin):
        while True:
            if self._events_enabled:
                self.refresh_computed()
                self.reconcile()
                for row in self.db.execute('SELECT * FROM system_state_outbox LIMIT 100').fetchall():
                    if not self._events_enabled or self.runtime.scripts.stopping:
                        break
                    await plugin.emit_trigger('changed.'+row['id'],json.loads(row['data']),uid=row['uid'])
                    with self.db:self.db.execute('DELETE FROM system_state_outbox WHERE uid=?',(row['uid'],))
            await asyncio.sleep(1)

class StateHandle:
    def __init__(self,plugin):self.plugin=plugin;self.service=plugin.runtime.states
    def declare(self,key,name,**kwargs):return self.service.declare(self.plugin.id,key,name,**kwargs)
    def read(self,identifier):return self.service.read(identifier)
    def list(self):return self.service.list()
    def update(self,key,value,**kwargs):return self.service.update(key if '.' in key else self.plugin.id+'.'+key,value,by=self.plugin.id,**kwargs)
