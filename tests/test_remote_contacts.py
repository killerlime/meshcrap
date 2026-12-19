"""Synthetic remote admin interface only; no radio connections."""
import base64
import json
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).parent))
from test_solar_remote_admin import SolarTests, TARGET, GATEWAY, OTHER, SESSION
from meshtastic.protobuf import admin_pb2


class Contacts(SolarTests):
    def contact(self):
        self.iface.nodesByNum[OTHER]={'user':dict(id=f'!{OTHER:08x}',longName='Field radio',shortName='FLD',publicKey=base64.b64encode(b'C'*32).decode())}

    def preview(self):
        self.metadata();self.contact()
        return self.manager.dispatch(dict(action='solar_contact_preview',node_id=f'!{OTHER:08x}'))

    def test_contact_is_previewed_without_transmission_then_sent_once(self):
        p=self.preview();self.assertEqual(len(self.iface.sent),1)
        request=self.request('solar_apply',preview_id=p['preview_id'])
        job=self.manager.dispatch(request);self.assertEqual(job['status'],'submitted')
        msg,args=self.iface.sent[-1]
        self.assertEqual(msg.add_contact.node_num,OTHER);self.assertEqual(msg.add_contact.user.public_key,b'C'*32)
        self.assertEqual(args['destinationId'],f'!{TARGET:08x}');self.assertTrue(args['pkiEncrypted'])
        self.assertEqual(msg.session_passkey,SESSION);self.assertFalse(msg.add_contact.manually_verified)
        self.manager.dispatch(request);self.assertEqual(len(self.iface.sent),2)

    def test_contact_key_change_invalidates_review(self):
        p=self.preview();self.iface.nodesByNum[OTHER]['user']['publicKey']=base64.b64encode(b'X'*32).decode()
        with self.assertRaisesRegex(ValueError,'changed since review'):self.manager.dispatch(self.request('solar_apply',preview_id=p['preview_id']))
        self.assertEqual(len(self.iface.sent),1)

    def test_expired_contact_review_never_sends(self):
        p=self.preview();self.now=p['expires_at']+1
        with self.assertRaisesRegex(ValueError,'expired'):self.manager.dispatch(self.request('solar_apply',preview_id=p['preview_id']))
        self.assertEqual(len(self.iface.sent),1)

    def test_target_cannot_be_sent_as_its_own_contact(self):
        self.metadata();self.contact()
        self.iface.nodesByNum[TARGET]['user'].update(id=f'!{TARGET:08x}',longName='Remote',shortName='REM')
        with self.assertRaisesRegex(ValueError,'differ'):self.manager.dispatch(dict(action='solar_contact_preview',node_id=f'!{TARGET:08x}'))

    def test_missing_and_zero_keys_are_not_sendable(self):
        self.metadata();self.contact()
        for value in ['',base64.b64encode(bytes(32)).decode()]:
            self.iface.nodesByNum[OTHER]['user']['publicKey']=value
            with self.assertRaises(ValueError):self.manager.dispatch(dict(action='solar_contact_preview',node_id=f'!{OTHER:08x}'))
        self.assertEqual(len(self.iface.sent),1)

    def test_excluded_contact_is_rejected(self):
        self.metadata();self.contact();Path(self.tmp.name,'node-exclusions.json').write_text(json.dumps({'version':1,'excluded_nodes':[{'node_id':f'!{OTHER:08x}'}]}))
        with self.assertRaisesRegex(ValueError,'excluded'):self.manager.dispatch(dict(action='solar_contact_preview',node_id=f'!{OTHER:08x}'))
        self.assertFalse(next(x for x in self.manager.state()['contacts'] if x['node_id']==f'!{OTHER:08x}')['eligible'])

    def test_audit_has_no_contact_url_or_key_bytes(self):
        p=self.preview();self.manager.dispatch(self.request('solar_apply',preview_id=p['preview_id']))
        with self.manager.db() as db:
            data=str(db.execute('SELECT data FROM jobs').fetchall())
        self.assertNotIn(base64.b64encode(b'C'*32).decode(),data)

if __name__=='__main__':unittest.main()
