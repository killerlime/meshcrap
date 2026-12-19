"""Measured role-change comparison: resets, gaps, provenance and exports."""
import importlib.util
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from flask import Flask

SOURCE=Path(__file__).resolve().parents[1]/'source/dashboard/receiver_performance.py'
spec=importlib.util.spec_from_file_location('receiver_performance_tested',SOURCE)
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
BASE=1700000000
OWN='!12345678'


def row(at, sender=0x23456789, ident=1, telemetry=None, **changes):
    raw={'_collectorReceiverId':OWN,'_collectorObservationType':'LIVE','from':sender,'rxTime':at}
    if telemetry is not None: raw['decoded']={'telemetry':telemetry}
    value=dict(collector_time=m.iso(at),rx_time=int(at),packet_id=ident,from_num=sender,to_num=0xffffffff,
               channel=0,portnum='TELEMETRY_APP' if telemetry else 'TEXT_MESSAGE_APP',rx_snr=0,hops_used=0,
               transport='TRANSPORT_LORA',observation_type='LIVE',raw_json=json.dumps(raw))
    value.update(changes);return value


def stats(at, uptime, rx, bad, tx=20):
    return row(at,sender=int(OWN[1:],16),ident=at,telemetry={'localStats':{
        'uptimeSeconds':uptime,'numPacketsRx':rx,'numPacketsRxBad':bad,'numPacketsTx':tx,
        'numTxRelay':tx-1,'numRxDupe':2,'channelUtilization':0,'airUtilTx':.2}})


