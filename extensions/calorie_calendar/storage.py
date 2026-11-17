"""One-way, idempotent import; the original database is retained untouched."""
import json
import sqlite3
import time
from sakubot.store import encode


def initialize(plugin):
    service=plugin.calendars
    service.ensure_calendar('calories','热量日历',owner='calorie_calendar')
    plugin.db=service.db
    # Read-only views preserve the existing reporting/UI contract. Writes use the
    # shared calendar service, never the old SQLite database.
    fields=('id','day','kind','label','kcal','estimated','note','source','created','updated')
    columns=','.join("json_extract(data,'$."+name+"') AS "+name for name in fields)
    plugin.db.executescript('''
        CREATE VIEW IF NOT EXISTS calorie_entries AS SELECT '''+columns+''' FROM calendar_objects
          WHERE kind='record' AND calendar_id='calories';
        CREATE VIEW IF NOT EXISTS calorie_days AS SELECT substr(ref,length('day:calories:')+1) AS day,
          json_extract(data,'$.confirmed') AS confirmed,json_extract(data,'$.updated') AS updated
          FROM calendar_documents WHERE ref LIKE 'day:calories:%' AND namespace='calorie_calendar' AND key='confirmation';
        CREATE UNIQUE INDEX IF NOT EXISTS calorie_special ON calendar_objects(
          json_extract(data,'$.day'),json_extract(data,'$.kind'),json_extract(data,'$.label'))
          WHERE kind='record' AND calendar_id='calories' AND json_extract(data,'$.label') IN ('早餐','午餐','晚餐','基础代谢','活动消耗');
    ''')
    marker='calorie_calendar:calendar_migration_v1'
    if plugin.runtime.store.kv_get(marker):return
    legacy=plugin.data_dir/'calories.sqlite3'
    entries=[];days=[]
    if legacy.exists():
        old=sqlite3.connect(legacy.as_uri()+'?mode=ro',uri=True)
        old.row_factory=sqlite3.Row
        try:
            tables={row[0] for row in old.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'entries' in tables:entries=[dict(row) for row in old.execute('SELECT * FROM entries')]
            if 'days' in tables:days=[dict(row) for row in old.execute('SELECT * FROM days')]
        finally:old.close()
    # One atomic transaction, without historical change events or repeated import.
    with plugin.db:
        for data in entries:
            data['estimated']=bool(data['estimated'])
            plugin.db.execute('INSERT OR IGNORE INTO calendar_objects VALUES (?,?,?,?,?,?,?,?)',
                ('calorie:'+data['id'],'record','calories','','',encode(data),1,data['updated']))
        for data in days:
            plugin.db.execute('INSERT OR IGNORE INTO calendar_documents VALUES (?,?,?,?,?,?)',
                ('day:calories:'+data['day'],'calorie_calendar','confirmation',encode({'confirmed':bool(data['confirmed']),'updated':data['updated']}),1,data['updated']))
        plugin.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)',(marker,encode({'at':time.time(),'entries':len(entries),'days':len(days)})))
