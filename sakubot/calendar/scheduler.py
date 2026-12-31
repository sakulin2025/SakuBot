"""Durable time-boundary events; restart catch-up is bounded to fifteen minutes."""
from sakubot.local_time import local_zone
import asyncio
import hashlib
import inspect
import json
import time
from datetime import datetime,timedelta
from .recurrence import dt
from zoneinfo import ZoneInfo
from sakubot.store import encode


async def run(plugin):
    service=plugin.runtime.calendar
    while True:
        try:
            now=time.time()
            for sub in service.list('subscription'):
                data=sub['data']
                if data.get('enabled',True) and data.get('provider') in service.providers and now-max(data.get('last_sync',0),data.get('last_attempt',0))>=max(300,data.get('refresh_seconds',21600)):
                    try:await service.sync(sub['id'])
                    except Exception:pass
            last=plugin.state.get('last_tick',now)
            after=max(last,now-900)
            day=datetime.now(local_zone()).date()
            # Include the full supported reminder horizon, but never replay ancient boundaries.
            occurrences=service.occurrences((day-timedelta(days=1)).isoformat(),(day+timedelta(days=365)).isoformat())
            with service.db:
                for item in occurrences:
                    zone=ZoneInfo(item['data'].get('timezone',local_zone().key))
                    start=dt(item['start'],zone).timestamp();end=dt(item['end'],zone).timestamp()
                    boundaries=[('started',start,None),('ended',end,None)]
                    boundaries += [('starting',start-minutes*60,minutes) for minutes in item['data'].get('reminders',[])]
                    for family,due,minutes in boundaries:
                        if not after<due<=now:continue
                        uid=hashlib.sha256((item['id']+':'+str(due)+':'+family+':'+str(minutes)).encode()).hexdigest()
                        if service.db.execute('INSERT OR IGNORE INTO calendar_fired VALUES (?,?)',(uid,now)).rowcount:
                            service.emit('occurrence.'+family+'.'+item['calendar_id']+'.'+item['schedule_id'],{'occurrence':item,'due_at':due,'reminder_minutes':minutes},uid)
                service.db.execute('INSERT OR REPLACE INTO kv VALUES (?,?)',(plugin.id+':last_tick',encode(now)))
            for row in service.db.execute('SELECT * FROM calendar_outbox ORDER BY created LIMIT 100').fetchall():
                await plugin.emit_trigger(row['topic'],json.loads(row['data']),uid='calendar:'+row['id'])
                with service.db:service.db.execute('DELETE FROM calendar_outbox WHERE id=?',(row['id'],))
        except asyncio.CancelledError:raise
        except Exception as exc:
            plugin.runtime.store.log('warning',plugin.id,'calendar.scheduler.failed',data={'error':str(exc)[:300]})
        await asyncio.sleep(10)
