"""LNA snapshot sharing, invalidation, failures and restored-index regressions."""
import json,os,pathlib,sqlite3,sys,tempfile,threading,time,unittest
from concurrent.futures import ThreadPoolExecutor
from flask import Flask,jsonify
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]/'source/dashboard'))
import lna_cache as CACHE

class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        (self.root / 'reports').mkdir()
        self.config = self.root / 'reports/lna-experiment.json'
        self.write_config('2024-01-15T21:00:00+00:00')
        self.db = self.root / 'mesh.db'
        with CACHE._lock:
            CACHE._cache.clear()
            CACHE._pending.clear()
            CACHE._bytes = 0

    def tearDown(self):
        self.temp.cleanup()

    def write_config(self, transition):
        temporary = self.config.with_suffix('.new')
        temporary.write_text(json.dumps(dict(transitions=[dict(time_utc=transition, state='ON')])),
                             encoding='utf-8')
        old = self.config.stat().st_mtime_ns if self.config.exists() else 0
        if old:
            os.utime(temporary, ns=(old + 1_000_000, old + 1_000_000))
        temporary.replace(self.config)

    def test_six_concurrent_requests_compute_once(self):
        app = Flask('concurrent')
        count = 0
        counter_lock = threading.Lock()
        entered, release = threading.Event(), threading.Event()
        barrier = threading.Barrier(6)

        @app.get('/api/rf-health-hourly')
        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            with counter_lock:
                count += 1
                sequence = count
            entered.set()
            if not release.wait(3):
                raise RuntimeError('Test worker was not released')
            return jsonify(sequence=sequence)

        def load(index):
            barrier.wait(timeout=3)
            with app.test_client() as client:
                response = client.get('/api/rf-health-hourly?hours=48&cache_buster=' + str(index))
                return response.status_code, response.get_json(), response.headers.get('X-LNA-Cache')

        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs = [pool.submit(load, index) for index in range(6)]
            self.assertTrue(entered.wait(3))
            time.sleep(.05)
            release.set()
            results = [job.result(timeout=3) for job in jobs]
        self.assertEqual(count, 1)
        self.assertEqual([status for status, _, _ in results], [200] * 6)
        self.assertEqual([body for _, body, _ in results], [dict(sequence=1)] * 6)
        self.assertEqual(sum(label == 'miss' for _, _, label in results), 1)

    def test_internal_hourly_calls_share_across_three_routes_and_scopes_stay_separate(self):
        app = Flask('internal')
        count = 0

        @app.get('/api/rf-health-hourly')
        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            count += 1
            return jsonify(computation=count)

        @app.get('/api/lna-analysis')
        @CACHE.shared_lna_snapshot(self.db)
        def analysis():
            return jsonify(hourly=app.view_functions['hourly']().get_json())

        @app.get('/api/lna-noise')
        @CACHE.shared_lna_snapshot(self.db)
        def noise():
            return jsonify(hourly=app.view_functions['hourly']().get_json())

        with app.test_client() as client:
            a = client.get('/api/rf-health-hourly?hours=48').get_json()
            b = client.get('/api/lna-analysis?hours=48&device_mode=all').get_json()
            c = client.get('/api/lna-noise?hours=48&cache_buster=19').get_json()
            self.assertEqual([a['computation'], b['hourly']['computation'], c['hourly']['computation']], [1, 1, 1])
            self.assertEqual(count, 1)
            self.assertEqual(client.get('/api/rf-health-hourly?hours=24').get_json()['computation'], 2)
            self.assertEqual(client.get('/api/rf-health-hourly?hours=48&device_mode=CLIENT').get_json()['computation'], 3)
            self.assertEqual(client.get('/api/rf-health-hourly?hours=48&node_group=only_local').get_json()['computation'], 4)

    def test_atomic_backdated_transition_invalidates_current_snapshot_immediately(self):
        app = Flask('config')
        count = 0

        @app.get('/api/rf-health-hourly')
        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            count += 1
            data = json.loads(self.config.read_text(encoding='utf-8'))
            return jsonify(computation=count, transitions=data['transitions'])

        with app.test_client() as client:
            self.assertEqual(client.get('/api/rf-health-hourly').get_json()['computation'], 1)
            self.assertEqual(client.get('/api/rf-health-hourly').headers['X-LNA-Cache'], 'hit')
            self.write_config('2024-01-15T16:00:00+00:00')
            response = client.get('/api/rf-health-hourly')
            self.assertEqual(response.headers['X-LNA-Cache'], 'miss')
            self.assertEqual(response.get_json(), dict(computation=2, transitions=[dict(time_utc='2024-01-15T16:00:00+00:00', state='ON')]))

    def test_http_error_is_not_cached(self):
        app = Flask('http_error')
        count = 0

        @app.get('/api/rf-health-hourly')
        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            count += 1
            return (jsonify(error='temporary'), 503) if count == 1 else jsonify(recovered=True)

        with app.test_client() as client:
            self.assertEqual(client.get('/api/rf-health-hourly').status_code, 503)
            self.assertEqual(client.get('/api/rf-health-hourly').get_json(), dict(recovered=True))
            self.assertEqual(count, 2)

    def test_exception_releases_pending_and_is_not_cached(self):
        app = Flask('exception')
        count = 0

        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            count += 1
            if count == 1:
                raise RuntimeError('Synthetic database failure')
            return jsonify(recovered=True)

        with app.test_request_context('/api/rf-health-hourly'):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic database failure'):
                hourly()
            self.assertFalse(CACHE._pending)
            self.assertEqual(hourly().get_json(), dict(recovered=True))
            self.assertEqual(count, 2)

    def test_expired_snapshot_recomputes(self):
        app = Flask('expiry')
        count = 0

        @CACHE.shared_lna_snapshot(self.db)
        def hourly():
            nonlocal count
            count += 1
            return jsonify(sequence=count)

        with app.test_request_context('/api/rf-health-hourly'):
            self.assertEqual(hourly().get_json()['sequence'], 1)
            with CACHE._lock:
                for key, item in list(CACHE._cache.items()):
                    CACHE._cache[key] = (item[0] - CACHE._TTL - 1, *item[1:])
            self.assertEqual(hourly().get_json()['sequence'], 2)


