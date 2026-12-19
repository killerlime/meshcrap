"""Exercise isolated stored-data routes; never import the dashboard/workers."""
import ast
import json
import re
import sqlite3
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 6, 10, 12, tzinfo=timezone.utc)
NAMES = {'node_detail_predicate', 'node_packet_index', 'node_packet_selection', 'history', 'telemetry',
         'telemetry_history', 'first_radio_heard', 'startup_windows', 'startup_filter',
         'clamp_hours'}


class Connection:
    def __init__(self, c):
        self.c = c
    def execute(self, *args):
        return self.c.execute(*args)
    def close(self):
        pass


REFERENCE_LATEST = '    # Latest packet that actually contains device telemetry.\n    telem = conn.execute("""\n        SELECT\n            p.collector_time,\n            p.rx_time,\n            p.portnum,\n            p.battery_level,\n            p.voltage,\n            p.channel_utilization,\n            p.air_util_tx,\n            p.uptime_seconds\n\n        FROM packets p\n\n        LEFT JOIN nodes n\n            ON p.from_num=n.node_num\n\n        WHERE (\n            n.long_name=?\n            OR n.node_id=?\n            OR p.from_id=?\n        )\n\n        AND (\n            p.battery_level IS NOT NULL\n            OR p.voltage IS NOT NULL\n            OR p.channel_utilization IS NOT NULL\n            OR p.air_util_tx IS NOT NULL\n            OR p.uptime_seconds IS NOT NULL\n        )\n\n        ORDER BY p.row_id DESC\n        LIMIT 1\n    """, (node, node, node)).fetchone()\n\n    # Latest RF observation is deliberately separate from\n    # telemetry. The newest telemetry packet does not\n    # necessarily equal the newest received RF packet.\n    rf = conn.execute(f"""\n        SELECT\n            p.collector_time,\n            p.rx_snr,\n            p.rx_rssi,\n            p.hops_used,\n            p.hop_start,\n            p.hop_limit,\n            p.portnum\n\n        FROM packets p\n\n        LEFT JOIN nodes n\n            ON p.from_num=n.node_num\n\n        WHERE (\n            n.long_name=?\n            OR n.node_id=?\n            OR p.from_id=?\n        )\n\n        AND {rf_sql(\'p\')}\n\n        ORDER BY p.row_id DESC\n        LIMIT 1\n    """, (node, node, node)).fetchone()\n\n'
REFERENCE_DETAILS = '            rows = conn.execute("""SELECT collector_time, raw_json FROM packets\n                WHERE from_num=? AND portnum=? ORDER BY row_id DESC""",\n                (identity[\'node_num\'],port))\n'
CANDIDATE_DETAILS = '            index = node_packet_index(conn, \'from_num_portnum\')\n            detail_filter = node_detail_predicate()\n            rows = conn.execute(f"""SELECT collector_time, raw_json FROM packets{index}\n                WHERE from_num=? AND portnum=? AND ({detail_filter}) ORDER BY row_id DESC""",\n                (identity[\'node_num\'],port))\n'


def rendered(path):
    source=path.read_text(encoding='utf-8')
    source=source.replace('@@RECEIVER_NUM@@','99').replace('@@RECEIVER_ID@@','!00000063')
    return re.sub(r'@@[A-Z0-9_]+@@','0',source)


def load(original, c):
    source=rendered(ROOT/'source/dashboard/app.py')
    if original:
        start=source.index('    # Keep latest device telemetry and latest RF as separate observations.')
        end=source.index('    note = None',start)
        source=source[:start]+REFERENCE_LATEST+source[end:]
        assert source.count(CANDIDATE_DETAILS)==1
        source=source.replace(CANDIDATE_DETAILS,REFERENCE_DETAILS,1)
    definitions=[]
    for n in ast.parse(source).body:
        if isinstance(n,ast.FunctionDef) and n.name in NAMES:
            n.decorator_list=[]
            definitions.append(n)
    evidence={}
    exec(compile(rendered(ROOT/'source/dashboard/rf_evidence.py'),'rf','exec'),evidence)
    scope={'db':lambda:Connection(c),'request':types.SimpleNamespace(args={}),
           'jsonify':lambda value:value,'nowutc':lambda:NOW,
           'timedelta':timedelta,'rf_sql':evidence['rf_sql']}
    exec(compile(ast.Module(body=definitions,type_ignores=[]),'isolated_node_routes','exec'),scope)
    return scope


