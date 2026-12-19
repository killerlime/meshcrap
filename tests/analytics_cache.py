"""Per-view analytics expiry, write invalidation, and compression; no network."""
import gzip
import importlib.util
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from flask import Flask, jsonify

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(os.environ.get('MESHCRAP_PERFORMANCE_TEST_SOURCE', ROOT/'source/dashboard/performance.py'))
spec = importlib.util.spec_from_file_location('analytics_performance', SOURCE)
performance = importlib.util.module_from_spec(spec)
spec.loader.exec_module(performance)


class AnalyticsCacheTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.testing = True
        self.counts = {'noc':0,'summary':0,'map':0}
        self.clock = 100
        self.patch = patch.object(performance,'monotonic',side_effect=lambda:self.clock)
        self.patch.start()
        for route in self.counts:
            def read(name=route):
                self.counts[name]+=1
                return jsonify(route=name,generation=self.counts[name],padding='x'*2000)
            self.app.add_url_rule('/api/'+route,route,read)
        self.comparison_calls = 0
        def comparison():
            self.comparison_calls += 1
            response = jsonify(samples=[{'receiver':'Example','snr':3.5,'packets':20}]*100)
            response.headers['Cache-Control'] = 'private, max-age=0'
            return response
        self.app.add_url_rule('/api/receiver-comparison','comparison',comparison,methods=['GET','POST'])
        self.app.add_url_rule('/change','change',lambda:jsonify(ok=True),methods=['POST'])
        self.app.add_url_rule('/rejected','rejected',lambda:(jsonify(error='Rejected'),400),methods=['POST'])
        performance.register_performance(self.app)
        self.client = self.app.test_client()

    def tearDown(self):
        self.patch.stop()

    def test_noc_expires_at_sixty_seconds_other_views_at_five(self):
        for path in self.counts:
            self.assertEqual(self.client.get('/api/'+path).headers['X-Analytics-Cache'],'miss')
        self.clock+=5
        self.assertEqual(self.client.get('/api/noc').headers['X-Analytics-Cache'],'hit')
        for path in ('summary','map'):
            self.assertEqual(self.client.get('/api/'+path).headers['X-Analytics-Cache'],'miss')
        self.clock=159.999
        self.assertEqual(self.client.get('/api/noc').get_json()['generation'],1)
        self.clock=160
        self.assertEqual(self.client.get('/api/noc').get_json()['generation'],2)

    def test_successful_write_invalidates_all_views(self):
        for path in self.counts:self.client.get('/api/'+path)
        self.clock+=1
        self.client.post('/change')
        for path in self.counts:
            response=self.client.get('/api/'+path)
            self.assertEqual(response.headers['X-Analytics-Cache'],'miss')
            self.assertEqual(response.get_json()['generation'],2)

    def test_rejected_write_keeps_successful_snapshots(self):
        self.client.get('/api/noc')
        self.client.post('/rejected')
        self.assertEqual(self.client.get('/api/noc').headers['X-Analytics-Cache'],'hit')

    def test_different_scopes_do_not_share_response(self):
        self.client.get('/api/noc?hours=4')
        self.assertEqual(self.client.get('/api/noc?hours=24').headers['X-Analytics-Cache'],'miss')
        self.assertEqual(self.client.get('/api/noc?hours=4').headers['X-Analytics-Cache'],'hit')

    def test_cached_and_uncached_gzip_have_same_json(self):
        first=self.client.get('/api/noc',headers={'Accept-Encoding':'gzip'})
        second=self.client.get('/api/noc',headers={'Accept-Encoding':'gzip'})
        plain=self.client.get('/api/noc')
        self.assertEqual(first.headers['Content-Encoding'],'gzip')
        self.assertEqual(second.headers['X-Analytics-Cache'],'hit')
        self.assertEqual(json.loads(gzip.decompress(first.data)),plain.get_json())
        self.assertEqual(gzip.decompress(first.data),gzip.decompress(second.data))
        self.assertEqual(plain.headers['Cache-Control'],'no-store')


    def test_comparison_gzip_preserves_exact_body_without_adding_cache(self):
        plain=self.client.get('/api/receiver-comparison')
        compressed=self.client.get('/api/receiver-comparison',headers={'Accept-Encoding':'gzip'})
        again=self.client.get('/api/receiver-comparison',headers={'Accept-Encoding':'gzip'})
        self.assertNotIn('/api/receiver-comparison',performance.PATHS)
        self.assertEqual(compressed.headers['Content-Encoding'],'gzip')
        self.assertEqual(gzip.decompress(compressed.data),plain.data)
        self.assertEqual(gzip.decompress(again.data),plain.data)
        self.assertLess(len(compressed.data),len(plain.data))
        self.assertEqual(self.comparison_calls,3,'every comparison request still invokes its route')
        for response in (plain,compressed,again):
            self.assertEqual(response.headers['Cache-Control'],'private, max-age=0')
            self.assertNotIn('X-Analytics-Cache',response.headers)
            self.assertIn('Accept-Encoding',response.vary)
        self.assertNotIn('Content-Encoding',plain.headers)

    def test_comparison_compresses_only_eligible_gets(self):
        plain=self.client.get('/api/receiver-comparison')
        for headers in ({},{'Accept-Encoding':'gzip;q=0'},{'Accept-Encoding':'gzip','Range':'bytes=0-99'}):
            response=self.client.get('/api/receiver-comparison',headers=headers)
            self.assertNotIn('Content-Encoding',response.headers)
            self.assertEqual(response.data,plain.data)
        posted=self.client.post('/api/receiver-comparison',headers={'Accept-Encoding':'gzip'})
        self.assertNotIn('Content-Encoding',posted.headers)
        self.assertEqual(posted.data,plain.data)
        head=self.client.head('/api/receiver-comparison',headers={'Accept-Encoding':'gzip'})
        self.assertNotIn('Content-Encoding',head.headers)
        self.assertEqual(head.data,b'')


    def test_explorer_compression_preserves_cache_policy_and_etag(self):
        calls=[]
        def report():
            calls.append(1)
            response=jsonify(rows=['evidence']*1000)
            response.set_etag('report-one')
            response.headers['Cache-Control']='private, no-cache'
            return response
        self.app.add_url_rule('/api/explorer/test-report','test-report',report)
        plain=self.client.get('/api/explorer/test-report')
        compressed=self.client.get('/api/explorer/test-report',headers={'Accept-Encoding':'gzip'})
        self.assertEqual(gzip.decompress(compressed.data),plain.data)
        self.assertEqual(compressed.get_etag(),('report-one',True))
        self.assertEqual(compressed.headers['Cache-Control'],'private, no-cache')
        self.assertEqual(len(calls),2)
        self.assertNotIn('X-Analytics-Cache',compressed.headers)


if __name__=='__main__':
    unittest.main()
