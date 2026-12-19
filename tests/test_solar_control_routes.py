"""Remote administration stays admin-only, bounded, passive unless explicitly sent."""
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from flask import Flask

TARGET = '!01234567'

BASE = Path(__file__).resolve().parents[1] / 'source/dashboard'
spec = importlib.util.spec_from_file_location('solar_control_web', BASE / 'solar_control_web.py')
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)

class Security:
    allowed = False
    def admin(self): return self.allowed
    def routine(self): return True

class Routes(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.result = {'ok': True, 'data': {'configured': True}}
        self.error = None
        self.app = Flask(__name__, template_folder=str(BASE / 'templates'))
        self.app.config.update(TESTING=True, RADIO_CONTROLS_ENABLED=True)
        self.security = Security()
        self.app.extensions['dashboard_security'] = self.security
        web.register_solar_control(self.app, dispatch=self.dispatch)
        self.client = self.app.test_client()
    def dispatch(self, body):
        self.calls.append(body)
        if self.error: raise self.error
        if isinstance(self.result, dict) and isinstance(self.result.get('data'), dict) and 'target_id' in body:
            result = dict(self.result, data=dict(self.result['data']))
            result['data'].setdefault('target_id', body['target_id'])
            return result
        return self.result
    def post(self, body, origin='http://localhost', target=True):
        if target and body.get('action') != 'solar_targets':
            body = dict(body, target_id=body.get('target_id', TARGET))
        return self.client.post('/api/solar-control/action', json=body, headers={'Origin': origin})
    def test_shell_never_calls_radio_or_saved_state(self):
        response = self.client.get('/solar-control')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'Remote admin', response.data)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertFalse(self.calls)

    def test_target_list_neutralizes_legacy_collector_preference(self):
        self.security.allowed = True
        self.result = {'ok': True, 'data': {'default_target_id': TARGET,
                       'targets': [{'target_id': TARGET, 'default': True, 'key_status': 'pinned'}]}}
        response = self.post({'action': 'solar_targets'})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()['data']
        self.assertIsNone(data['default_target_id'])
        self.assertFalse(data['targets'][0]['default'])
        self.assertEqual(data['targets'][0]['key_status'], 'pinned')
        self.assertEqual(self.calls, [{'action': 'solar_targets'}])
    def test_admin_required_even_for_saved_report_and_routine_session(self):
        for body in ({'action':'solar_state'}, {'action':'solar_report'}, {'action':'solar_read','section':'metadata','request_id':'a'*32}):
            self.assertEqual(self.post(body).status_code, 401)
        self.assertEqual(self.client.get('/api/solar-control/report?target_id='+TARGET).status_code, 401)
        self.assertFalse(self.calls)
    def test_missing_security_fails_closed(self):
        del self.app.extensions['dashboard_security']
        self.assertEqual(self.post({'action':'solar_state'}).status_code, 401)
        self.assertEqual(self.client.get('/api/solar-control/report?target_id='+TARGET).status_code, 401)
    def test_origin_and_json_required(self):
        self.security.allowed = True
        for origin in ('https://outside.example', '', 'null'):
            self.assertEqual(self.post({'action':'solar_state'}, origin).status_code, 403)
        self.assertEqual(self.client.post('/api/solar-control/action',data='{}',headers={'Origin':'http://localhost'}).status_code,403)
        self.assertFalse(self.calls)
    def test_exact_action_shapes_and_target_pinning(self):
        self.security.allowed = True
        for body in ({'action':'arbitrary'}, {'action':'solar_operation','operation':'cancel_reboot','request_id':'a'*32}, {'action':'solar_state','target':'!01234567'}, {'action':'solar_state','receiver':'other'}, {'action':'solar_read','section':'metadata'}, {'action':'solar_read','section':'../../x','request_id':'a'*32}, {'action':'solar_operation','operation':'factory_reset','request_id':'a'*32,'node_id':'!01234567'}, {'action':'solar_operation','operation':'reboot','request_id':'a'*32,'node_id':'!01234567'}):
            self.assertEqual(self.post(body).status_code,400,body)
        self.assertFalse(self.calls)
    def test_size_depth_and_numeric_bounds(self):
        self.security.allowed=True
        self.assertEqual(self.post({'action':'solar_state','junk':'x'*65536}).status_code,413)
        nested=True
        for _ in range(12): nested={'item':nested}
        for changes in ({'number':float('nan')},{'number':float('inf')},{'number':10**1000},nested):
            self.assertEqual(self.post({'action':'solar_preview','section':'config.device','revision':'a'*64,'changes':changes}).status_code,400)
        self.assertFalse(self.calls)
    def test_secret_and_prototype_changes_rejected(self):
        self.security.allowed=True
        for key in ('password','private_key','admin_keys','session_passkey','psk','fixed_pin','pin','constructor','__proto__'):
            self.assertEqual(self.post({'action':'solar_preview','section':'config.device','revision':'a'*64,'changes':{key:'hidden'}}).status_code,400,key)
        self.assertFalse(self.calls)
    def test_rf_disabled_still_allows_passive_admin_reads(self):
        self.security.allowed=True;self.app.config['RADIO_CONTROLS_ENABLED']=False
        self.assertEqual(self.post({'action':'solar_state'}).status_code,200)
        self.assertEqual(self.client.get('/api/solar-control/report?target_id='+TARGET).status_code,200)
        for body in ({'action':'solar_read','section':'metadata','request_id':'a'*32},{'action':'solar_apply','preview_id':'b'*32,'request_id':'a'*32},{'action':'solar_operation','operation':'reboot','request_id':'a'*32}):
            self.assertEqual(self.post(body).status_code,403)
        self.assertEqual(len(self.calls),2)
    def test_explicit_actions_forward_once_with_bound_target(self):
        self.security.allowed=True
        bodies=[{'action':'solar_read','section':'metadata','request_id':'a'*32},{'action':'solar_preview','section':'config.lora','revision':'a'*64,'changes':{'ignore_incoming':[0x1234567]}},{'action':'solar_apply','preview_id':'b'*32,'request_id':'c'*32}]
        bodies += [{'action':'solar_operation','operation':op,'node_id':'!01234567','request_id':'d'*32} for op in web.OPERATIONS]
        bodies += [{'action':'solar_operation','operation':op,'request_id':'e'*32} for op in web.TARGET_OPERATIONS]
        bodies = [dict(body, target_id=TARGET) for body in bodies]
        for body in bodies: self.assertEqual(self.post(body).status_code,200,body)
        self.assertEqual(self.calls,bodies)
    def test_report_defense_redacts_secrets_and_nested_descriptors(self):
        self.security.allowed=True
        self.result={'ok':True,'data':{'reports':{'config':{'private_key':'SECRET','fixed_pin':246810,'wifi':{'password':'SECRET'},'fields':[{'name':'admin_keys','value':['SECRET']},{'name':'opaque','secret':True,'fields':[{'name':'text','value':'SECRET'}]}]}}}}
        response=self.client.get('/api/solar-control/report?target_id='+TARGET)
        self.assertEqual(response.status_code,200)
        self.assertNotIn(b'SECRET',response.data);self.assertNotIn(b'246810',response.data)
        self.assertIn('attachment;',response.headers['Content-Disposition'])
        self.assertEqual(response.headers['Cache-Control'],'no-store')
        self.assertEqual(self.calls,[{'action':'solar_report','target_id':TARGET}])
    def test_safe_guidance_allowed_unknown_errors_hidden(self):
        self.security.allowed=True
        for error in ('Read device metadata first on this connection','Wait 60 seconds before another remote request','Preview expired or was used; read and preview again'):
            self.result={'ok':False,'error':error};response=self.post({'action':'solar_state'})
            self.assertEqual(response.status_code,400);self.assertEqual(response.get_json()['error'],error)
        self.result={'ok':False,'error':'SECRET /private/files/token'}
        self.assertNotIn(b'SECRET',self.post({'action':'solar_state'}).data)
    def test_transport_failures_do_not_retry_or_expose_details(self):
        self.security.allowed=True;self.error=OSError('SECRET')
        response=self.post({'action':'solar_read','section':'metadata','request_id':'a'*32})
        self.assertEqual(response.status_code,503);self.assertEqual(len(self.calls),1);self.assertNotIn(b'SECRET',response.data)
    def test_invalid_envelopes_fail_closed(self):
        self.security.allowed=True
        for result in ([],None,{'ok':True,'data':[]},{'ok':False},{'data':{}}):
            self.result=result;self.assertEqual(self.post({'action':'solar_state'}).status_code,400)
    def test_neutral_alias_is_inert(self):
        self.assertEqual(self.client.get('/remote-admin').status_code,200)
        self.assertFalse(self.calls)
    def test_targets_are_passive_and_selection_is_explicit(self):
        self.security.allowed=True
        self.assertEqual(self.post({'action':'solar_targets'}).status_code,200)
        self.assertEqual(self.calls,[{'action':'solar_targets'}])
        selected={'action':'solar_select','target_id':TARGET,'key_fingerprint':'b'*64}
        self.assertEqual(self.post(selected).status_code,200)
        self.assertEqual(self.calls[-1],selected)
        for fingerprint in ('b'*63,'B'*64,'wrong'):
            self.assertEqual(self.post(dict(selected,key_fingerprint=fingerprint)).status_code,400)
    def test_target_required_and_canonical_for_all_targeted_actions(self):
        self.security.allowed=True
        bodies=[{'action':'solar_state'},{'action':'solar_report'},{'action':'solar_select','key_fingerprint':'a'*64},{'action':'solar_read','section':'metadata','request_id':'a'*32},{'action':'solar_preview','section':'owner','revision':'a'*64,'changes':{'long_name':'Example'}},{'action':'solar_apply','preview_id':'b'*32,'request_id':'a'*32},{'action':'solar_operation','operation':'reboot','request_id':'a'*32}]
        for body in bodies:
            self.assertEqual(self.post(body,target=False).status_code,400,body)
            for target in ('!00000000','!ffffffff','!ABCDEF01','../file',None):
                self.assertEqual(self.post(dict(body,target_id=target)).status_code,400)
        self.assertFalse(self.calls)
    def test_report_query_and_filename_bind_target(self):
        self.security.allowed=True
        for query in ('','?target_id=!00000000','?target_id='+TARGET+'&target_id=!89abcdef','?target_id='+TARGET+'&other=1'):
            self.assertEqual(self.client.get('/api/solar-control/report'+query).status_code,400)
        self.assertFalse(self.calls)
        response=self.client.get('/api/solar-control/report?target_id='+TARGET)
        self.assertIn(TARGET[1:],response.headers['Content-Disposition'])
        self.assertEqual(self.calls[-1],{'action':'solar_report','target_id':TARGET})
    def test_wrong_target_response_is_rejected(self):
        self.security.allowed=True
        self.result={'ok':True,'data':{'target_id':'!89abcdef','reports':{'other':'not for this target'}}}
        response=self.post({'action':'solar_state'})
        self.assertEqual(response.status_code,400)
        self.assertNotIn(b'not for this target',response.data)
        self.assertEqual(self.client.get('/api/solar-control/report?target_id='+TARGET).status_code,400)
    def test_fixed_owner_socket_and_response_limit(self):
        calls=[]
        class FakeSocket:
            reply=b'{"ok":true,"data":{"target_id":"!01234567"}}\n'
            def __init__(self,*args): pass
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def settimeout(self,seconds): calls.append(('timeout',seconds))
            def connect(self,path): calls.append(('connect',path))
            def sendall(self,payload): calls.append(('send',json.loads(payload)))
            def makefile(self,*args): return io.BytesIO(self.reply)
        with tempfile.TemporaryDirectory() as folder:
            app=Flask('socket_test');app.extensions['dashboard_security']=self.security;self.security.allowed=True
            web.register_solar_control(app,root=folder)
            with patch.object(web.socket,'AF_UNIX',1,create=True),patch.object(web.socket,'socket',FakeSocket):
                response=app.test_client().post('/api/solar-control/action',json={'action':'solar_state','target_id':TARGET},headers={'Origin':'http://localhost'})
                self.assertEqual(response.status_code,200)
                self.assertIn(('connect',str(Path(folder)/'.node-control.sock')),calls)
                self.assertEqual(sum(item[0]=='send' for item in calls),1)
                FakeSocket.reply=b'x'*2_000_001
                self.assertEqual(app.test_client().post('/api/solar-control/action',json={'action':'solar_state','target_id':TARGET},headers={'Origin':'http://localhost'}).status_code,400)

if __name__=='__main__':unittest.main()
