"""Synthetic map/graph evidence and bounded node-flyout aggregation; no radio/network."""
import ast
import json
import re
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

from flask import Flask, jsonify, request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'source/dashboard'))
NOW = datetime(2025, 1, 2, tzinfo=timezone.utc)


def rendered(path):
    source = path.read_text(encoding='utf-8')
    source = source.replace('@@RECEIVER_NUM@@', '99').replace('@@RECEIVER_ID@@', '!00000063')
    return re.sub(r'@@[A-Z0-9_]+@@', '0', source)


class DashboardDataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'mesh.db'
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
            for number, name in ((1, 'One'), (2, 'Two'), (99, 'Receiver')):
                conn.execute('INSERT INTO nodes(node_num,node_id,long_name,latitude,longitude) VALUES (?,?,?,?,?)',
                             (number, f'!{number:08x}', name, 40 + number / 100, -100))
        self.rf = {}
        exec(compile(rendered(ROOT / 'source/dashboard/rf_evidence.py'), 'rf_evidence', 'exec'), self.rf)
        source = rendered(ROOT / 'source/dashboard/node_summary.py').replace('from rf_evidence import rf_sql', '')
        summary = {'rf_sql': self.rf['rf_sql']}
        exec(compile(source, 'node_summary', 'exec'), summary)
        self.summarize = summary['summarize_nodes']
        self.app = Flask(__name__)
        self.app.testing = True
        area_helpers = {}
        exec(rendered(ROOT / 'source/dashboard/coverage_areas.py'), area_helpers)
        self.namespace = dict(app=self.app, jsonify=jsonify, request=request, db=self.connect,
                              nowutc=lambda: NOW, timedelta=timedelta, rf_sql=self.rf['rf_sql'],
                              summarize_nodes=self.summarize, DB=self.path, host_health=lambda root: {},
                              datetime=datetime, timezone=timezone,
                              AREAS={'home': dict(name='Example area', bounds=[40,40.2,-100,-99.8],cell_miles=1,accent='green',tagline='')},
                              contains=area_helpers['contains'],clipped_bounds=area_helpers['clipped_bounds'])
        tree = ast.parse(rendered(ROOT / 'source/dashboard/app.py'))
        wanted = {'map_nodes', 'history', 'node_detail', 'telemetry', 'first_radio_heard', 'noc', 'coverage',
                  'startup_windows', 'startup_filter', 'clamp_hours', 'rf_quality_label', '_survey_haversine',
                  'node_packet_index', 'node_packet_selection', 'node_detail_predicate'}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
        exec(compile(ast.Module(body=functions, type_ignores=[]), 'dashboard_data', 'exec'), self.namespace)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp.cleanup()

    def connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def packet(self, row_id, **fields):
        packet = dict(row_id=row_id, collector_time=(NOW - timedelta(minutes=60-row_id)).isoformat(),
                      from_num=1, from_id='!00000001', portnum='NODEINFO_APP', rx_snr=3,
                      rx_rssi=-90, hops_used=1, transport='TRANSPORT_LORA', observation_type='LIVE', raw_json='{}')
        packet.update(fields)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute('INSERT INTO packets (' + ','.join(packet) + ') VALUES (' + ','.join('?' for _ in packet) + ')', list(packet.values()))
        return packet

    def exclusions(self):
        variants = [dict(observation_type='BUFFERED'), dict(observation_type='NODE_DB'),
                    dict(transport='TRANSPORT_MQTT'), dict(transport='TRANSPORT_INTERNAL'),
                    dict(raw_json=json.dumps({'viaMqtt': True})), dict(raw_json=json.dumps({'via_mqtt': True})),
                    dict(raw_json=json.dumps({'_collectorReceiverId': '!00000001'})),
                    dict(transport='', rx_snr=None, rx_rssi=None)]
        for i, fields in enumerate(variants, 3):
            self.packet(i, **fields)
        self.packet(20, from_num=99, from_id='!00000063')

    def test_map_uses_one_real_receipt_and_matches_history(self):
        first = self.packet(1)
        latest = self.packet(2, rx_snr=None, rx_rssi=-85, hops_used=2)
        self.exclusions()
        nodes = self.client.get('/api/map').json
        node = next(n for n in nodes if n['node_num'] == 1)
        self.assertEqual((node['last_snr'], node['last_rssi'], node['last_hops'], node['last_observed']),
                         (None, -85, 2, latest['collector_time']))
        receiver = next(n for n in nodes if n['node_num'] == 99)
        self.assertIsNone(receiver['last_observed'])
        history = self.client.get('/api/history?node=!00000001').json
        self.assertEqual([r['collector_time'] for r in history], [first['collector_time'], latest['collector_time']])
        self.assertEqual(self.client.get('/api/history?node=!00000063').json, [])
        telemetry = self.client.get('/api/telemetry?node=One').json['rf']
        self.assertEqual((telemetry['rx_snr'], telemetry['rx_rssi'], telemetry['hops_used'], telemetry['collector_time']),
                         (None, -85, 2, latest['collector_time']))
        overview = self.client.get('/api/noc').json
        self.assertEqual(overview['system']['remote_updates'], 2)
        self.assertEqual(len(overview['recent']), 2)
        self.assertEqual(overview['records']['newest']['first_seen'], first['collector_time'])

    def test_map_has_one_current_site_per_node_and_no_invalid_pins(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany('INSERT INTO sites(display_name,node_long_name,latitude,longitude,updated_at) VALUES (?,?,?,?,?)', [
                ('Old site', 'One', 41, -101, '2025-01-01'),
                ('Current site', 'One', 42, -102, '2025-01-02'),
                ('Invalid site', 'Two', 91, -120, '2025-01-02'),
                ('New site', 'Not heard yet', 43, -103, '2025-01-02'),
                ('Null island', 'Missing node', 0, 0, '2025-01-02'),
                ('Out of range', 'Other missing node', 44, -190, '2025-01-02')])
        nodes = self.client.get('/api/map').json
        self.assertEqual(len(nodes), 4)
        one = next(n for n in nodes if n['node_num'] == 1)
        self.assertEqual((one['site_name'], one['latitude'], one['longitude']), ('Current site', 42, -102))
        self.assertEqual(self.client.get('/api/node?node=One').json['node']['site_name'], 'Current site')
        telemetry = self.client.get('/api/telemetry?node=One').json['node']
        self.assertEqual((telemetry['site_name'], telemetry['latitude'], telemetry['longitude']), ('Current site', 42, -102))
        two = next(n for n in nodes if n['node_num'] == 2)
        self.assertEqual((two['latitude'], two['longitude'], two['location_source']), (40.02, -100, 'advertised'))
        telemetry = self.client.get('/api/telemetry?node=Two').json['node']
        self.assertEqual((telemetry['latitude'], telemetry['longitude'], telemetry['location_source']), (40.02, -100, 'advertised'))
        self.assertEqual([n['site_name'] for n in nodes if n['node_num'] is None], ['New site'])
        self.packet(1)
        self.assertEqual(len(self.client.get('/api/noc').json['recent']), 1)

    def test_lora_without_signal_is_still_a_receipt(self):
        latest = self.packet(1, rx_snr=None, rx_rssi=None)
        nodes = self.client.get('/api/map').json
        self.assertEqual(next(n for n in nodes if n['node_num'] == 1)['last_observed'], latest['collector_time'])
        self.assertEqual(len(self.client.get('/api/history?node=!00000001').json), 1)

    def test_map_keys_distinguish_sites_and_survive_metadata_changes(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany('INSERT INTO sites(display_name,node_long_name,latitude,longitude) VALUES (?,?,?,?)',
                             [('North site', 'Unheard north', 43, -103), ('South site', 'Unheard south', 42, -102)])
        before = self.client.get('/api/map').json
        self.assertEqual(len(before), 5)
        self.assertEqual(len({row['map_key'] for row in before}), 5)
        self.assertEqual({row['map_key'] for row in before if row['node_num'] is not None}, {'node:1', 'node:2', 'node:99'})
        self.assertEqual({row['map_key'] for row in before if row['node_num'] is None}, {'site:1', 'site:2'})
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("UPDATE sites SET display_name='Renamed north',longitude=-104 WHERE site_id=1")
            conn.execute("UPDATE nodes SET node_id=NULL,long_name='Renamed one' WHERE node_num=1")
        after = self.client.get('/api/map').json
        self.assertEqual({row['map_key'] for row in before}, {row['map_key'] for row in after})
        self.assertEqual(next(row for row in after if row['map_key']=='site:1')['site_name'], 'Renamed north')

    def test_overview_and_node_direct_percentage_use_known_hops(self):
        self.packet(1, hops_used=0)
        self.packet(2, hops_used=1)
        self.packet(3, hops_used=None)
        self.packet(4, hops_used=255)
        detail = self.client.get('/api/node?node=One').json['stats']
        overview = self.client.get('/api/noc').json
        self.assertEqual(detail['direct_pct'], 50)
        self.assertEqual(overview['records']['most_active']['direct_pct'], detail['direct_pct'])
        self.assertEqual(overview['recent'][0]['window_direct_pct'], detail['direct_pct'])
        self.assertEqual(overview['records']['highest_hops']['max_hops'], 1)

    def test_recent_distances_use_complete_valid_coordinate_pairs(self):
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany('INSERT INTO sites(display_name,node_long_name,latitude,longitude) VALUES (?,?,?,?)', [
                ('Invalid receiver site', 'Receiver', 91, -120),
                ('Invalid remote site', 'One', 0, 0)])
            conn.execute('UPDATE nodes SET latitude=41,longitude=NULL WHERE node_num=2')
        self.packet(1)
        self.packet(2, from_num=2, from_id='!00000002', latitude=42, longitude=-102)
        recent = {row['from_num']: row for row in self.client.get('/api/noc').json['recent']}
        distance = self.namespace['_survey_haversine']
        self.assertAlmostEqual(recent[1]['distance_miles'], distance(40.99, -100, 40.01, -100))
        self.assertAlmostEqual(recent[2]['distance_miles'], distance(40.99, -100, 42, -102))

    def test_coverage_requires_rf_receipts_and_keeps_stale_evidence(self):
        now = datetime.now(timezone.utc)
        recent_time = (now-timedelta(hours=1)).isoformat()
        for row_id in range(1,4):
            self.packet(row_id, latitude=40.01, longitude=-99.99, collector_time=recent_time)
        self.packet(4, latitude=40.06, longitude=-99.95, collector_time=(now-timedelta(days=31)).isoformat())
        invalid = [dict(observation_type='BUFFERED'),dict(observation_type='NODE_DB'),
                   dict(transport='TRANSPORT_MQTT'),dict(transport='TRANSPORT_INTERNAL'),
                   dict(raw_json='{"viaMqtt":true}'),dict(raw_json='{"via_mqtt":true}'),
                   dict(raw_json='{"_collectorReceiverId":"!00000001"}'),
                   dict(from_num=99,from_id='!00000063'),dict(transport='',rx_snr=None,rx_rssi=None),
                   dict(latitude=None),dict(longitude=None),dict(latitude=91),dict(longitude=-181),
                   dict(latitude=0,longitude=0)]
        for row_id, fields in enumerate(invalid,5):
            values=dict(latitude=40.12,longitude=-99.88,collector_time=recent_time)
            values.update(fields)
            self.packet(row_id, **values)
        # Legacy startup records can be marked LIVE; the connection/snapshot
        # interval must still keep them out of coverage.
        self.packet(30,latitude=40.12,longitude=-99.88,collector_time=(now-timedelta(seconds=90)).isoformat())
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.executemany('INSERT INTO collector_events(event_time,event_type) VALUES (?,?)',
                             [((now-timedelta(seconds=100)).isoformat(),'CONNECTED'),
                              ((now-timedelta(seconds=80)).isoformat(),'NODE_SNAPSHOT')])
        coverage = self.client.get('/api/coverage').json
        self.assertEqual(coverage['evidence_packets'],3)
        self.assertEqual(coverage['stale_evidence_packets'],1)
        self.assertEqual(coverage['total_evidence_packets'],4)
        self.assertEqual(coverage['counts']['PROVEN'],1)
        self.assertEqual(coverage['counts']['STALE'],1)
        self.assertEqual(coverage['counts']['MARGINAL'],0)
        populated = [cell for cell in coverage['cells'] if cell['samples']]
        self.assertEqual(len(populated),2)
        stale = next(cell for cell in populated if cell['status']=='STALE')
        self.assertEqual((stale['current_samples'],stale['stale_samples']),(0,1))

    def test_coverage_hop_metrics_exclude_unknowns_without_losing_receipts(self):
        now = datetime.now(timezone.utc)
        unknowns = [None,255,-1,'unknown',1.5]
        for row_id,hops in enumerate([0,2,7]+unknowns,1):
            self.packet(row_id,hops_used=hops,latitude=40.01,longitude=-99.99,
                        collector_time=(now-timedelta(hours=1)).isoformat())
        for row_id,hops in enumerate(unknowns,20):
            self.packet(row_id,hops_used=hops,latitude=40.06,longitude=-99.95,
                        collector_time=(now-timedelta(days=31)).isoformat())
        coverage = self.client.get('/api/coverage').json
        current = next(cell for cell in coverage['cells'] if cell['current_samples'])
        stale = next(cell for cell in coverage['cells'] if cell['stale_samples'])
        self.assertEqual(current['samples'],8)
        self.assertEqual(current['status'],'PROVEN')
        self.assertEqual(current['avg_hops'],3)
        self.assertAlmostEqual(current['direct_pct'],100/3)
        self.assertEqual(stale['samples'],5)
        self.assertEqual(stale['status'],'STALE')
        self.assertIsNone(stale['avg_hops'])
        self.assertIsNone(stale['direct_pct'])

    def test_coverage_excludes_invalid_zero_pair_even_in_area(self):
        self.namespace['AREAS']['home']['bounds']=[-.1,.1,-.1,.1]
        self.packet(1,latitude=0,longitude=0,collector_time=datetime.now(timezone.utc).isoformat())
        coverage = self.client.get('/api/coverage').json
        self.assertEqual(coverage['total_evidence_packets'],0)
        self.assertEqual(coverage['counts']['UNTESTED'],coverage['total_cells'])

    def test_flyout_queries_only_selected_node(self):
        self.packet(1)
        self.packet(2, from_num=2, from_id='!00000002')
        wrapped = Mock(wraps=self.summarize)
        self.namespace['summarize_nodes'] = wrapped
        response = self.client.get('/api/node?node=One')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json['stats']['packets'], 1)
        self.assertEqual(wrapped.call_args.kwargs, {'node_num': 1})
        wrapped.reset_mock()
        missing = self.client.get('/api/node?node=Missing')
        self.assertEqual(missing.json['stats']['packets'], 0)
        wrapped.assert_not_called()

    def test_scoped_summary_uses_same_rf_rules(self):
        self.packet(1)
        self.packet(2, from_num=2, from_id='!00000002')
        self.exclusions()
        conn = self.connect()
        try:
            start = (NOW - timedelta(days=1)).isoformat()
            all_rows = self.summarize(conn, start, now=NOW)
            scoped = self.summarize(conn, start, now=NOW, node_num=1)
            self.assertEqual(scoped, [r for r in all_rows if r['from_num'] == 1])
            self.assertEqual(scoped[0]['rf_packets'], 1)
            plan = conn.execute('EXPLAIN QUERY PLAN SELECT * FROM packets p WHERE p.collector_time>=? AND p.from_num=?', (start, 1)).fetchall()
            self.assertTrue(any('idx_packets_from_num' in row['detail'] for row in plan))
        finally:
            conn.close()


if __name__ == '__main__':
    unittest.main()