class Equivalence(unittest.TestCase):
    def setUp(self):
        self.c = sqlite3.connect(':memory:')
        self.c.row_factory = sqlite3.Row
        self.c.executescript((ROOT/'schema.sql').read_text(encoding='utf-8'))
        # Historic/restored data can predate the current collector insert guards.
        for row in self.c.execute("SELECT name FROM sqlite_master WHERE type='trigger'").fetchall():
            self.c.execute('DROP TRIGGER '+row['name'])
        self.c.execute('CREATE TABLE node_identity_snapshots(node_num,public_key,source,captured_at,metadata_json)')
        self.old = load(True,self.c)
        self.new = load(False,self.c)
        for num, name in [(1, 'Alpha'), (2, 'Shared'), (3, 'Shared'), (4, 'Stale'), (99, 'Local')]:
            self.c.execute('INSERT INTO nodes(node_num,node_id,long_name,latitude,longitude) VALUES(?,?,?,?,?)',
                           (num, f'!{num:08x}', name, 40.0, -100.0))

    def index_ddl(self,kind):
        if kind=='detail':
            return 'CREATE INDEX idx_packets_node_details ON packets(from_num,portnum) WHERE '+self.new['node_detail_predicate']()
        return 'CREATE INDEX idx_packets_rf_from_id ON packets(from_id) WHERE '+self.new['rf_sql']('p').replace('p.','')

    def tearDown(self):
        self.c.close()

    def packet(self, num=1, when=None, **values):
        row = dict(collector_time=when or NOW.isoformat(), from_num=num,
                   from_id=f'!{num:08x}' if num is not None else None,
                   transport='TRANSPORT_LORA', observation_type='LIVE',
                   rx_snr=1, rx_rssi=-100, hops_used=0, raw_json='{}', portnum='TEXT_MESSAGE_APP')
        row.update(values)
        self.c.execute('INSERT INTO packets('+','.join(row)+') VALUES('+','.join('?' for _ in row)+')', list(row.values()))

    def compare(self, node, route='telemetry', hours=168):
        for scope in (self.old, self.new):
            scope['request'].args = {'node': node, 'hours': str(hours)}
        old = self.old[route]()
        new = self.new[route]()
        self.assertEqual(json.dumps(old,sort_keys=True),json.dumps(new,sort_keys=True),(node,route))
        return new

    def all_routes(self, node):
        return {route: self.compare(node, route) for route in ('telemetry','history','telemetry_history')}

    def test_identity_name_orphan_overlap_and_absent(self):
        for num in (1,2,3,991):
            self.packet(num, battery_level=num, voltage=3.2, portnum='TELEMETRY_APP')
        self.packet(None, from_id='!orphan01', battery_level=50)
        self.packet(999, from_id='Shared', battery_level=49)
        for node in ('Alpha','!00000001','Shared','!00000002','!00000003','!000003df','!orphan01','missing',''):
            with self.subTest(node=node): self.all_routes(node)
        self.assertEqual(len(self.compare('Shared','telemetry_history')), 3)
        self.assertEqual(len(self.compare('Alpha','telemetry_history')), 1)

    def test_latest_row_id_not_time_and_history_boundaries(self):
        for when, battery in [(NOW-timedelta(days=9),1),(NOW-timedelta(days=7),2),(NOW,3),
                              (NOW,4),(NOW-timedelta(days=2),5)]:
            self.packet(when=when.isoformat(), battery_level=battery)
        result = self.all_routes('Alpha')
        self.assertEqual(result['telemetry']['telemetry']['battery_level'], 5)
        self.assertEqual([r['battery_level'] for r in result['telemetry_history']], [2,5,3,4])

    def test_rf_eligibility_and_startup_only_apply_to_history(self):
        self.c.executemany('INSERT INTO collector_events(event_time,event_type) VALUES(?,?)',
                           [((NOW-timedelta(hours=3)).isoformat(),'CONNECTED'),
                            ((NOW-timedelta(hours=2)).isoformat(),'NODE_SNAPSHOT')])
        self.packet(when=(NOW-timedelta(hours=4)).isoformat(), battery_level=30)
        self.packet(when=(NOW-timedelta(hours=2,minutes=30)).isoformat(), battery_level=31)
        for values in [dict(observation_type='BUFFERED'),dict(transport='TRANSPORT_MQTT'),
                       dict(transport='TRANSPORT_INTERNAL'),dict(raw_json='{"viaMqtt":true}'),
                       dict(raw_json='{"via_mqtt":true}'),dict(raw_json='{"_collectorReceiverId":"!00000001"}')]:
            self.packet(battery_level=32, **values)
        result=self.all_routes('Alpha')
        self.assertEqual(len(result['history']),1)
        self.assertEqual(result['telemetry']['rf']['collector_time'], (NOW-timedelta(hours=2,minutes=30)).isoformat())
        self.assertEqual(result['telemetry']['telemetry']['battery_level'],32)
        self.assertEqual(result['telemetry']['first_heard'], (NOW-timedelta(hours=4)).isoformat())

    def test_local_first_heard_is_not_silently_omitted(self):
        local = 99
        self.packet(local, when=(NOW-timedelta(days=500)).isoformat(), raw_json='{"_collectorReceiverId":"!00000009"}')
        self.packet(local, battery_level=99, raw_json='{"_collectorReceiverId":"!00000063"}')
        result=self.all_routes('Local')['telemetry']
        self.assertEqual(result['first_heard'],(NOW-timedelta(days=500)).isoformat())
        self.assertIsNone(result['rf'])

    def test_old_position_environment_survive_empty_and_invalid_newer_reports(self):
        when=(NOW-timedelta(days=800)).isoformat()
        self.packet(4,when,portnum='POSITION_APP',raw_json='{"decoded":{"position":{"latitude":40,"longitude":-100}}}')
        self.packet(4,when,portnum='TELEMETRY_APP',raw_json='{"decoded":{"telemetry":{"environmentMetrics":{"temperature":0}}}}')
        for raw in ['oops','null','[]','{"decoded":null}','{"decoded":{"telemetry":[]}}',
                    '{"decoded":{"position":{},"telemetry":{"environmentMetrics":{}}}}']:
            for port in ('POSITION_APP','TELEMETRY_APP'):
                self.packet(4, portnum=port, raw_json=raw)
        result=self.all_routes('Stale')['telemetry']
        self.assertEqual(result['details']['environment']['values']['temperature'],0)
        self.assertEqual(result['details']['position']['received_at'],when)

    def test_installed_location_and_note_preserved(self):
        self.c.execute("INSERT INTO sites(display_name,node_long_name,latitude,longitude,updated_at) VALUES('Test site','Alpha',41,-101,'2026-01-01')")
        self.c.execute("INSERT INTO node_notes(node_num,node_id,long_name,note,updated_at) VALUES(1,'!00000001','Alpha','keep me','2026-01-01')")
        self.c.execute('INSERT INTO node_identity_snapshots VALUES(?,?,?,?,?)',
                       (1,'example-public-value','fixture','2026-01-01',json.dumps({'fixed_position':{'latitude':41,'longitude':-101}})))
        self.packet(battery_level=50)
        result=self.compare('Alpha')
        self.assertEqual(result['node']['location_source'],'installed')
        self.assertEqual(result['note']['note'],'keep me')

    def test_fallback_missing_partial_and_wrong_column_indexes(self):
        for kind in ('missing','partial','wrong'):
            with self.subTest(kind=kind):
                for column in ('from_num','from_id'):
                    self.c.execute('DROP INDEX IF EXISTS idx_packets_'+column)
                    if kind=='partial': self.c.execute(f'CREATE INDEX idx_packets_{column} ON packets({column}) WHERE battery_level IS NOT NULL')
                    if kind=='wrong': self.c.execute(f'CREATE INDEX idx_packets_{column} ON packets(portnum)')
                    self.assertEqual(self.new['node_packet_index'](self.c,column),'')
                self.packet(battery_level=42)
                self.all_routes('Alpha')

    def test_indexed_selectors_do_not_scan_unrelated_packets(self):
        self.packet(battery_level=40)
        self.c.executemany("INSERT INTO packets(collector_time,from_num,from_id,portnum,raw_json) VALUES(?,999,'!000003e7','TELEMETRY_APP','{}')",[(NOW.isoformat(),)]*5000)
        selection, args = self.new['node_packet_selection'](self.c,'Alpha','p.battery_level IS NOT NULL',latest=True)
        plan = ' '.join(r['detail'] for r in self.c.execute('EXPLAIN QUERY PLAN SELECT * FROM packets p WHERE '+selection,args))
        self.assertIn('SEARCH p USING INDEX idx_packets_from_num',plan)
        self.assertIn('SEARCH p USING INDEX idx_packets_from_id',plan)
        self.assertNotIn('SCAN p',plan)
        for node in ('Alpha','missing'):
            self.c.set_progress_handler(lambda: 1, 1500)
            try: self.new['request'].args={'node':node}; self.new['telemetry']()
            finally: self.c.set_progress_handler(None,0)

    def test_optional_composite_is_shape_verified_and_preserves_details(self):
        self.packet(portnum='TELEMETRY_APP',raw_json='{"decoded":{"telemetry":{"environmentMetrics":{"relativeHumidity":0}}}}')
        self.c.execute('CREATE INDEX idx_packets_from_num_portnum ON packets(from_num,portnum)')
        self.assertEqual(self.new['node_packet_index'](self.c,'from_num_portnum'),' INDEXED BY idx_packets_from_num_portnum')
        self.compare('Alpha')
        self.c.execute('DROP INDEX idx_packets_from_num_portnum')
        self.c.execute('CREATE INDEX idx_packets_from_num_portnum ON packets(from_num,portnum) WHERE voltage IS NOT NULL')
        self.assertEqual(self.new['node_packet_index'](self.c,'from_num_portnum'),' INDEXED BY idx_packets_from_num')
        self.compare('Alpha')

    def test_optional_exact_first_heard_index_preserves_receipt_semantics(self):
        self.packet(when=(NOW-timedelta(days=500)).isoformat(),raw_json='not json')
        self.packet(when=(NOW-timedelta(days=600)).isoformat(),raw_json='{"viaMqtt":true}')
        self.packet(when=(NOW-timedelta(days=700)).isoformat(),raw_json='{"_collectorReceiverId":"!00000001"}')
        self.packet(when=(NOW-timedelta(days=800)).isoformat(),observation_type='BUFFERED')
        expected = self.compare('Alpha')['first_heard']
        definition=next(n for n in ast.parse(rendered(ROOT/'source/dashboard/app.py')).body if isinstance(n,ast.FunctionDef) and n.name=='first_radio_heard')
        sql=next(n.value for n in ast.walk(definition) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith('SELECT MIN(collector_time)'))
        predicate=sql.split('WHERE from_num=? AND ',1)[1].strip()
        self.c.execute('CREATE INDEX idx_packets_first_radio_heard ON packets(from_num,collector_time) WHERE '+predicate)
        self.assertEqual(self.compare('Alpha')['first_heard'],expected)
        plan=' '.join(r['detail'] for r in self.c.execute('EXPLAIN QUERY PLAN '+sql,(1,)))
        self.assertIn('idx_packets_first_radio_heard',plan)
        self.c.execute('CREATE INDEX idx_packets_sender_time ON packets(from_num,collector_time)')
        queries=[]
        self.c.set_trace_callback(queries.append)
        self.assertEqual(self.new['first_radio_heard'](self.new['db'](),1),expected)
        self.c.set_trace_callback(None)
        self.assertTrue(any('FROM packets INDEXED BY idx_packets_first_radio_heard' in query for query in queries))

    def test_lexical_prefilter_preserves_escaped_duplicate_blob_and_nonfinite_json(self):
        values=[
            '{"decoded":{"position":{"latitude":1}}}',
            '{"decoded":{"posi\\u0074ion":{"latitude":2}}}',
            '{"\\u0064ecoded":{"position":{"latitude":3}}}',
            '{"decoded":null,"decoded":{"position":{"latitude":4}}}',
            '{"decoded":{"position":{},"position":{"latitude":5}}}',
            '{"decoded":{"position":{"latitude":6},"position":{}}}',
            '{"decoded":{"telemetry":{"environmentMetrics":{"temperature":NaN}}}}',
            '{"decoded":{"telemetry":{"environmentMetrics":{"temperature":Infinity}}}}',
            '{"decoded":{"telemetry":{"environment\\u004detrics":{"temperature":7}}}}',
            '{"decoded":{"telemetry":{},"telemetry":{"environmentMetrics":{"temperature":8}}}}',
            '{"decoded":{"telemetry":{"environmentMetrics":{},"environmentMetrics":{"temperature":9}}}}',
            '{"decoded":{"telemetry":{"environmentMetrics":{"temperature":10},"environmentMetrics":{}}}}',
            '{"decoded":{"position":{"latitude":11}}}'.encode('utf-16'),
            '{"decoded":{"telemetry":{"environmentMetrics":{"temperature":12}}}}'.encode(),
            'null','42','[]','not json','{"decoded":{"position":[]}}',
        ]
        for i,raw in enumerate(values):
            with self.subTest(sample=i):
                for port in ('POSITION_APP','TELEMETRY_APP'):
                    self.packet(4,portnum=port,raw_json=raw)
                self.compare('Stale')
        self.c.executescript(self.index_ddl('detail'))
        self.compare('Stale')

    def test_partial_indexes_are_exactly_verified_and_bound_work(self):
        self.packet(4,when=(NOW-timedelta(days=800)).isoformat(),portnum='TELEMETRY_APP',
                    raw_json='{"decoded":{"telemetry":{"environmentMetrics":{"temperature":0}}}}')
        self.c.executemany("INSERT INTO packets(collector_time,from_num,from_id,portnum,raw_json) VALUES(?,4,'!00000004','TELEMETRY_APP','{\"decoded\":{\"telemetry\":{\"localStats\":{\"numPacketsTx\":1}}}}')",[(NOW.isoformat(),)]*5000)
        for name in ('detail','rf'):
            self.c.executescript(self.index_ddl(name))
        self.assertEqual(self.new['node_packet_index'](self.c,'from_num_portnum'),' INDEXED BY idx_packets_node_details')
        self.assertEqual(self.new['node_packet_index'](self.c,'from_id',rf_only=True),' INDEXED BY idx_packets_rf_from_id')
        self.assertEqual(self.new['node_packet_index'](self.c,'from_id'),' INDEXED BY idx_packets_from_id')
        self.compare('Stale')
        predicate=self.new['node_detail_predicate']()
        sql='SELECT raw_json FROM packets'+self.new['node_packet_index'](self.c,'from_num_portnum')+' WHERE from_num=? AND portnum=? AND ('+predicate+') ORDER BY row_id DESC'
        self.c.set_progress_handler(lambda:1,100)
        try:self.assertEqual(len(self.c.execute(sql,(4,'TELEMETRY_APP')).fetchall()),1)
        finally:self.c.set_progress_handler(None,0)
        for name,column,rf_only in [('idx_packets_node_details','from_num_portnum',False),('idx_packets_rf_from_id','from_id',True)]:
            self.c.execute('DROP INDEX '+name)
            fields='from_num,portnum' if not rf_only else 'from_id'
            self.c.execute('CREATE INDEX '+name+' ON packets('+fields+') WHERE voltage IS NOT NULL')
            self.assertNotIn(name,self.new['node_packet_index'](self.c,column,rf_only=rf_only))
        self.compare('Stale')

    def test_nonunicode_payload_escapes_do_not_force_environment_history_scan(self):
        self.packet(4,when=(NOW-timedelta(days=800)).isoformat(),portnum='TELEMETRY_APP',
                    raw_json='{"decoded":{"telemetry":{"environmentMetrics":{"temperature":0}}}}')
        payload=json.dumps({'decoded':{'payload':r"b'\x01\x02\n\t\r\f\b'",'telemetry':{'localStats':{'numPacketsTx':1}}}})
        self.c.executemany("INSERT INTO packets(collector_time,from_num,from_id,portnum,raw_json) VALUES(?,4,'!00000004','TELEMETRY_APP',?)",[(NOW.isoformat(),payload)]*5000)
        for raw in [r'{"decoded":{"posi\tion":{"latitude":2}}}',
                    r'{"decoded":{"telemetry":{"environment\nMetrics":{"temperature":3}}}}',
                    r'{"decoded":{"payload":"\n\t\b\f\r\/\\\""}}']:
            self.packet(4,portnum='TELEMETRY_APP',raw_json=raw)
        expected=self.compare('Stale')['details']
        self.c.executescript(self.index_ddl('detail'))
        self.assertEqual(self.compare('Stale')['details'],expected)
        predicate=self.new['node_detail_predicate']()
        sql='SELECT raw_json FROM packets'+self.new['node_packet_index'](self.c,'from_num_portnum')+' WHERE from_num=? AND portnum=? AND ('+predicate+') ORDER BY row_id DESC'
        self.c.set_progress_handler(lambda:1,100)
        try:self.assertEqual(len(self.c.execute(sql,(4,'TELEMETRY_APP')).fetchall()),1)
        finally:self.c.set_progress_handler(None,0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
