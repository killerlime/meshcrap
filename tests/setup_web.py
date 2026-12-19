"""First-run security, atomic configuration and no-radio behavior."""
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import meshcrap
import setup_web as wizard

class SetupTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/'config.json';self.now=100
        self.defaults=json.loads((ROOT/'config.example.json').read_text())
        self.session=wizard.SetupSession(self.path,self.defaults,meshcrap.load_config,clock=lambda:self.now)
        self.client=self.session.app().test_client()
        self.auth={'Authorization':'Bearer '+self.session.token}

    def preview(self,form=None):
        return self.client.post('/api/preview',json=form or {'app_title':'Test instance','radio_mode':'none'},headers=self.auth)

    def test_token_required_and_not_in_page_or_urls(self):
        self.assertEqual(self.client.get('/api/start').status_code,401)
        self.assertEqual(self.client.get('/api/start',headers={'Authorization':'Bearer '+'x'*43}).status_code,401)
        self.assertEqual(self.client.get('/api/start',headers={'Authorization':'Bearer café'}).status_code,401)
        self.assertEqual(self.client.get('/api/start',headers=self.auth).status_code,200)
        with self.client.get('/') as response:self.assertNotIn(self.session.token,response.get_data(as_text=True))
        script=(ROOT/'setup-ui/setup.js').read_text();self.assertIn('history.replaceState',script)
        self.assertNotIn('localStorage',script);self.assertNotIn('sessionStorage',script)

    def test_host_origin_and_framing_protections(self):
        self.assertEqual(self.client.get('/api/start',base_url='http://attacker.example',headers=self.auth).status_code,400)
        self.assertEqual(self.client.get('/api/start',headers=self.auth|{'Origin':'https://attacker.example'}).status_code,403)
        self.assertEqual(self.client.get('/api/start',headers=self.auth|{'Origin':'null'}).status_code,403)
        result=self.client.get('/api/start',headers=self.auth|{'Origin':'http://localhost'})
        self.assertEqual(result.status_code,200);self.assertEqual(result.headers['X-Frame-Options'],'DENY')
        self.assertEqual(result.headers['Cache-Control'],'no-store');self.assertIn("frame-ancestors 'none'",result.headers['Content-Security-Policy'])

    def test_preview_does_not_save_or_contact_radio_or_upstream(self):
        with patch('socket.create_connection',side_effect=AssertionError('No receiver connections in setup')),patch('urllib.request.urlopen',side_effect=AssertionError('No upstream calls in setup')):
            result=self.preview();self.assertEqual(result.status_code,200)
        self.assertFalse(self.path.exists());self.assertEqual(list(self.path.parent.iterdir()),[])
        config=result.json['settings']
        for name in ('enable_potato','enable_radio_controls','secondary_enable_controls','enable_weather'):self.assertFalse(config[name])

    def test_commit_requires_review_and_is_one_use(self):
        self.assertEqual(self.client.post('/api/finish',json={'app_title':'bypass'},headers=self.auth).status_code,400)
        preview=self.preview().json
        self.assertEqual(self.client.post('/api/finish',json={'preview_id':'invalid'},headers=self.auth).status_code,409)
        result=self.client.post('/api/finish',json={'preview_id':preview['preview_id']},headers=self.auth)
        self.assertEqual(result.status_code,200);self.assertTrue(self.path.exists())
        config,_=meshcrap.load_config(self.path);self.assertEqual(config['app_title'],'Test instance')
        self.assertEqual(self.client.get('/api/start',headers=self.auth).status_code,410)
        self.assertTrue(self.session.completed)

    def test_existing_and_concurrent_configurations_are_preserved(self):
        original=b'{"app_title":"Existing instance"}\n';self.path.write_bytes(original)
        self.assertEqual(self.client.get('/api/start',headers=self.auth).status_code,409)
        self.assertEqual(self.preview().status_code,409);self.assertEqual(self.path.read_bytes(),original)
        self.path.unlink();preview=self.preview().json;self.path.write_bytes(original)
        self.assertEqual(self.client.post('/api/finish',json={'preview_id':preview['preview_id']},headers=self.auth).status_code,409)
        self.assertEqual(self.path.read_bytes(),original)

    def test_expired_review_and_session_are_rejected(self):
        preview=self.preview().json;self.now+=301
        self.assertEqual(self.client.post('/api/finish',json={'preview_id':preview['preview_id']},headers=self.auth).status_code,409)
        self.now+=1800;self.assertEqual(self.client.get('/api/start',headers=self.auth).status_code,410)

    def test_controls_credentials_and_forwarding_cannot_be_enabled_by_request(self):
        for key in ('enable_potato','enable_radio_controls','password','api_token','config_path'):
            self.assertEqual(self.preview({'radio_mode':'none',key:True}).status_code,400,key)

    def test_receiver_and_secondary_identity_validation(self):
        form={'radio_mode':'pi','radio_host':'bridge.example','receiver_id':'!12345678'}
        self.assertEqual(self.preview(form).status_code,200)
        for update in ({'receiver_id':'!00000000'},{'receiver_id':'!ffffffff'},{'radio_port':True},{'radio_host':'host;command'}):
            self.assertEqual(self.preview(form|update).status_code,400,update)
        both=form|{'secondary_enabled':True,'secondary_radio_host':'bridge.example','secondary_receiver_id':'!12345678'}
        self.assertEqual(self.preview(both).status_code,400)
        both.update(secondary_radio_host='second.example',secondary_receiver_id='!23456789')
        self.assertEqual(self.preview(both).status_code,200)

    def test_private_network_is_explicit_and_internet_access_is_refused(self):
        form={'radio_mode':'none','access_mode':'private','browser_host':'console.example','client_network':'0.0.0.0/0'}
        self.assertEqual(self.preview(form).status_code,400)
        form['client_network']='8.8.8.0/24';self.assertEqual(self.preview(form).status_code,400)
        form['client_network']='127.0.0.0/8';result=self.preview(form)
        self.assertEqual(result.status_code,200);self.assertEqual(result.json['settings']['bind_host'],'0.0.0.0')

    def test_static_assets_do_not_expose_files_or_inline_untrusted_html(self):
        with self.client.get('/assets/setup.js') as response:self.assertEqual(response.status_code,200)
        self.assertEqual(self.client.get('/assets/setup_web.py').status_code,404)
        result=self.preview({'app_title':'<img src=x onerror=alert(1)> {{7*7}}','radio_mode':'none'})
        self.assertEqual(result.status_code,200)
        self.assertIn('dd.textContent=String(value)',(ROOT/'setup-ui/setup.js').read_text())
        self.assertNotIn('innerHTML',(ROOT/'setup-ui/setup.js').read_text())

    def test_tls_keys_are_fresh_private_and_temporary(self):
        with tempfile.TemporaryDirectory() as first,tempfile.TemporaryDirectory() as second:
            pair,a=wizard._certificate(first,('localhost','127.0.0.1'))
            _,b=wizard._certificate(second,('localhost','127.0.0.1'))
            self.assertNotEqual(a,b);self.assertTrue(all(Path(p).is_file() for p in pair))
            if sys.platform!='win32':self.assertEqual(Path(pair[1]).stat().st_mode&0o777,0o600)
        self.assertFalse(Path(pair[1]).exists())

if __name__=='__main__':unittest.main(verbosity=2)
