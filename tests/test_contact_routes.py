"""Contact actions use settings authorization and the selected receiver owner."""
import importlib.util,io,json,os,sys,tempfile,types,unittest
from pathlib import Path
from unittest.mock import patch
from flask import Flask
SOURCE=Path(os.environ.get('CONTACT_WEB_SOURCE',Path(__file__).resolve().parents[1]/'source/dashboard/node_control_web.py'))
SECONDARY=os.environ.get('CONTACT_SECONDARY_ROUTE','secondary')
SECURITY_SOURCE=Path(os.environ.get('CONTACT_SECURITY_SOURCE',SOURCE.parent/'dashboard_security.py'))
def load(name,path):
 spec=importlib.util.spec_from_file_location(name,path);m=importlib.util.module_from_spec(spec)
 source=Path(path).read_text(encoding='utf-8-sig').replace('@@TRUSTED_HOSTS@@','[]').replace('@@ALLOWED_NETWORKS@@','[]')
 exec(compile(source,str(path),'exec'),m.__dict__);return m
class Security:
 allowed=False
 def __init__(self,*args):pass
 def may_act(self,body):return self.allowed
 def routine(self):return True
 def admin(self):return self.allowed
class FakeSocket:
 sent=[]
 def __init__(self,*a):pass
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def settimeout(self,*a):pass
 def connect(self,*a):pass
 def sendall(self,b):self.sent.append(json.loads(b))
 def makefile(self,*a):return io.BytesIO(b'{"ok":true,"data":{"message":"hq"}}\n')
class Routes(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.module=load('contact_routes',SOURCE);self.app=Flask('contact_routes');self.app.config['TESTING']=True
  with patch.dict(sys.modules,{'dashboard_security':types.SimpleNamespace(Security=Security,COOKIE='test')}):self.module.register_node_control(self.app,self.tmp.name)
  self.client=self.app.test_client();self.secondary=[];self.failure=None;Security.allowed=False;FakeSocket.sent=[]
 def dispatch(self,body):
  self.secondary.append(body)
  if self.failure:raise self.failure
  return {'message':'secondary'}
 def post(self,action,path=None,origin='http://localhost',body=None):
  mods={SECONDARY+'_control_connection':types.SimpleNamespace(dispatch=self.dispatch)}
  with patch.dict(sys.modules,mods),patch.object(self.module.socket,'AF_UNIX',1,create=True),patch.object(self.module.socket,'socket',FakeSocket):
   return self.client.post(path or '/api/'+SECONDARY+'-control/action',json=body or {'action':action,'url':'private-contact'},headers={'Origin':origin})
 def test_settings_unlock_required_for_both_receivers(self):
  for path in ('/api/node-control/action','/api/'+SECONDARY+'-control/action'):
   for action in ('contact_preview','contact_import','contact_status'):self.assertEqual(self.post(action,path).status_code,401)
  self.assertFalse(FakeSocket.sent);self.assertFalse(self.secondary)
 def test_secondary_actions_reach_only_secondary_owner(self):
  Security.allowed=True
  for action in ('contact_preview','contact_import','contact_status'):
   r=self.post(action);self.assertEqual(r.status_code,200);self.assertEqual(self.secondary[-1]['action'],action);self.assertEqual(r.get_json()['data']['message'],'secondary')
  self.assertFalse(FakeSocket.sent)
 def test_hq_actions_still_reach_only_hq_owner(self):
  Security.allowed=True
  for action in ('contact_preview','contact_import','contact_status'):
   self.assertEqual(self.post(action,'/api/node-control/action').status_code,200);self.assertEqual(FakeSocket.sent[-1]['action'],action)
  self.assertFalse(self.secondary)
 def test_same_origin_required(self):
  Security.allowed=True;self.assertEqual(self.post('contact_import',origin='https://bad.example').status_code,403);self.assertFalse(self.secondary)
 def test_secondary_failure_never_falls_back_to_hq(self):
  Security.allowed=True;self.failure=ValueError('Unavailable')
  self.assertEqual(self.post('contact_import').status_code,400);self.assertEqual(len(self.secondary),1);self.assertFalse(FakeSocket.sent)
 def test_unknown_action_rejected(self):
  Security.allowed=True;self.assertEqual(self.post('arbitrary').status_code,400);self.assertFalse(self.secondary)
 def test_oversize_rejected(self):
  Security.allowed=True;self.assertEqual(self.post('contact_import',body={'action':'contact_import','url':'x'*70000}).status_code,413);self.assertFalse(self.secondary)
 def test_remembered_routine_session_is_not_settings_authorization(self):
  security=load('real_contact_security',SECURITY_SOURCE);obj=object.__new__(security.Security);obj.routine=lambda:True;obj.admin=lambda:False
  for action in ('contact_preview','contact_import','contact_status'):self.assertFalse(obj.may_act({'action':action}))
  obj.admin=lambda:True
  for action in ('contact_preview','contact_import','contact_status'):self.assertTrue(obj.may_act({'action':action}))
if __name__=='__main__':unittest.main()
