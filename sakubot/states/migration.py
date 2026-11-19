"""Idempotent transfer of calendar properties; keep subscription definitions archived."""
import json
from sakubot.store import encode
ALIASES={'deepseek_pricing':'deepseek_balance.pricing_period','virtual_life_activity':'virtual_life.activity'}

def migrate(service):
    db=service.db
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='calendar_objects'").fetchone():return
    # Restore original migration metadata from the durable history if an older
    # updater replaced metadata wholesale before this merge-preserving version.
    with db:
        for row in db.execute('SELECT id,metadata FROM system_states').fetchall():
            meta=json.loads(row['metadata'])
            if 'legacy_calendar_object' in meta:continue
            archived=db.execute("SELECT metadata FROM system_state_history WHERE id=? AND json_extract(metadata,'$.legacy_calendar_object') IS NOT NULL ORDER BY seq LIMIT 1",(row['id'],)).fetchone()
            if archived:db.execute('UPDATE system_states SET metadata=? WHERE id=?',(encode({**json.loads(archived['metadata']),**meta}),row['id']))
    migrated={}
    with db:
        for row in db.execute("SELECT * FROM calendar_objects WHERE kind='state'").fetchall():
            data=json.loads(row['data']);identifier=ALIASES.get(row['id'],'calendar_legacy.'+row['id']);owner=identifier.split('.')[0]
            spec={'name':data.get('title',row['id']),'type':'string','values':data.get('values',{}),'access':'readonly' if owner=='deepseek_balance' else 'readwrite','minimum':None,'maximum':None,'description':''}
            migrated['calendar.state.changed.'+row['calendar_id']+'.'+row['id']]=identifier
            db.execute('INSERT OR IGNORE INTO system_states(id,owner,spec,value,quality,updated,version,metadata) VALUES (?,?,?,?,?,?,?,?)',(identifier,owner,encode(spec),encode(data.get('current')), 'unknown',row['updated'],row['version'],encode({'legacy_calendar_object':dict(row),'calendar_id':row['calendar_id']})))
            db.execute("DELETE FROM calendar_objects WHERE id=? AND kind='state'",(row['id'],))
        for row in db.execute("SELECT id,data FROM calendar_objects WHERE kind='subscription'").fetchall():
            data=json.loads(row['data'])
            if data.get('provider')=='deepseek_balance.peak_periods':
                data.update(enabled=False,migrated_to='deepseek_balance.pricing_period')
                db.execute('UPDATE calendar_objects SET data=? WHERE id=?',(encode(data),row['id']))
                db.execute("UPDATE calendar_objects SET data=json_set(data,'$.cancelled',json('true'),'$.visible',json('false')) WHERE subscription_id=? AND kind='schedule'",(row['id'],))

        # Preserve every existing action when replacing old calendar event IDs.
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='automation_bindings'").fetchone():
            import fnmatch,hashlib
            for binding in db.execute('SELECT id,data FROM automation_bindings').fetchall():
                data=json.loads(binding['data']);pattern=data.get('source','')
                if not pattern.startswith('calendar.state.changed.'):continue
                targets=[target for source,target in migrated.items() if fnmatch.fnmatchcase(source,pattern)]
                for index,target in enumerate(targets):
                    key=binding['id'] if index==0 else hashlib.sha256((binding['id']+target).encode()).hexdigest()[:16]
                    replacement={**data,'id':key,'source':'states.changed.'+target}
                    db.execute('INSERT OR REPLACE INTO automation_bindings VALUES (?,?)',(key,encode(replacement)))
