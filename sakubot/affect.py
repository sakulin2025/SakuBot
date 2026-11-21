"""Compatibility presentation for affect, backed only by system states."""
import json
import time
from sakubot.store import encode
from sakubot.prompt_text import fields

PRIVATE_NOTE = (
    '这些分数只是你自己的主观感受，用于理解状态、参考与决策。'
    '不要向任何人透露具体数值，包括主人；可以自然表达感受，但不引用数值。'
)

class AffectService:
    def __init__(self,runtime):self.runtime=runtime;self.declarations={};self.context_providers={}
    def _declare(self,owner,dimension,title,kind,minimum=None,maximum=None,description='',compute=None):
        import re
        if not re.fullmatch(r'[a-z][a-z0-9_]{0,63}',dimension):raise ValueError('维度ID无效')
        if dimension in self.declarations and self.declarations[dimension]['owner']!=owner:raise ValueError('维度归属冲突')
        s=self.runtime.states;identifier=s.declare(owner,'affect_'+dimension,title,type='string' if kind=='text' else 'number',access='readonly' if kind=='computed' else 'readwrite',minimum=minimum,maximum=maximum,description=description,compute=compute)
        self.declarations[dimension]={'id':identifier,'owner':owner,'kind':kind,'compute':compute}
        row=s.read(identifier)
        if not row['metadata'].get('affect_dimension'):
            value=row['value'];status='unknown';updated=0
            table='agent_affect_text' if kind=='text' else 'agent_affect'
            exists=s.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone()
            old=s.db.execute('SELECT * FROM '+table+' WHERE dimension=?',(dimension,)).fetchone() if exists else None
            if old:value=old['content' if kind=='text' else 'value'];status='valid';updated=old['updated']
            s.update(identifier,value,by=owner,status=status,metadata={'affect_dimension':dimension,'affect_kind':kind,'by':old['by'] if old else owner,'note':old['note'] if old and kind!='text' else ''})
            if updated:
                with s.db:s.db.execute('UPDATE system_states SET updated=? WHERE id=?',(updated,identifier))
        return self.declarations[dimension]
    def declare(self,owner,dimension,title,*,minimum=0,maximum=100,description='',compute=None):
        return self._declare(owner,dimension,title,'computed' if compute else 'stored',minimum,maximum,description,compute)
    def declare_text(self,owner,dimension,title,*,description=''):
        return self._declare(owner,dimension,title,'text',description=description)
    def remove_owner(self,owner):
        self.declarations={k:v for k,v in self.declarations.items() if v['owner']!=owner}
        self.context_providers.pop(owner,None)
    def add_context_provider(self, owner, provider, *, with_invocation=False):
        if not callable(provider):raise ValueError('状态上下文提供者必须是可调用对象')
        self.context_providers[owner] = (provider, with_invocation)
    def read(self):
        s=self.runtime.states
        for decl in self.declarations.values():
            if decl['compute']:
                try:s.update(decl['id'],decl['compute'](),by=decl['owner'])
                except Exception:
                    row=s.read(decl['id']);s.update(decl['id'],row['value'],by=decl['owner'],status='unknown')
        result=[]
        for row in s.list():
            meta=row['metadata'];dimension=meta.get('affect_dimension')
            if not dimension:continue
            kind=meta.get('affect_kind','stored');value=row['value'] if row['status']=='valid' else None
            result.append({'dimension':dimension,'title':row['name'],'kind':kind,'minimum':row['minimum'],'maximum':row['maximum'],'description':row['description'],'declared_by':row['owner'],'value':value if kind!='text' else None,'text':value if kind=='text' else None,'updated':row['updated_at'],'by':meta.get('by',row['owner']),'note':meta.get('note','')})
        return result
    def update(self,dimension,value,*,by,note=''):
        decl=self.declarations.get(dimension)
        if not decl or decl['kind']!='stored':raise ValueError('可写数值维度未声明')
        if not isinstance(note,str) or len(note)>500:raise ValueError('备注最多500字符')
        old=self.runtime.states.read(decl['id'])
        row=self.runtime.states.update(decl['id'],value,by=by,metadata={**old['metadata'],'by':by,'note':note})
        return {'dimension':dimension,'title':row['name'],'value':row['value'],'updated':row['updated_at'],'by':by,'note':note,'changed':old['value']!=value}
    def set_text(self,dimension,content,*,by):
        decl=self.declarations.get(dimension)
        if not decl or decl['kind']!='text':raise ValueError('文本维度未声明')
        if not isinstance(content,str) or len(content)>500:raise ValueError('文本内容最多500字符')
        old=self.runtime.states.read(decl['id']);row=self.runtime.states.update(decl['id'],content,by=by,metadata={**old['metadata'],'by':by})
        return {'dimension':dimension,'title':row['name'],'text':content,'updated':row['updated_at'],'by':by,'changed':old['value']!=content}
    def clear(self,dimension):
        decl=self.declarations.get(dimension)
        if not decl or decl['kind']=='computed':raise ValueError('维度不可清除')
        self.runtime.states.update(decl['id'],None,by='console',status='unknown')
        return {'dimension':dimension,'cleared':True}
    def history(self,dimension='',limit=50):
        if type(limit) is not int or not 1<=limit<=200:raise ValueError('条数须为1至200')
        rows=self.runtime.states.db.execute("SELECT * FROM system_state_history WHERE json_extract(metadata,'$.affect_dimension') IS NOT NULL AND (?='' OR json_extract(metadata,'$.affect_dimension')=?) ORDER BY seq DESC LIMIT ?",(dimension,dimension,limit)).fetchall()
        result=[{'dimension':json.loads(row['metadata'])['affect_dimension'],'value':json.loads(row['value']),'at':row['at'],'by':row['by'],'note':json.loads(row['metadata']).get('note','')} for row in rows if json.loads(row['value']) is not None]
        db=self.runtime.states.db
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_affect_history'").fetchone():
            result += [dict(row) for row in db.execute("SELECT dimension,value,at,by,note FROM agent_affect_history WHERE (?='' OR dimension=?) ORDER BY id DESC LIMIT ?",(dimension,dimension,limit)).fetchall()]
        return sorted(result,key=lambda row:row['at'],reverse=True)[:limit]
    def prompt_data(self, invocation=None):
        rows = []
        for row in self.read():
            value = row['text'] if row['kind'] == 'text' else row['value']
            if value is None or value == '':
                continue
            if row['kind'] != 'text' and row['minimum'] is not None and row['maximum'] is not None:
                value = f"{value}（范围 {row['minimum']}–{row['maximum']}）"
            if row['note']:
                value = f"{value}。备注：{row['note']}"
            rows.append((row['title'], value))
        body = fields(rows)
        parts = ['【此刻的内在状态】\n' + body[:2000] + '\n' + PRIVATE_NOTE] if body else []
        for provider, with_invocation in list(self.context_providers.values()):
            if with_invocation and invocation is None:
                continue
            try:
                text = provider(invocation) if with_invocation else provider()
            except Exception:
                continue
            if isinstance(text, str) and text.strip():
                parts.append(text.strip())
        return '\n\n'.join(parts)


class AffectHandle:
    def __init__(self, plugin):
        self.plugin, self.service = plugin, plugin.runtime.affect

    def declare(self, dimension, title, *, minimum=0, maximum=100, description='', compute=None):
        return self.service.declare(self.plugin.id, dimension, title, minimum=minimum, maximum=maximum, description=description, compute=compute)

    def declare_text(self, dimension, title, *, description=''):
        return self.service.declare_text(self.plugin.id, dimension, title, description=description)

    def read(self):
        return self.service.read()

    def update(self, dimension, value, note=''):
        return self.service.update(dimension, value, by=self.plugin.id, note=note)

    def set_text(self, dimension, content):
        return self.service.set_text(dimension, content, by=self.plugin.id)

    def history(self, dimension='', limit=50):
        return self.service.history(dimension, limit)

    def context_provider(self, provider, *, with_invocation=False):
        self.service.add_context_provider(self.plugin.id, provider, with_invocation=with_invocation)
