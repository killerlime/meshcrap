import json,sqlite3,sys,tempfile,unittest
from contextlib import closing
from pathlib import Path
from flask import Flask
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'source/dashboard'))
from node_info_updates import updates,register_node_info_updates

class NodeInfoUpdatesTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'mesh.db'
        with closing(sqlite3.connect(self.path)) as db,db:
            db.executescript('''CREATE TABLE nodes(node_num INTEGER PRIMARY KEY,node_id TEXT,long_name TEXT,short_name TEXT,hw_model TEXT,role TEXT,updated_at TEXT,last_heard INTEGER);
                CREATE TABLE packets(row_id INTEGER PRIMARY KEY,from_num INTEGER,rx_time INTEGER,collector_time TEXT,portnum TEXT,observation_type TEXT,transport TEXT,raw_json TEXT);
                CREATE INDEX idx_packets_portnum ON packets(portnum);
                INSERT INTO nodes VALUES(1,'!00000001','First','ONE','RAK4631','CLIENT','2026-01-01T00:00:01+00:00',1767225600);''')
        self.now=1767225601
    def packet(self,row,**options):
        value=dict(row_id=row,from_num=1,rx_time=self.now,collector_time='2026-01-01T00:00:00+00:00',portnum='NODEINFO_APP',observation_type='LIVE',transport='TRANSPORT_LORA',raw_json='{}');value.update(options)
        with closing(sqlite3.connect(self.path)) as db,db:db.execute('INSERT INTO packets VALUES('+','.join('?' for _ in value)+')',list(value.values()))
    def test_fresh_update_and_quiet_cursor(self):
        self.packet(1);first=updates(self.path,now=self.now)
        self.assertEqual(first['nodes'][0]['long_name'],'First');self.assertEqual(first['cursor'],1)
        self.assertEqual(updates(self.path,1,self.now)['nodes'],[])
        with closing(sqlite3.connect(self.path)) as db,db:db.execute("UPDATE nodes SET long_name='Renamed',updated_at='2026-01-01T00:00:02+00:00'")
        self.packet(2,rx_time=self.now+1)
        self.assertEqual(updates(self.path,1,self.now+1)['nodes'][0]['long_name'],'Renamed')
    def test_buffered_mqtt_and_stale_do_not_announce(self):
        self.packet(1,observation_type='BUFFERED');self.packet(2,raw_json=json.dumps({'viaMqtt':True}));self.packet(3,rx_time=self.now-121);self.packet(4,portnum='TEXT_MESSAGE_APP')
        result=updates(self.path,0,self.now);self.assertEqual(result['nodes'],[]);self.assertEqual(result['cursor'],3)
    def test_waits_for_metadata_transaction(self):
        self.packet(1,collector_time='2026-01-01T00:00:02+00:00')
        result=updates(self.path,0,self.now);self.assertEqual(result,{'cursor':0,'nodes':[],'more':False})
        with closing(sqlite3.connect(self.path)) as db,db:db.execute("UPDATE nodes SET long_name='Current',updated_at='2026-01-01T00:00:03+00:00'")
        self.assertEqual(updates(self.path,0,self.now)['nodes'][0]['long_name'],'Current')
    def test_missing_and_mismatched_node_not_added(self):
        self.packet(1,from_num=2)
        with closing(sqlite3.connect(self.path)) as db,db:db.execute("UPDATE nodes SET node_id='!00000003'")
        self.packet(2);self.assertEqual(updates(self.path,0,self.now)['nodes'],[])
    def test_batches_advance_without_skipping(self):
        for row in range(1,106):self.packet(row)
        first=updates(self.path,0,self.now);self.assertTrue(first['more']);self.assertEqual(first['cursor'],100)
        self.assertEqual(updates(self.path,100,self.now)['cursor'],105)
    def test_route_validation_and_no_store(self):
        app=Flask(__name__);register_node_info_updates(app,self.path);client=app.test_client()
        for cursor in ('-1','oops','9223372036854775808','١'):
            self.assertEqual(client.get('/api/node-info/updates',query_string={'after':cursor}).status_code,400)
        response=client.get('/api/node-info/updates?after=0');self.assertEqual(response.status_code,200);self.assertEqual(response.headers['Cache-Control'],'no-store')
    def test_indexed_quiet_read(self):
        with closing(sqlite3.connect(self.path)) as db,db:
            plan=' '.join(str(x) for row in db.execute("EXPLAIN QUERY PLAN SELECT row_id FROM packets WHERE portnum='NODEINFO_APP' AND row_id>100 ORDER BY row_id LIMIT 100") for x in row)
        self.assertIn('idx_packets_portnum',plan);self.assertNotIn('SCAN packets',plan)

if __name__=='__main__':unittest.main()