class IndexTests(unittest.TestCase):
    def test_time_index_preserves_results_and_falls_back_safely(self):
        with sqlite3.connect(':memory:') as db:
            db.execute('CREATE TABLE packets(row_id INTEGER PRIMARY KEY,collector_time TEXT,from_num INTEGER)')
            db.executemany('INSERT INTO packets VALUES(?,?,?)',[(1,'2024-01-15T18:00:00Z',1),(2,'2024-01-15T17:00:00Z',1),(3,'2024-01-15T16:00:00Z',2)])
            query='SELECT * FROM packets WHERE from_num=? AND collector_time>=? ORDER BY row_id'
            args=(1,'2024-01-15T16:00:00Z');expected=db.execute(query,args).fetchall()
            self.assertEqual(CACHE.prefer_lna_time_index(db,query),query)
            db.execute('CREATE INDEX idx_packets_collector_time ON packets(collector_time)')
            chosen=CACHE.prefer_lna_time_index(db,query)
            self.assertIn('INDEXED BY',chosen)
            self.assertEqual(db.execute(chosen,args).fetchall(),expected)
            for sql in ('CREATE INDEX idx_packets_collector_time ON packets(collector_time,from_num)','CREATE INDEX idx_packets_collector_time ON packets(collector_time)\nWHERE\tfrom_num=1'):
                db.execute('DROP INDEX idx_packets_collector_time');db.execute(sql)
                self.assertEqual(CACHE.prefer_lna_time_index(db,query),query)

if __name__=='__main__':unittest.main(verbosity=2)