class AnalysisTests(unittest.TestCase):
    def analyze(self,rows,intervals=None,**kwargs):
        return m.analyze(sorted(rows,key=lambda r:r['collector_time']),OWN,
            intervals if intervals is not None else [(BASE,BASE+7200)],BASE,BASE+7200,BASE+3600,1,**kwargs)

    def test_rates_use_deltas_within_boot_and_bad_is_already_in_rx(self):
        result=self.analyze([stats(BASE+10,1010,1000,10,100),stats(BASE+610,1610,1100,20,120),
                             stats(BASE+3610,10,5,1,2),stats(BASE+4210,610,205,11,102)])
        before,after=result['phases']
        self.assertEqual(before['counter_rates']['rx'],600)
        self.assertEqual(after['counter_rates']['rx'],1200)
        self.assertEqual(before['bad_pct'],10)
        self.assertEqual(after['bad_pct'],5)
        self.assertEqual(after['counter_totals']['rx'],200)
        self.assertEqual(after['resets'],1)
        self.assertEqual(before['channel']['median'],0)

    def test_counter_pairs_cannot_cross_phase_or_outage(self):
        data=self.analyze([stats(BASE+3500,3500,1000,10),stats(BASE+3700,3700,1200,20)])
        self.assertIsNone(data['phases'][0]['counter_rates']['rx'])
        self.assertIsNone(data['phases'][1]['counter_rates']['rx'])
        data=self.analyze([stats(BASE+100,100,100,10),stats(BASE+700,700,200,20)],
                          [(BASE,BASE+200),(BASE+600,BASE+7200)])
        self.assertIsNone(data['phases'][0]['counter_rates']['rx'])

    def test_counter_gaps_and_wrap_are_not_negative_rates(self):
        data=self.analyze([stats(BASE+10,10,400,20),stats(BASE+2500,2500,800,30)])
        self.assertIsNone(data['phases'][0]['counter_rates']['rx'])
        data=self.analyze([stats(BASE+10,10,4294967290,20),stats(BASE+100,100,3,21)])
        self.assertIsNone(data['phases'][0]['counter_rates']['rx'])
        self.assertIsNone(data['phases'][0]['bad_pct'])

    def test_rf_provenance_and_deduplication(self):
        first=row(BASE+100);duplicate=row(BASE+110)
        buffered=row(BASE+200,ident=2,observation_type='BUFFERED')
        mqtt=row(BASE+300,ident=3);raw=json.loads(mqtt['raw_json']);raw['viaMqtt']=True;mqtt['raw_json']=json.dumps(raw)
        foreign=row(BASE+400,ident=4);raw=json.loads(foreign['raw_json']);raw['_collectorReceiverId']='!99999999';foreign['raw_json']=json.dumps(raw)
        stale=row(BASE+500,ident=5,rx_time=BASE-500)
        result=self.analyze([first,duplicate,buffered,mqtt,foreign,stale])
        self.assertEqual(result['phases'][0]['rf_packets'],1)
        self.assertEqual(result['phases'][0]['unique_senders'],1)
        self.assertEqual(result['phases'][0]['snr']['median'],0)
        self.assertEqual(result['excluded']['duplicates'],1)

    def test_missing_measurements_are_not_zero_or_101_percent_battery(self):
        own=row(BASE+100,sender=int(OWN[1:],16),telemetry={'deviceMetrics':{'batteryLevel':101,'voltage':0}})
        before,after=self.analyze([own])['phases']
        self.assertIsNone(before['battery']['latest']);self.assertIsNone(before['voltage']['latest'])
        self.assertTrue(before['external_power']);self.assertIsNone(before['counter_rates']['rx'])
        self.assertIsNone(after['counter_rates']['rx'])
        self.assertEqual(after['rf_per_hour'],0)
        absent=self.analyze([],intervals=[])['phases'][0]
        self.assertIsNone(absent['rf_per_hour']);self.assertIsNone(absent['unique_senders'])

    def test_protobuf_zero_defaults_require_verified_counter_profile(self):
        rows=[stats(BASE+10,10,100,1),stats(BASE+100,100,200,2)]
        self.assertIsNone(self.analyze(rows)['phases'][0]['counter_rates']['canceled'])
        self.assertEqual(self.analyze(rows,zero_defaults=['canceled'])['phases'][0]['counter_rates']['canceled'],0)

    def test_overlapping_sessions_are_not_counted_twice(self):
        intervals=m.merge_intervals([(0,300),(200,400),(700,900)],100,800)
        self.assertEqual(intervals,[(100,400),(700,800)])
        self.assertEqual(m.coverage(intervals,100,800),400)

    def test_unconfirmed_role_interval_is_excluded_from_both_roles(self):
        rows=[row(BASE+100,ident=1),row(BASE+2000,ident=2),row(BASE+4000,ident=3),
              stats(BASE+1100,1100,100,10),stats(BASE+2000,2000,900,90),
              stats(BASE+3700,3700,1000,100),stats(BASE+4300,4300,1100,110)]
        data=self.analyze(rows,before_end=BASE+1200)
        before,after=data['phases']
        self.assertEqual(before['end'],m.iso(BASE+1200))
        self.assertEqual(before['connected_hours'],1/3)
        self.assertEqual(before['rf_packets'],1);self.assertEqual(after['rf_packets'],1)
        self.assertEqual(data['excluded']['role_unconfirmed'],2)
        self.assertIsNone(before['counter_rates']['rx'])
        self.assertEqual(after['counter_totals']['rx'],100)

    def test_duplicate_device_and_local_telemetry_is_one_metric_sample(self):
        device=row(BASE+100,sender=int(OWN[1:],16),telemetry={'deviceMetrics':{'channelUtilization':4}})
        local=stats(BASE+100,100,100,1);raw=json.loads(local['raw_json']);raw['decoded']['telemetry']['localStats']['channelUtilization']=4;local['raw_json']=json.dumps(raw)
        self.assertEqual(self.analyze([device,local])['phases'][0]['channel']['samples'],1)


