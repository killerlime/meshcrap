"""CSV, privacy/provenance, atomic import and bounded cell aggregation tests."""
import csv
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from flask import Flask
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'source/dashboard'))
from signal_surveys import parse_csv,cells,SurveyStore,register_signal_surveys,HEADER

STAMP=1797000000000
CSV=','.join(HEADER)+f'\n{STAMP},44.1,-94.2,8,!12345678,-100,-2.5,true\n{STAMP+1000},44.1,-94.2,,!23456789,-110,,false\n'

class Signals(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name);self.store=SurveyStore(self.root)
    def tearDown(self):self.temp.cleanup()
    def body(self,**change):return dict(csv=CSV,receiver='!34567890',preset='MEDIUM_FAST',label='Private field trip',**change)
    def test_official_csv_and_optional_measurements(self):
        rows,counts=parse_csv(CSV);self.assertEqual(len(rows),2);self.assertEqual(counts['source_rows'],2);self.assertIsNone(rows[1][3]);self.assertIsNone(rows[1][6]);self.assertEqual(rows[0][7],1)
    def test_malformed_and_nonfinite_values_reject_whole_import(self):
        for text in [CSV.replace('44.1','nan'),CSV.replace('-100','-999'),CSV.replace('true','maybe'),CSV.replace('time_ms','time'),CSV+'bad,row\n']:
            with self.assertRaises((ValueError,csv.Error)):self.store.import_csv(dict(self.body(),csv=text))
            self.assertFalse(self.store.path.exists())
    def test_preview_creates_no_store_and_does_not_touch_collector(self):
        result=self.store.import_csv(self.body(),True);self.assertEqual(result['readings'],2);self.assertFalse(self.store.path.exists());self.assertFalse((self.root/'mesh.db').exists())
    def test_import_is_idempotent_and_export_order_preserved(self):
        a=self.store.import_csv(self.body());b=self.store.import_csv(self.body());self.assertFalse(a['duplicate']);self.assertTrue(b['duplicate']);self.assertEqual(len(self.store.sessions()),1);self.assertEqual(len(self.store.samples(a['id'])),2)
        if os.name != 'nt':self.assertEqual(self.store.path.stat().st_mode&0o077,0)
    def test_excluded_sender_is_not_stored(self):
        (self.root/'node-exclusions.json').write_text(json.dumps({'version':1,'excluded_nodes':[{'node_id':'!12345678'}]}))
        p=self.store.import_csv(self.body());self.assertEqual(p['excluded_rows'],1);self.assertEqual(self.store.samples(p['id'])[0][4],'!23456789')
    def test_invalid_receiver_and_self_reception_rejected(self):
        for receiver in ['!00000000','https://example.com','!12345678']:
            with self.assertRaises(ValueError):self.store.import_csv(dict(self.body(),receiver=receiver))
    def test_cells_exclude_unknown_accuracy_and_do_not_add_heat_for_repeats(self):
        rows,_=parse_csv(CSV);a=cells(rows);b=cells(rows*10)
        self.assertEqual(a['mapped_readings'],1);self.assertEqual(a['excluded_from_map'],1)
        self.assertEqual(len(a['cells']),len(b['cells']));self.assertEqual(a['cells'][0]['value'],b['cells'][0]['value'])
        self.assertEqual(cells(rows,metric='rssi',include_approximate=True)['mapped_readings'],2)
    def test_direct_only_does_not_relabel_unknown(self):
        rows,_=parse_csv(CSV);rows=[(*s[:7],None) for s in rows]
        self.assertEqual(cells(rows,direct_only=True)['mapped_readings'],0)
    def test_routes_require_explicit_admin_and_same_origin(self):
        app=Flask(__name__);security=type('Security',(),{'admin':lambda self:False})();app.extensions['dashboard_security']=security
        register_signal_surveys(app,self.root/'mesh.db');client=app.test_client()
        self.assertEqual(client.get('/api/signal-surveys').json['sessions'],[])
        self.assertEqual(client.post('/api/signal-surveys/import',json=self.body(),headers={'Origin':'http://localhost'}).status_code,401)
        security.admin=lambda:True
        self.assertEqual(client.post('/api/signal-surveys/import',json=self.body(),headers={'Origin':'http://evil'}).status_code,403)
        preview=client.post('/api/signal-surveys/preview',json=self.body(),headers={'Origin':'http://localhost'});self.assertEqual(preview.status_code,200);self.assertFalse(self.store.path.exists())
        result=client.post('/api/signal-surveys/import',json=self.body(),headers={'Origin':'http://localhost'});self.assertEqual(result.status_code,200)
        data=client.get('/api/signal-surveys/'+result.json['id']);self.assertEqual(data.status_code,200);self.assertEqual(data.json['mapped_readings'],1)
        exported=client.get('/api/signal-surveys/'+result.json['id']+'?format=csv');self.assertEqual(exported.status_code,200);self.assertEqual(len(parse_csv(exported.text)[0]),2)
    def test_path_traversal_and_invalid_grid_rejected(self):
        with self.assertRaises(ValueError):self.store.samples('../../mesh.db')
        with self.assertRaises(ValueError):cells([],size=1)

if __name__=='__main__':unittest.main()
