"""Offline fleet safety tests. Fake interfaces only; never connects to a radio."""
import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from test_solar_remote_admin import FakeInterface, TARGET, GATEWAY, KEY, SESSION
from remote_admin_fleet import RemoteAdminFleet
from solar_remote_admin import SolarRemoteAdmin, SPACING, WAIT
from meshtastic.protobuf import admin_pb2

B = 0x456789ab
B_KEY = b'B' * 32
A_ID = f'!{TARGET:08x}'
B_ID = f'!{B:08x}'


class FleetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = 10000.
        self.iface = FakeInterface()
        self.iface.nodesByNum[TARGET]['user'].update(id=A_ID, longName='UNIT Alpha', shortName='ua')
        self.iface.nodesByNum[B] = dict(user=dict(id=B_ID, longName='UNIT Beta', shortName='ub', publicKey=base64.b64encode(B_KEY).decode()), lastHeard=9999)
        self.config = dict(target_id=A_ID, gateway_id=f'!{GATEWAY:08x}', label='UNIT Alpha',
                           target_public_key_sha256=hashlib.sha256(KEY).hexdigest(), candidate_name_prefix='UNIT')
        self.counter = 0
        self.make_fleet()

    def make_fleet(self):
        self.fleet = RemoteAdminFleet(lambda:self.iface,self.tmp.name,self.config,clock=lambda:self.now)

    def tearDown(self):
        self.fleet.close(); self.tmp.cleanup()

    def request(self, target=A_ID, action='solar_read', **values):
        self.counter += 1
        result=dict(action=action,target_id=target,request_id=f'fleet_request_{self.counter:016}',**values)
        if action=='solar_read':result.setdefault('section','metadata')
        return result

    def select(self, target):
        row=next(row for row in self.fleet.targets()['targets'] if row['target_id']==target)
        return self.fleet.dispatch(dict(action='solar_select',target_id=target,key_fingerprint=row['key_fingerprint']))

    def respond(self, job, section='metadata', ack=False, **updates):
        target_id=job['target_id'];target=int(target_id[1:],16)
        key=KEY if target==TARGET else B_KEY
        response=admin_pb2.AdminMessage(session_passkey=SESSION)
        if section=='metadata':response.get_device_metadata_response.firmware_version='test'
        elif section=='config.lora':response.get_config_response.lora.hop_limit=updates.get('hop_limit',3)
        decoded=dict(portnum='ADMIN_APP',requestId=job['packet_id'],payload=response.SerializeToString())
        if ack:decoded=dict(portnum='ROUTING_APP',requestId=job['packet_id'],routing={'errorReason':'NONE'})
        packet=dict(decoded=decoded, to=GATEWAY, **{'from':target},pkiEncrypted=True,
                    publicKey=base64.b64encode(key).decode(),transportMechanism='TRANSPORT_LORA',rxTime=self.now)
        for instance in self.fleet.instances.values():instance.receive(packet,self.iface)

    def metadata(self, target=A_ID):
        job=self.fleet.dispatch(self.request(target))
        self.respond(job);self.now+=SPACING
        return job

    def test_list_and_passive_state_never_pin_or_create_engines(self):
        targets=self.fleet.dispatch(dict(action='solar_targets'))
        self.assertEqual(len(targets['targets']),2)
        state=self.fleet.dispatch(dict(action='solar_state',target_id=B_ID))
        self.assertFalse(state['selected'])
        self.assertEqual(self.fleet.instances,{})
        with self.fleet.db() as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM targets').fetchone()[0],1)
        self.assertFalse(Path(self.tmp.name,'solar-control.sqlite3').exists())
        self.assertEqual(self.iface.sent,[])

    def test_generic_config_has_no_preferred_or_implicit_target(self):
        self.fleet.close()
        self.config = {key: value for key, value in self.config.items()
                       if key not in ('target_id', 'target_public_key_sha256', 'label')}
        self.make_fleet()
        targets = self.fleet.targets()
        self.assertIsNone(targets['default_target_id'])
        self.assertTrue(all(not item['default'] for item in targets['targets']))
        # Existing pins and original report locations survive the config change.
        self.assertTrue(self.fleet._registrations()[A_ID]['legacy'])
        for action in ('solar_state', 'solar_report', 'solar_read'):
            with self.assertRaisesRegex(ValueError, 'target ID is required'):
                self.fleet.dispatch(dict(action=action))
        self.select(B_ID)
        self.assertTrue(self.fleet.state(B_ID)['selected'])
        self.assertEqual(self.iface.sent, [])

    def test_new_generic_fleet_does_not_register_any_radio_automatically(self):
        with tempfile.TemporaryDirectory() as base:
            config = dict(gateway_id=self.config['gateway_id'], candidate_name_prefix='UNIT')
            fleet = RemoteAdminFleet(lambda:self.iface, base, config, clock=lambda:self.now)
            try:
                self.assertEqual(len(fleet.targets()['targets']), 2)
                self.assertEqual(fleet._registrations(), {})
                self.assertEqual(fleet.instances, {})
                self.assertEqual(self.iface.sent, [])
            finally:
                fleet.close()

    def test_prefix_boundary_canonical_id_and_key_filters(self):
        samples=[('UNITED person',True,False),('unit-name',True,True),('UNIT_name',True,True),
                 (' UNIT name ',True,True),('OTHER UNIT',True,False),('UNIT',False,False)]
        for index,(name,validkey,expected) in enumerate(samples):
            number=0x50000000+index
            self.iface.nodesByNum[number]=dict(user=dict(id=f'!{number:08x}',longName=name,publicKey=base64.b64encode(KEY).decode() if validkey else 'bad'))
        mismatch=0x60000000
        self.iface.nodesByNum[mismatch]=dict(user=dict(id='!60000001',longName='UNIT mismatch',publicKey=base64.b64encode(KEY).decode()))
        ids={row['target_id'] for row in self.fleet.targets()['targets']}
        for index,(_,_,expected) in enumerate(samples):self.assertEqual(f'!{0x50000000+index:08x}' in ids,expected)
        self.assertNotIn('!60000000',ids)
        self.assertNotIn(f'!{GATEWAY:08x}',ids)

    def test_explicit_selection_freezes_cached_pin_without_rf(self):
        state=self.select(B_ID)
        self.assertTrue(state['selected']);self.assertEqual(state['admin_access'],'undetermined')
        self.assertEqual(self.iface.sent,[])
        self.assertTrue(Path(self.tmp.name,'remote-admin',B_ID[1:],'solar-control.sqlite3').exists())
        with self.fleet.db() as db:
            row=db.execute('SELECT * FROM targets WHERE target_id=?',(B_ID,)).fetchone()
            self.assertEqual(row['fingerprint'],hashlib.sha256(B_KEY).hexdigest())
            self.assertEqual(json.loads(row['provenance'])['source'],'COLLECTOR_NODE_CACHE')

    def test_select_rejects_stale_hash_and_missing_target_on_send(self):
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(action='solar_select',target_id=B_ID,key_fingerprint='a'*64))
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(action='solar_read',section='metadata',request_id='request_id_123456789'))
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID))
        self.assertEqual(self.iface.sent,[])

    def test_global_pending_ack_and_cooldown_block_other_target(self):
        self.select(A_ID);self.select(B_ID)
        job=self.fleet.dispatch(self.request(A_ID))
        self.respond(job,ack=True)
        self.now+=SPACING
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID))
        self.respond(job)
        state=self.fleet.state(B_ID);self.assertFalse(state['global_pending'])
        job2=self.fleet.dispatch(self.request(B_ID));self.respond(job2)
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(A_ID))
        self.assertEqual(len(self.iface.sent),2)
        self.assertGreater(self.fleet.state(A_ID)['retry_after'],0)

    def test_cross_target_idempotency_and_same_target_replay(self):
        self.select(A_ID);self.select(B_ID)
        request=self.request(A_ID);job=self.fleet.dispatch(request);self.respond(job)
        self.assertEqual(self.fleet.dispatch(request)['status'],'response')
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(request,target_id=B_ID))
        self.assertEqual(len(self.iface.sent),1)

    def test_restart_migrates_legacy_history_and_cooldown_without_touching_it(self):
        self.fleet.close()
        legacy=SolarRemoteAdmin(lambda:self.iface,self.tmp.name,self.config,clock=lambda:self.now)
        body=dict(action='solar_read',section='metadata',request_id='legacy_request_123456789')
        job=legacy.dispatch(body)
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_device_metadata_response.firmware_version='test'
        packet=dict(decoded=dict(portnum='ADMIN_APP',requestId=job['packet_id'],payload=response.SerializeToString()),to=GATEWAY,
                    **{'from':TARGET},pkiEncrypted=True,publicKey=base64.b64encode(KEY).decode(),transportMechanism='TRANSPORT_LORA',rxTime=self.now)
        legacy.receive(packet,self.iface);legacy.close()
        original=Path(self.tmp.name,'solar-control.sqlite3').read_bytes()
        self.make_fleet()
        self.fleet.targets();self.select(B_ID);self.fleet.state(B_ID)
        self.assertEqual(original,Path(self.tmp.name,'solar-control.sqlite3').read_bytes())
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID))
        self.assertEqual(self.fleet.dispatch(dict(body,target_id=A_ID))['status'],'response')
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(body,target_id=B_ID))
        self.assertEqual(len(self.iface.sent),1)
        self.assertEqual(original,Path(self.tmp.name,'solar-control.sqlite3').read_bytes())

    def test_active_legacy_request_survives_restart_as_global_hold(self):
        self.select(A_ID);request=self.request();self.fleet.dispatch(request)
        self.fleet.close();self.make_fleet();self.select(B_ID)
        self.now+=SPACING
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID))
        self.now+=WAIT
        self.assertFalse(self.fleet.busy())
        self.fleet.dispatch(self.request(B_ID))
        self.assertEqual(len(self.iface.sent),2)

    def test_changed_key_blocks_without_repin_and_retains_report(self):
        self.select(B_ID);self.metadata(B_ID)
        self.iface.nodesByNum[B]['user']['publicKey']=base64.b64encode(b'X'*32).decode()
        entry=next(row for row in self.fleet.targets()['targets'] if row['target_id']==B_ID)
        self.assertEqual(entry['key_status'],'changed');self.assertEqual(entry['key_fingerprint'],hashlib.sha256(B_KEY).hexdigest())
        state=self.fleet.state(B_ID)
        self.assertIn('metadata',state['reports']);self.assertFalse(state['eligible'])
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID))
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(action='solar_select',target_id=B_ID,key_fingerprint=entry['cached_key_fingerprint']))
        self.assertEqual(len(self.iface.sent),1)

    def test_registered_rename_preserves_identity_and_control(self):
        self.select(B_ID)
        self.iface.nodesByNum[B]['user']['longName']='Renamed owned radio'
        entry=next(row for row in self.fleet.targets()['targets'] if row['target_id']==B_ID)
        self.assertFalse(entry['name_matches_prefix']);self.assertTrue(entry['eligible'])
        self.metadata(B_ID)
        self.assertEqual(len(self.iface.sent),1)
        del self.iface.nodesByNum[B]
        state=self.fleet.state(B_ID);self.assertFalse(state['eligible']);self.assertIn('metadata',state['reports'])

    def test_cross_target_preview_and_session_are_isolated(self):
        self.select(A_ID);self.select(B_ID);self.metadata(A_ID)
        job=self.fleet.dispatch(self.request(A_ID,section='config.lora'));self.respond(job,'config.lora');self.now+=SPACING
        report=self.fleet.state(A_ID)['reports']['config.lora']
        preview=self.fleet.dispatch(dict(action='solar_preview',target_id=A_ID,section='config.lora',revision=report['revision'],changes={'hop_limit':4}))
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request(B_ID,action='solar_apply',preview_id=preview['preview_id']))
        self.assertFalse(self.fleet.state(B_ID)['session_ready'])
        self.assertEqual(len(self.iface.sent),2)
        self.assertFalse(self.fleet.busy())  # A validation failure did not pretend a radio send occurred.

    def test_timeout_replay_is_current_not_permanently_waiting(self):
        request=self.request();self.fleet.dispatch(request);self.now+=WAIT+1
        replay=self.fleet.dispatch(request)
        self.assertEqual(replay['status'],'timeout');self.assertFalse(replay['pending'])
        self.assertEqual(len(self.iface.sent),1)

    def test_global_gate_is_rechecked_before_engine_send(self):
        calls=[]
        def guard():
            calls.append(1)
            if len(calls)>=3:raise ValueError('Manual action became active')
        self.fleet.admission=guard
        job=self.fleet.dispatch(self.request())
        self.assertEqual(job['status'],'uncertain');self.assertEqual(self.iface.sent,[])
        self.assertTrue(self.fleet.busy())

    def test_gateway_registry_and_cache_mismatch_fail_closed(self):
        self.fleet.close()
        with self.assertRaises(ValueError):RemoteAdminFleet(lambda:self.iface,self.tmp.name,dict(self.config,gateway_id='!77777777'),clock=lambda:self.now)
        self.make_fleet()
        self.iface.localNode.nodeNum=0x77777777
        self.assertFalse(self.fleet.state(A_ID)['connected'])
        with self.assertRaises(ValueError):self.fleet.dispatch(self.request())
        self.assertEqual(self.iface.sent,[])

    def test_instance_limit_does_not_evict_sessions_or_send(self):
        self.fleet.close();self.config['max_selected_instances']=1;self.make_fleet()
        self.select(A_ID)
        with self.assertRaises(ValueError):self.select(B_ID)
        self.assertEqual(list(self.fleet.instances),[A_ID]);self.assertEqual(self.iface.sent,[])

    def test_admin_status_requires_correlated_response_not_name_or_selection(self):
        self.select(B_ID)
        self.assertEqual(self.fleet.state(B_ID)['admin_access'],'undetermined')
        self.metadata(B_ID)
        self.assertEqual(self.fleet.state(B_ID)['admin_access'],'previously_confirmed')
        self.fleet.close();self.make_fleet()
        self.assertEqual(self.fleet.state(B_ID)['admin_access'],'previously_confirmed')
        self.assertFalse(self.fleet.state(B_ID)['session_ready'])

    def test_acknowledged_write_is_not_relabelled_timeout_after_restart(self):
        self.select(A_ID);self.metadata(A_ID)
        job=self.fleet.dispatch(self.request(A_ID,action='solar_operation',operation='favorite',node_id='!789abcde'))
        self.respond(job,ack=True)
        self.fleet.state(A_ID)
        self.fleet.close();self.now+=WAIT+1;self.make_fleet()
        saved=next(row for row in self.fleet.state(A_ID)['jobs'] if row['request_id']==job['request_id'])
        self.assertEqual(saved['status'],'acknowledged');self.assertFalse(saved['pending'])

    def test_all_legacy_request_ids_imported_beyond_visible_sixty(self):
        self.fleet.close()
        legacy=SolarRemoteAdmin(lambda:self.iface,self.tmp.name,self.config,clock=lambda:self.now)
        bodies=[]
        with legacy.db() as db:
            for index in range(65):
                body=dict(action='solar_read',section='metadata',request_id=f'older_request_{index:016}')
                bodies.append(body)
                digest=hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
                db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                           (body['request_id'],digest,self.now-1000+index,'solar_read','metadata','response',100+index,'{}'))
        legacy.close();original=Path(self.tmp.name,'solar-control.sqlite3').read_bytes()
        self.make_fleet();self.select(B_ID)
        with self.assertRaises(ValueError):self.fleet.dispatch(dict(bodies[0],target_id=B_ID))
        self.assertEqual(self.fleet.dispatch(dict(bodies[0],target_id=A_ID))['status'],'response')
        self.assertEqual(original,Path(self.tmp.name,'solar-control.sqlite3').read_bytes())
        self.assertEqual(self.iface.sent,[])


if __name__=='__main__':unittest.main()
