"""Exact NOC query equivalence and plans using synthetic SQLite evidence only."""
import ast
import contextlib
import hashlib
import io
import json
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 10, 18, tzinfo=timezone.utc)
REFERENCE_FIRST = '    first=conn.execute(f"""SELECT COALESCE(NULLIF(TRIM(n.long_name),\'\'),NULLIF(p.from_id,\'\'),CASE WHEN p.from_num IS NOT NULL THEN printf(\'!%08x\',p.from_num) ELSE \'Unknown node\' END) node,MIN(p.collector_time) first_seen\n        FROM packets p LEFT JOIN nodes n ON p.from_num=n.node_num WHERE {rf_sql(\'p\')}\n        GROUP BY p.from_num HAVING MIN(p.collector_time) >= ? ORDER BY first_seen DESC LIMIT 1""",[start.isoformat()]).fetchone()\n'
REFERENCE_EVIDENCE = '    evidence = conn.execute(f"""\n        SELECT p.row_id,p.packet_id,p.collector_time,p.rx_time,\n               COALESCE(NULLIF(TRIM(n.long_name),\'\'),NULLIF(p.from_id,\'\'),\n                        printf(\'!%08x\',p.from_num)) AS node,\n               COALESCE(NULLIF(p.from_id,\'\'),printf(\'!%08x\',p.from_num)) AS node_id,\n               p.latitude,p.longitude,p.rx_snr,p.rx_rssi,p.hops_used,\n               s.latitude AS site_latitude,s.longitude AS site_longitude\n        FROM packets p LEFT JOIN nodes n ON n.node_num=p.from_num\n        LEFT JOIN sites s ON s.site_id=(SELECT site_id FROM sites WHERE node_long_name=n.long_name ORDER BY updated_at DESC,site_id LIMIT 1)\n        WHERE p.observation_type=\'LIVE\' AND p.packet_id IS NOT NULL\n          AND {rf_sql(\'p\')}\n          AND p.hops_used >= 0 AND p.rx_snr IS NOT NULL AND ({filt})\n        ORDER BY p.collector_time,p.row_id\n    """, fp).fetchall()\n'


def rendered(path):
    source=path.read_text(encoding='utf-8')
    for token,value in {'RECEIVER_NUM':'99','RECEIVER_ID':'!00000063','HOME_LAT':'40','HOME_LON':'-100'}.items():
        source=source.replace('@@'+token+'@@',value)
    return re.sub(r'@@[A-Z0-9_]+@@','0',source)


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()


class ReadConnection:
    def __init__(self,conn,name):self.conn,self.name=conn,name
    def close(self):pass
    def execute(self,sql,params=()):
        plan=[r[3] for r in self.conn.execute('EXPLAIN QUERY PLAN '+sql,params)]
        cursor=self.conn.execute(sql,params)
        label='furthest_evidence' if 'site_latitude' in sql else 'read'
        def finish(method):
            rows=getattr(cursor,method)()
            print(json.dumps(dict(kind='query_finished',run=self.name,label=label,plan=plan,
                                  rows=len(rows) if method=='fetchall' else int(rows is not None))))
            return rows
        return SimpleNamespace(fetchall=lambda:finish('fetchall'),fetchone=lambda:finish('fetchone'))


def run_noc(original,conn,name,args,now):
    source=rendered(REPO/'source/dashboard/app.py')
    if original:
        start=source.index('    # Discover only senders heard',source.index('def noc():'))
        end=source.index('    # Build cards and progression',start)
        source=source[:start]+REFERENCE_FIRST+source[end:]
        start=source.index('    evidence = conn.execute(',source.index('def noc():'))
        end=source.index('    candidates = []',start)
        source=source[:start]+REFERENCE_EVIDENCE+source[end:]
    namespace=dict(datetime=datetime,timedelta=timedelta,timezone=timezone,re=re,DB=args.database,
                   db=lambda:ReadConnection(conn,name),jsonify=lambda value:value,host_health=lambda path:{},
                   nowutc=lambda:now,request=SimpleNamespace(args={'hours':str(args.hours)}))
    wanted={'noc','startup_windows','startup_filter','clamp_hours','rf_quality_label','_survey_haversine'}
    for text,names in ((rendered(REPO/'source/dashboard/rf_evidence.py'),{'rf_sql'}),(source,wanted)):
        definitions=[n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name in names]
        assert {n.name for n in definitions}==names
        for node in definitions:node.decorator_list=[]
        exec(compile(ast.Module(body=definitions,type_ignores=[]),'extracted_noc','exec'),namespace)
    result=namespace['noc']()
    result['system']={k:v for k,v in result['system'].items() if k not in ('host','generated','database_bytes')}
    print(json.dumps(dict(kind='run_finished',result_sha256=digest(result))))
    return result


class NocCandidateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='noc-regression-')
        self.path = Path(self.temporary.name) / 'mesh.db'
        self.writer = sqlite3.connect(self.path)
        self.writer.executescript((REPO / 'schema.sql').read_text(encoding='utf-8'))
        # Read-query fixtures include legacy malformed JSON; unrelated insert triggers are out of scope.
        for (name,) in self.writer.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            self.writer.execute('DROP TRIGGER '+name)
        for number in range(1, 10):
            name = '' if number == 5 else 'Synthetic ' + str(number)
            self.writer.execute('INSERT INTO nodes(node_num,node_id,long_name,latitude,longitude) VALUES(?,?,?,?,?)',
                                (number, '!%08x' % number, name, 40, -100))
        self.writer.execute("INSERT INTO nodes(node_num,node_id,long_name,latitude,longitude) VALUES(99,'!00000063','Synthetic local',40,-100)")
        # Latest site wins; old associations and incomplete latest pairs cannot leak.
        self.writer.executemany('INSERT INTO sites(node_long_name,display_name,latitude,longitude,updated_at) VALUES(?,?,?,?,?)',
                                [('Synthetic 6','Old valid',40.4,-100,'2026-10-01'),
                                 ('Synthetic 6','Latest invalid',91,-100,'2026-11-01'),
                                 ('Synthetic 7','Old site',41,-100,'2026-10-01'),
                                 ('Synthetic 7','Latest site',40.8,-100,'2026-11-01'),
                                 ('Synthetic 9','Fallback site',40.9,-100,'2026-11-01')])
        self.sequence = 0

    def tearDown(self):
        self.writer.close()
        self.temporary.cleanup()

    def packet(self, node, age, **changes):
        self.sequence += 1
        values = dict(row_id=self.sequence, packet_id=self.sequence, from_num=node,
                      from_id='!%08x' % node, collector_time=(NOW-timedelta(hours=age)).isoformat(),
                      observation_type='LIVE', transport='TRANSPORT_LORA', portnum='POSITION_APP',
                      rx_snr=4,rx_rssi=-80,hops_used=0,latitude=40.2+node/20,longitude=-100,raw_json='{}')
        values.update(changes)
        self.writer.execute('INSERT INTO packets ('+','.join(values)+') VALUES ('+','.join('?' for _ in values)+')',list(values.values()))
        return values

    def compare(self, hours=24):
        self.writer.commit()
        with contextlib.closing(sqlite3.connect(self.path.as_uri()+'?mode=ro', uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA query_only=ON')
            db.execute('BEGIN')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                before = run_noc(True,db,'baseline',SimpleNamespace(database=self.path,hours=hours),NOW)
                after = run_noc(False,db,'candidate',SimpleNamespace(database=self.path,hours=hours),NOW)
            self.assertEqual(before,after)
            records=[json.loads(line) for line in output.getvalue().splitlines()]
            self.assertEqual([r['result_sha256'] for r in records if r['kind']=='run_finished'][0],
                             [r['result_sha256'] for r in records if r['kind']=='run_finished'][1])
            return after, records

    def populate(self):
        self.packet(1,200)
        self.packet(1,4)
        self.packet(2,2)
        self.packet(3,200,observation_type='BUFFERED')
        self.packet(3,1)
        self.packet(4,200,transport='TRANSPORT_MQTT')
        self.packet(4,5)
        self.packet(4,0.5,raw_json='{"viaMqtt":true}')
        self.packet(5,3)
        self.packet(5,3,from_id='!000000a5',rx_time=int((NOW-timedelta(hours=3)).timestamp()))
        self.packet(6,2.5,latitude=None,longitude=None)
        self.packet(7,2.2,latitude=None,longitude=None)
        self.packet(8,0.05,latitude=0,longitude=0)
        # Packet >250 miles still falls back to the latest installed site.
        self.packet(9,3.5,latitude=10,longitude=10)
        self.packet(1,3,rx_time=int((NOW-timedelta(hours=220)).timestamp()))
        self.packet(2,2.8,latitude='bad',longitude=-100)
        self.packet(2,2.7,latitude=0,longitude=0)
        self.packet(2,2.6,latitude=91,longitude=-100)
        self.packet(2,2.5,hops_used=255)
        self.packet(2,2.4,hops_used=-1)
        self.packet(2,2.3,raw_json='bad json')
        self.packet(2,2.2,transport='TRANSPORT_INTERNAL')
        self.packet(2,2.1,rx_snr=None)
        self.packet(2,2,packet_id=None)
        self.packet(99,0.2)
        # Newest discovery historically includes startup rows; activity/distance do not.
        self.packet(8,0.05,latitude=40.7,longitude=-100)
        self.writer.executemany('INSERT INTO collector_events(event_time,event_type) VALUES(?,?)',
                                [((NOW-timedelta(hours=.06)).isoformat(),'CONNECTED'),
                                 ((NOW-timedelta(hours=.04)).isoformat(),'NODE_SNAPSHOT')])

    def test_mixed_evidence_complete_response_and_plans(self):
        self.populate()
        result,records=self.compare()
        self.assertEqual(result['records']['newest']['node'],'Synthetic 8')
        self.assertEqual(result['records']['newest']['first_seen'],(NOW-timedelta(hours=.05)).isoformat())
        self.assertTrue(any(r.get('run')=='candidate' and 'SEARCH p USING INDEX idx_packets_collector_time' in ' '.join(r.get('plan',[])) for r in records))
        evidence=next(r for r in records if r.get('kind')=='query_finished' and r.get('run')=='candidate' and r.get('label')=='furthest_evidence')
        self.assertTrue(any('SCAN p' in step for step in evidence['plan']))
        self.assertFalse(any('CORRELATED' in step for step in evidence['plan']))
        baseline=next(r for r in records if r.get('kind')=='query_finished' and r.get('run')=='baseline' and r.get('label')=='furthest_evidence')
        self.assertLess(evidence['rows'],baseline['rows'])
        self.assertTrue(any(r['location_source']=='installed' for r in result['furthest_reached_history']))

    def test_missing_index_falls_back(self):
        self.populate()
        self.writer.execute('DROP INDEX idx_packets_collector_time')
        self.compare()

    def test_partial_index_with_same_name_is_not_forced(self):
        self.populate()
        self.writer.execute('DROP INDEX idx_packets_collector_time')
        self.writer.execute('CREATE INDEX idx_packets_collector_time ON packets(collector_time) WHERE from_num=1')
        self.compare()

    def test_wrong_column_index_is_not_forced(self):
        self.populate()
        self.writer.execute('DROP INDEX idx_packets_collector_time')
        self.writer.execute('CREATE INDEX idx_packets_collector_time ON packets(from_num)')
        self.compare()

    def test_empty_database_and_no_recent_packets(self):
        self.compare()
        self.packet(1,200)
        self.compare()

    def test_equal_first_times_missing_metadata_and_out_of_order_arrivals(self):
        self.packet(2,3)
        self.packet(3,3)
        self.packet(2,300)
        self.packet(4,5)
        self.packet(4,6)
        self.writer.execute('DELETE FROM nodes WHERE node_num=3')
        self.compare()

    def test_equal_earliest_from_id_label_is_preserved(self):
        self.packet(5,3)
        self.packet(5,3,from_id='!000000a5')
        result,_=self.compare()
        self.assertEqual(result['records']['newest']['node'],'!00000005')

    def test_zero_coordinates_nan_infinity_and_numeric_text(self):
        for node,lat,lon in [(1,0,0),(2,float('nan'),-100),(3,float('inf'),-100),
                             (4,40,float('-inf')),(6,'oops',-100),(7,'40.8','-100'),
                             (8,40,None),(9,None,-100)]:
            self.packet(node,1,latitude=lat,longitude=lon)
        self.compare()

    def test_old_history_does_not_change_current_discovery(self):
        old=(NOW-timedelta(days=90)).isoformat()
        rows=[]
        for i in range(10000):
            rows.append((i+1000,old,1,'!00000001',i+1000,'LIVE','TRANSPORT_LORA','{}'))
        self.writer.executemany('INSERT INTO packets(row_id,collector_time,from_num,from_id,packet_id,observation_type,transport,raw_json) VALUES(?,?,?,?,?,?,?,?)',rows)
        self.packet(1,2)
        self.packet(2,1)
        result,_=self.compare()
        self.assertEqual(result['records']['newest']['node'],'Synthetic 2')


    def test_covering_evidence_index_preserves_installed_fallbacks(self):
        self.populate()
        namespace={}
        exec(rendered(REPO/'source/dashboard/rf_evidence.py'),namespace)
        predicate="observation_type='LIVE' AND packet_id IS NOT NULL AND hops_used >= 0 AND rx_snr IS NOT NULL AND "+namespace['rf_sql']('p').replace('p.','')
        sql='CREATE INDEX idx_packets_distance_evidence ON packets(row_id,from_num,from_id,packet_id,collector_time,rx_time,latitude,longitude,rx_snr,rx_rssi,hops_used) WHERE '+predicate
        self.writer.execute(sql)
        result,records=self.compare()
        evidence=next(r for r in records if r.get('run')=='candidate' and r.get('label')=='furthest_evidence')
        self.assertIn('idx_packets_distance_evidence',' '.join(evidence['plan']))
        self.assertTrue(any(r['location_source']=='installed' for r in result['furthest_reached_history']))


if __name__ == '__main__':
    unittest.main()