class EndpointTests(unittest.TestCase):
    def peer_roles(self, observations):
        path=self.root/'mesh.db'
        with closing(sqlite3.connect(self.path)) as source:
            schema=source.execute("SELECT sql FROM sqlite_master WHERE name='packets'").fetchone()[0]
        with closing(sqlite3.connect(path)) as db:
            db.execute(schema.replace('CREATE TABLE packets','CREATE TABLE IF NOT EXISTS packets'))
            for at,role,options in observations:
                options=dict(options);sample=row(at,sender=int(OWN[1:],16),ident=options.pop('packet_id',int(at)),portnum='NODEINFO_APP')
                raw=json.loads(sample['raw_json']);raw['_collectorReceiverId']=options.pop('peer','!87654321')
                raw['decoded']={'user':{'id':options.pop('node_id',OWN),'longName':'Test'}}
                if role is not None:raw['decoded']['user']['role']=role
                raw.update(options.pop('raw',{}));sample['raw_json']=json.dumps(raw);sample.update(options)
                db.execute('INSERT INTO packets('+','.join(sample)+') VALUES('+','.join('?' for _ in sample)+')',list(sample.values()))
            db.commit()
        return path

    def automatic_reset(self):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments']=[{'id':'reset','receiver':'test','label':'Reset','mode':'baseline',
            'from_role':'ROUTER_LATE','to_role':'ROUTER_LATE','changed_at':m.iso(BASE+50),'started_at':m.iso(BASE+50)}]
        path.write_text(json.dumps(config))

    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.path=self.root/'receiver.db'
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE collection_sessions(session_id INTEGER PRIMARY KEY,started_at TEXT,ended_at TEXT)')
            db.execute('INSERT INTO collection_sessions VALUES(1,?,NULL)',(m.iso(BASE),))
            sample=row(BASE+100)
            db.execute('CREATE TABLE packets(row_id INTEGER PRIMARY KEY,'+','.join(k+' '+('TEXT' if isinstance(v,str) else 'INTEGER' if type(v) is int else 'REAL') for k,v in sample.items())+')')
            db.execute('CREATE INDEX idx_packets_collector_time ON packets(collector_time)')
            for i,r in enumerate([sample,stats(BASE+10,10,100,10),stats(BASE+610,610,200,20)]):
                db.execute('INSERT INTO packets VALUES('+','.join('?' for _ in range(len(r)+1))+')',[i+1,*r.values()])
            db.commit()
        (self.root/'status.json').write_text(json.dumps({'receiver_id':OWN,'heartbeat':m.iso(BASE+7200),'connected':True}))
        config={'version':1,'receivers':[{'id':'test','name':'Test receiver','node_id':OWN,'database':'receiver.db','status':'status.json'}],
                'experiments':[{'id':'role-test','receiver':'test','label':'Role test','from_role':'CLIENT','to_role':'ROUTER','changed_at':m.iso(BASE+3600)}]}
        (self.root/'performance-monitor.json').write_text(json.dumps(config))
        app=Flask(__name__);m.register_receiver_performance(app,self.root/'mesh.db');self.client=app.test_client()

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_read_only_endpoint_export_and_bounds(self,_):
        before=self.path.read_bytes()
        with patch('socket.create_connection',side_effect=AssertionError('Unexpected network connection')):
            r=self.client.get('/api/receiver-performance?experiment=role-test&hours=6')
        self.assertEqual(r.status_code,200,r.get_json())
        self.assertTrue(r.get_json()['passive']);self.assertEqual(r.headers['Cache-Control'],'no-store')
        csv=self.client.get('/api/receiver-performance?experiment=role-test&hours=6&format=csv')
        self.assertEqual(csv.status_code,200);self.assertIn('bad_counter_hours',csv.text)
        self.assertNotIn('raw_json',csv.text)
        self.assertEqual(self.client.get('/api/receiver-performance?experiment=role-test&hours=9999').status_code,400)
        self.assertEqual(self.client.get('/api/receiver-performance?experiment=../receiver.db&hours=6').status_code,400)
        self.assertEqual(self.client.post('/api/receiver-performance').status_code,405)
        self.assertEqual(self.path.read_bytes(),before)

    def test_config_cannot_escape_root_and_absent_config_is_disabled(self):
        with self.assertRaises(ValueError):m.safe_path(self.root,'../private.db')
        (self.root/'performance-monitor.json').unlink()
        self.assertFalse(self.client.get('/api/receiver-performance/config').get_json()['enabled'])

    @patch.object(m.time,'time',return_value=BASE+1800)
    def test_clean_baseline_excludes_old_samples_and_counter_pairs(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments']=[{'id':'fresh-baseline','receiver':'test','label':'Fresh baseline',
            'mode':'baseline','from_role':'ROUTER_LATE','to_role':'ROUTER_LATE',
            'changed_at':m.iso(BASE+600.25),'started_at':m.iso(BASE+600.25)}]
        path.write_text(json.dumps(config))
        with closing(sqlite3.connect(self.path)) as db:
            for i,r in enumerate([row(BASE+700,ident=700),stats(BASE+1210,1210,240,24)],10):
                db.execute('INSERT INTO packets VALUES('+','.join('?' for _ in range(len(r)+1))+')',[i,*r.values()])
            db.commit()
        before=self.path.read_bytes()
        response=self.client.get('/api/receiver-performance?experiment=fresh-baseline&hours=6')
        self.assertEqual(response.status_code,200,response.get_json())
        data=response.get_json();empty,baseline=data['phases']
        self.assertEqual(empty['elapsed_hours'],0)
        self.assertEqual(baseline['start'],m.iso(BASE+600.25))
        self.assertTrue(all(b['phase']=='after' for b in data['bins']))
        self.assertEqual(baseline['rf_packets'],1)
        self.assertEqual(baseline['counter_totals']['rx'],40)
        self.assertEqual(baseline['counter_rates']['rx'],240)
        self.assertEqual(baseline['channel']['samples'],2)
        self.assertFalse(data['comparison_ready'])
        csv=self.client.get('/api/receiver-performance?experiment=fresh-baseline&hours=6&format=csv').text
        self.assertEqual(len(csv.splitlines()),2);self.assertTrue(csv.splitlines()[1].startswith('baseline,'))
        self.assertEqual(self.path.read_bytes(),before)

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_reset_invalidates_previously_cached_experiment(self,_):
        url='/api/receiver-performance?experiment=role-test&hours=6'
        self.assertEqual(self.client.get(url).status_code,200)
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments']=[];path.write_text(json.dumps(config))
        self.assertEqual(self.client.get(url).status_code,400)
        self.assertFalse(self.client.get('/api/receiver-performance/config').get_json()['enabled'])

    @patch.object(m.time,'time',return_value=BASE+10*86400)
    def test_baseline_window_keeps_advancing_after_reset(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        trial=config['experiments'][0];trial.update(mode='baseline',started_at=m.iso(BASE),to_role='ROUTER_LATE')
        path.write_text(json.dumps(config))
        response=self.client.get('/api/receiver-performance?experiment=role-test&hours=6')
        self.assertEqual(response.status_code,200,response.get_json())
        baseline=response.get_json()['phases'][1]
        self.assertEqual(baseline['end'],m.iso(BASE+10*86400))
        self.assertEqual(baseline['start'],m.iso(BASE+10*86400-6*3600))

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_completed_baseline_never_includes_later_role_samples(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments'][0].update(mode='baseline',started_at=m.iso(BASE),ended_at=m.iso(BASE+500))
        path.write_text(json.dumps(config))
        result=self.client.get('/api/receiver-performance?experiment=role-test&hours=6')
        self.assertEqual(result.status_code,200,result.get_json())
        phase=result.get_json()['phases'][1]
        self.assertEqual(phase['end'],m.iso(BASE+500))
        self.assertEqual(phase['channel']['samples'],1)
        self.assertIsNone(phase['counter_rates']['rx'])

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_role_comparison_preserves_reset_and_reports_uncertainty(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments'][0].update(baseline_started_at=m.iso(BASE+50),last_from_role_at=m.iso(BASE+1200))
        path.write_text(json.dumps(config))
        result=self.client.get('/api/receiver-performance?experiment=role-test&hours=6')
        self.assertEqual(result.status_code,200,result.get_json())
        data=result.get_json()
        self.assertEqual(data['phases'][0]['start'],m.iso(BASE+50))
        self.assertEqual(data['phases'][0]['end'],m.iso(BASE+1200))
        self.assertEqual(data['phases'][1]['start'],m.iso(BASE+3600))
        self.assertEqual(data['role_uncertainty']['excluded_hours'],2/3)

    @patch.object(m.time,'time',return_value=BASE+200*86400)
    def test_long_windows_and_csv_use_full_requested_bounds_without_writes(self,_):
        before=self.path.read_bytes()
        options=self.client.get('/api/receiver-performance/config').get_json()['windows']
        self.assertEqual([w['hours'] for w in options],[6,24,72,168,336,720,1440,2160,4320])
        with patch('socket.create_connection',side_effect=AssertionError('Unexpected network connection')):
            for hours in (168,336,720,1440,2160,4320):
                with self.subTest(hours=hours):
                    query=f'/api/receiver-performance?experiment=role-test&hours={hours}'
                    response=self.client.get(query)
                    self.assertEqual(response.status_code,200,response.get_json())
                    data=response.get_json();old,new=data['phases']
                    self.assertEqual(old['start'],m.iso(BASE+3600-hours*3600))
                    self.assertEqual(new['end'],m.iso(BASE+3600+hours*3600))
                    self.assertEqual(data['hours'],hours)
                    self.assertTrue(data['passive'])
                    self.assertLessEqual(len(data['bins']),130)
                    csv=self.client.get(query+'&format=csv')
                    self.assertEqual(csv.status_code,200)
                    self.assertEqual(len(csv.text.splitlines()),3)
                    self.assertIn(old['start'],csv.text)
                    self.assertIn(new['end'],csv.text)
        self.assertEqual(self.path.read_bytes(),before)

    @patch.object(m.time,'time',return_value=BASE+200*86400)
    def test_long_completed_baseline_remains_frozen_at_its_recorded_boundaries(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments'][0].update(mode='baseline',started_at=m.iso(BASE+50),ended_at=m.iso(BASE+500))
        path.write_text(json.dumps(config))
        data=self.client.get('/api/receiver-performance?experiment=role-test&hours=4320').get_json()
        self.assertEqual(data['phases'][1]['start'],m.iso(BASE+50))
        self.assertEqual(data['phases'][1]['end'],m.iso(BASE+500))
        self.assertEqual(data['phases'][1]['rf_packets'],1)
        self.assertEqual(len(data['bins']),1)
        self.assertEqual(data['bucket_seconds'],3600)

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_long_window_bins_never_bridge_unconfirmed_roles_or_reset(self,_):
        path=self.root/'performance-monitor.json';config=json.loads(path.read_text())
        config['experiments'][0].update(baseline_started_at=m.iso(BASE+50),last_from_role_at=m.iso(BASE+1200))
        path.write_text(json.dumps(config))
        data=self.client.get('/api/receiver-performance?experiment=role-test&hours=4320').get_json()
        self.assertEqual(data['phases'][0]['start'],m.iso(BASE+50))
        self.assertEqual(data['phases'][0]['end'],m.iso(BASE+1200))
        self.assertEqual(data['phases'][1]['start'],m.iso(BASE+3600))
        self.assertEqual([b['phase'] for b in data['bins']],['before','unconfirmed','after'])
        for bucket in data['bins']:
            start,end=map(m.epoch,(bucket['time'],bucket['end']))
            self.assertGreaterEqual(start,BASE+50)
            if bucket['phase']=='before':self.assertLessEqual(end,BASE+1200)
            elif bucket['phase']=='after':self.assertGreaterEqual(start,BASE+3600)
            else:self.assertEqual(bucket['connected_hours'],0);self.assertIsNone(bucket['rf_per_hour'])

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_larger_windows_keep_the_existing_no_partial_results_guard(self,_):
        with patch.object(m,'MAX_ROWS',2):
            response=self.client.get('/api/receiver-performance?experiment=role-test&hours=4320')
        self.assertEqual(response.status_code,400)
        self.assertIn('No partial result was used',response.get_json()['error'])

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_repeated_roles_create_separate_bounded_comparisons_and_preserve_reset(self,_):
        self.automatic_reset()
        peer=self.peer_roles([(BASE-100,'ROUTER',{}),(BASE+100,'ROUTER_LATE',{}),(BASE+1000,'ROUTER_LATE',{}),
            (BASE+2000,'ROUTER',{}),(BASE+2600,'ROUTER',{}),(BASE+3000,'ROUTER_LATE',{}),
            (BASE+3500,'ROUTER_LATE',{}),(BASE+5000,'ROUTER',{})])
        originals={p:p.read_bytes() for p in [peer,self.path,self.root/'performance-monitor.json']}
        with patch('socket.create_connection',side_effect=AssertionError('Unexpected RF/network call')):
            config=self.client.get('/api/receiver-performance/config').get_json()
            self.assertEqual(len(config['experiments']),4)
            self.assertEqual(config['role_tracking']['test']['current_role'],'ROUTER')
            periods=config['role_tracking']['test']['periods']
            self.assertEqual([p['role'] for p in periods],['ROUTER_LATE','ROUTER','ROUTER_LATE','ROUTER'])
            self.assertEqual(periods[0]['start'],m.iso(BASE+50))
            latest=self.client.get('/api/receiver-performance?experiment=latest&hours=24').get_json()
            self.assertEqual(latest['experiment']['changed_at'],m.iso(BASE+5000))
            self.assertEqual(latest['phases'][0]['start'],m.iso(BASE+3000))
            self.assertEqual(latest['phases'][0]['end'],m.iso(BASE+3500))
            historical=next(t for t in config['experiments'] if t['changed_at']==m.iso(BASE+2000))
            data=self.client.get('/api/receiver-performance?experiment='+historical['id']+'&hours=24').get_json()
            self.assertEqual(data['phases'][1]['end'],m.iso(BASE+2600))
            self.assertEqual(data['phases'][0]['start'],m.iso(BASE+50))
            csv=self.client.get('/api/receiver-performance?experiment=latest&hours=24&format=csv').text
            self.assertTrue(csv.splitlines()[0].endswith(',role'))
            self.assertTrue(csv.splitlines()[1].endswith(',ROUTER_LATE'))
            self.assertTrue(csv.splitlines()[2].endswith(',ROUTER'))
        for p,value in originals.items():self.assertEqual(p.read_bytes(),value)

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_new_rf_role_invalidates_existing_comparison_cache_without_config_edits(self,_):
        self.automatic_reset()
        self.peer_roles([(BASE+100,'ROUTER_LATE',{}),(BASE+1000,'ROUTER_LATE',{}),(BASE+2000,'ROUTER',{}),(BASE+2600,'ROUTER',{})])
        first=self.client.get('/api/receiver-performance?experiment=latest&hours=6').get_json()
        config_before=(self.root/'performance-monitor.json').read_bytes()
        self.peer_roles([(BASE+3000,'ROUTER_LATE',{})])
        second=self.client.get('/api/receiver-performance?experiment=latest&hours=6').get_json()
        self.assertNotEqual(first['experiment']['id'],second['experiment']['id'])
        self.assertEqual(second['experiment']['to_role'],'ROUTER_LATE')
        old=self.client.get('/api/receiver-performance?experiment='+first['experiment']['id']+'&hours=6').get_json()
        self.assertEqual(old['phases'][1]['end'],m.iso(BASE+2600))
        self.assertEqual((self.root/'performance-monitor.json').read_bytes(),config_before)

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_role_evidence_rejects_buffered_mqtt_stale_self_and_mismatched_node(self,_):
        self.automatic_reset()
        self.peer_roles([(BASE+100,'ROUTER_LATE',{}),(BASE+1000,'ROUTER_LATE',{}),
            (BASE+1100,'ROUTER',{'observation_type':'BUFFERED'}),
            (BASE+1200,'ROUTER',{'raw':{'viaMqtt':True}}),
            (BASE+1300,'ROUTER',{'rx_time':BASE}),
            (BASE+1400,'ROUTER',{'peer':OWN}),
            (BASE+1500,'ROUTER',{'node_id':'!11111111'}),
            (BASE+1600,'ROUTER',{'raw':{'_collectorObservationType':'BUFFERED'}}),
            (BASE+1700,'ROUTER',{'transport':'TRANSPORT_INTERNAL'}),
            (BASE+2000,'ROUTER',{})])
        config=self.client.get('/api/receiver-performance/config').get_json()
        self.assertEqual(len(config['experiments']),2)
        self.assertEqual(config['experiments'][0]['changed_at'],m.iso(BASE+2000))
        self.assertEqual(config['experiments'][0]['last_from_role_at'],m.iso(BASE+1000))

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_relay_duplicates_and_out_of_order_nodeinfo_do_not_create_false_switches(self,_):
        self.automatic_reset()
        self.peer_roles([(BASE+100,'ROUTER_LATE',{}),(BASE+1000,'ROUTER_LATE',{}),(BASE+2000,'ROUTER',{}),
            (BASE+2010,'ROUTER_LATE',{'packet_id':BASE+1000,'rx_time':BASE+2005}),
            (BASE+2020,'ROUTER_LATE',{'rx_time':BASE+1999}),
            (BASE+2600,'ROUTER',{})])
        config=self.client.get('/api/receiver-performance/config').get_json()
        self.assertEqual(len(config['experiments']),2)
        self.assertEqual(config['role_tracking']['test']['current_role'],'ROUTER')

    @patch.object(m.time,'time',return_value=BASE+7200)
    def test_omitted_proto3_role_means_client_only_for_live_peer_nodeinfo(self,_):
        self.automatic_reset()
        self.peer_roles([(BASE+100,'ROUTER_LATE',{}),(BASE+1000,None,{})])
        config=self.client.get('/api/receiver-performance/config').get_json()
        self.assertEqual(config['experiments'][0]['to_role'],'CLIENT')
        self.assertEqual(config['role_tracking']['test']['current_role'],'CLIENT')


if __name__=='__main__':unittest.main()
