import asyncio,json,sqlite3,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace as NS
from sakubot.store import Store
from sakubot.states import States
from sakubot.affect import AffectService
from sakubot.calendar import CalendarService

class Tests(unittest.IsolatedAsyncioTestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.store=Store(Path(self.tmp.name));self.rt=NS(store=self.store);self.s=States(self.rt);self.rt.states=self.s
 def tearDown(self):self.store.db.close();self.tmp.cleanup()
 def declare(self,**kw):return self.s.declare('demo','value','Value',**kw)
 async def test_readonly_owner_and_version(self):
  key=self.declare(values={'a':'A','b':'B'})
  row=self.s.update(key,'a',by='demo')
  with self.assertRaises(ValueError):self.s.update(key,'b',by='agent')
  with self.assertRaises(ValueError):self.s.update(key,'b',by='demo',expected_version=0)
  self.assertEqual(self.s.read(key)['value'],'a')
 async def test_readwrite(self):
  key=self.declare(type='number',access='readwrite',minimum=0,maximum=100)
  self.s.update(key,12,by='console');self.assertEqual(self.s.read(key)['value'],12)
  for invalid in [-1,101,True,'1',float('nan')]:
   with self.assertRaises(ValueError):self.s.update(key,invalid,by='demo')
 async def test_renewal_dedup_expiry_and_unload(self):
  key=self.declare();self.s.update(key,'same',by='demo',expires_at=time.time()+20)
  count=self.s.db.execute('SELECT count(*) FROM system_state_outbox').fetchone()[0]
  self.s.update(key,'same',by='demo',expires_at=time.time()+40)
  self.assertEqual(self.s.db.execute('SELECT count(*) FROM system_state_outbox').fetchone()[0],count)
  self.s.db.execute('UPDATE system_states SET expires=? WHERE id=?',(time.time()-1,key));self.s.reconcile()
  self.assertEqual(self.s.read(key)['status'],'unknown')
  self.s.remove_owner('demo');self.assertEqual(self.s.read(key)['status'],'unavailable')
  self.assertEqual(self.s.read(key)['value'],'same')
 async def test_metadata_renewal_preserves_migration_archive(self):
  key=self.declare()
  self.s.update(key,'a',by='demo',metadata={'legacy_calendar_object':{'id':'old','calendar_id':'personal'}})
  self.s.update(key,'b',by='demo',metadata={'source':'pricing'})
  self.assertEqual(self.s.read(key)['metadata']['legacy_calendar_object']['id'],'old')
  payload=json.loads(self.s.db.execute('SELECT data FROM system_state_outbox ORDER BY rowid DESC LIMIT 1').fetchone()[0])
  self.assertEqual(payload['state_id'],'old')
 async def test_unknown_not_equal_does_not_allow(self):
  self.assertFalse(self.s.conditions([{'state_id':'missing.key','operator':'ne','value':'peak'}])['matched'])
  self.assertTrue(self.s.conditions([{'state_id':'missing.key','operator':'eq','value':'off_peak'}],unknown='allow')['matched'])
 async def test_conditions_combination(self):
  key=self.declare();self.s.update(key,'a',by='demo')
  rows=[{'state_id':key,'operator':'eq','value':'a'},{'state_id':key,'operator':'eq','value':'b'}]
  self.assertFalse(self.s.conditions(rows)['matched']);self.assertTrue(self.s.conditions(rows,mode='any')['matched'])
 async def test_affect_legacy_values_and_single_store(self):
  self.store.db.executescript("CREATE TABLE agent_affect(dimension TEXT,value REAL,updated REAL,by TEXT,note TEXT); INSERT INTO agent_affect VALUES('mood',65,1,'main','old');")
  affect=AffectService(self.rt);affect.declare('demo','mood','Mood')
  self.assertEqual(affect.read()[0]['value'],65)
  affect.update('mood',77,by='main')
  self.assertEqual(self.s.read('demo.affect_mood')['value'],77)
  self.assertEqual(self.store.db.execute('SELECT value FROM agent_affect').fetchone()[0],65)
 async def test_affect_computed_readonly(self):
  affect=AffectService(self.rt);affect.declare('demo','energy','Energy',compute=lambda:45)
  self.assertEqual(affect.read()[0]['value'],45)
  with self.assertRaises(ValueError):self.s.update('demo.affect_energy',50,by='agent')
 async def test_calendar_migration_preserves_value(self):
  c=CalendarService(self.rt);c.ensure_calendar('personal','Personal')
  self.store.db.execute('INSERT INTO calendar_objects VALUES (?,?,?,?,?,?,?,?)',('deepseek_pricing','state','personal','','',json.dumps({'title':'Pricing','values':{'peak':'Peak','off_peak':'Off'},'current':'off_peak'}),1,1))
  self.store.db.commit()
  from sakubot.states.migration import migrate
  migrate(self.s)
  self.assertEqual(self.s.read('deepseek_balance.pricing_period')['value'],'off_peak')
  self.assertEqual(c.list('state'),[])
