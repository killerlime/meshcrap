"""Offline synthetic Solar controls tests: never opens a radio connection."""
import base64
from pathlib import Path
import hashlib
import json
import logging
import sqlite3
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'source'))
try:
    import meshtastic
except ImportError:
    sys.path.insert(0, str(ROOT.parent / 'work/review-extra-deps'))
from meshtastic.protobuf import admin_pb2
from solar_remote_admin import SolarRemoteAdmin, SPACING, EXPIRY, revision

TARGET = 0x12345678
GATEWAY = 0x23456789
OTHER = 0x34567890
KEY = b'K' * 32
SESSION = b'sess-key'


class FakeInterface:
    def __init__(self):
        self.localNode = SimpleNamespace(nodeNum=GATEWAY)
        self.isConnected = threading.Event(); self.isConnected.set()
        self.nodesByNum = {TARGET: {'user': {'publicKey': base64.b64encode(KEY).decode()}}}
        self.sent = []
        self.inline = None
        self.fail = False

    def sendData(self, payload, **kwargs):
        message = admin_pb2.AdminMessage(); message.ParseFromString(payload)
        self.sent.append((message, kwargs))
        if self.fail:
            raise RuntimeError('send outcome unknown')
        packet_id = 100 + len(self.sent)
        if self.inline:
            self.inline(packet_id)
        return SimpleNamespace(id=packet_id)


class SolarTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.now = 10000.
        self.iface = FakeInterface()
        self.config = dict(target_id=f'!{TARGET:08x}', gateway_id=f'!{GATEWAY:08x}',
                           protected_ids=[f'!{OTHER:08x}'],
                           target_public_key_sha256=hashlib.sha256(KEY).hexdigest())
        self.manager = SolarRemoteAdmin(lambda: self.iface, self.tmp.name, self.config, clock=lambda:self.now)
        self.counter = 0

    def tearDown(self):
        self.manager.close(); self.tmp.cleanup()

    def request(self, action, **values):
        self.counter += 1
        return dict(action=action, request_id=f'request_{self.counter:016}', **values)

    def packet(self, job, response=None, **changes):
        data = dict(portnum='ADMIN_APP', requestId=job['packet_id'], payload=response.SerializeToString()) if response is not None else dict(portnum='ROUTING_APP', requestId=job['packet_id'], routing={'errorReason':'NONE'})
        packet = dict(decoded=data, to=GATEWAY, **{'from':TARGET}, pkiEncrypted=True,
                      publicKey=base64.b64encode(KEY).decode(), transportMechanism='TRANSPORT_LORA', rxTime=self.now)
        packet.update(changes)
        return packet

    def respond(self, job, response):
        self.manager.receive(self.packet(job,response), self.iface)

    def read(self, section, response):
        job = self.manager.dispatch(self.request('solar_read',section=section))
        self.respond(job,response)
        self.now += SPACING
        return self.manager.state()['reports'].get(section)

    def metadata(self):
        response = admin_pb2.AdminMessage(session_passkey=SESSION)
        response.get_device_metadata_response.firmware_version = '2.7.11-test'
        self.read('metadata',response)

    def lora(self):
        response=admin_pb2.AdminMessage(session_passkey=SESSION)
        response.get_config_response.lora.hop_limit=3
        response.get_config_response.lora.tx_power=22
        response.get_config_response.lora.modem_preset=1
        return self.read('config.lora', response)

    def test_state_and_report_never_send(self):
        for action in ('solar_state','solar_report'):
            state=self.manager.dispatch(dict(action=action))
            self.assertTrue(state['configured']);self.assertTrue(state['connected'])
        self.assertEqual(self.iface.sent,[])
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='config.device'))
        self.assertEqual(self.iface.sent,[])

    def test_metadata_then_explicit_channel_exact_one_request(self):
        self.metadata()
        job=self.manager.dispatch(self.request('solar_read',section='channel.7'))
        self.assertEqual(self.iface.sent[-1][0].get_channel_request,8)
        self.assertEqual(len(self.iface.sent),2)
        self.assertTrue(self.iface.sent[-1][1]['pkiEncrypted'])
        self.assertEqual(self.iface.sent[-1][1]['destinationId'],f'!{TARGET:08x}')
        wrong=admin_pb2.AdminMessage();wrong.get_channel_response.index=6
        self.respond(job,wrong)
        self.assertNotIn('channel.7',self.manager.state()['reports'])

    def test_correlated_pki_lora_only(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_device_metadata_response.firmware_version='test'
        bad=[{'from':OTHER},{'to':OTHER},{'pkiEncrypted':False},{'viaMqtt':True},
             {'transportMechanism':'TRANSPORT_MQTT'},{'rxTime':self.now-100},
             {'publicKey':base64.b64encode(b'X'*32).decode()}, {'publicKey':None}, {'publicKey':'bad'}]
        for changes in bad:
            self.manager.receive(self.packet(job,response,**changes),self.iface)
            self.assertFalse(self.manager.state()['metadata_ready'])
        self.manager.receive(self.packet(job,response),FakeInterface())
        self.assertFalse(self.manager.state()['metadata_ready'])
        wrong=self.packet(job,response);wrong['decoded']['requestId']+=1
        self.manager.receive(wrong,self.iface);self.assertFalse(self.manager.state()['metadata_ready'])
        self.respond(job,response);self.assertTrue(self.manager.state()['metadata_ready'])

    def test_read_ack_is_not_read_success(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        self.manager.receive(self.packet(job),self.iface)
        state=self.manager.state();self.assertTrue(state['pending']);self.assertFalse(state['metadata_ready'])
        self.assertEqual(state['jobs'][0]['status'],'acknowledged')

    def test_empty_metadata_does_not_unlock(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        response=admin_pb2.AdminMessage();response.get_device_metadata_response.SetInParent()
        self.respond(job,response);self.assertFalse(self.manager.state()['metadata_ready'])

    def test_idempotency_and_reused_id_rejected(self):
        request=self.request('solar_read',section='metadata')
        first=self.manager.dispatch(request);second=self.manager.dispatch(request)
        self.assertEqual(first,second);self.assertEqual(len(self.iface.sent),1)
        with self.assertRaises(ValueError):self.manager.dispatch(dict(request,section='owner'))
        self.assertEqual(len(self.iface.sent),1)

    def test_send_failure_reserved_and_never_retried_even_restart(self):
        self.iface.fail=True;request=self.request('solar_read',section='metadata')
        self.assertEqual(self.manager.dispatch(request)['status'],'uncertain')
        self.manager.close()
        self.manager=SolarRemoteAdmin(lambda:self.iface,self.tmp.name,self.config,clock=lambda:self.now)
        self.manager.dispatch(request);self.assertEqual(len(self.iface.sent),1)

    def test_rate_pending_timeout_and_durable_restart(self):
        self.metadata()
        self.now-=SPACING
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='owner'))
        self.now+=SPACING
        self.manager.dispatch(self.request('solar_read',section='owner'))
        self.now+=SPACING
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='owner'))
        self.now+=180
        self.assertEqual(self.manager.state()['jobs'][0]['status'],'timeout')

    def test_preview_apply_and_explicit_readback_preserves_other_fields(self):
        self.metadata(); report=self.lora()
        preview=self.manager.dispatch(dict(action='solar_preview',section='config.lora',revision=report['revision'],changes={'hop_limit':5}))
        self.assertEqual(len(self.iface.sent),2)
        request=self.request('solar_apply',preview_id=preview['preview_id'])
        job=self.manager.dispatch(request)
        message=self.iface.sent[-1][0]
        self.assertEqual(message.set_config.lora.hop_limit,5)
        self.assertEqual(message.set_config.lora.tx_power,22)
        self.assertEqual(message.set_config.lora.modem_preset,1)
        self.assertEqual(message.session_passkey,SESSION)
        self.manager.receive(self.packet(job),self.iface)
        self.assertEqual(self.manager.state()['jobs'][0]['status'],'acknowledged')
        self.assertFalse(self.manager.state()['pending'])
        self.now+=SPACING
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_config_response.lora.CopyFrom(message.set_config.lora)
        self.read('config.lora',response)
        jobs=self.manager.state()['jobs']
        self.assertEqual(next(x for x in jobs if x['request_id']==request['request_id'])['status'],'verified')

    def test_mismatch_not_verified(self):
        self.metadata();report=self.lora()
        preview=self.manager.preview(dict(section='config.lora',revision=report['revision'],changes={'hop_limit':5}))
        job=self.manager.dispatch(self.request('solar_apply',preview_id=preview['preview_id']))
        self.manager.receive(self.packet(job),self.iface);self.now+=SPACING
        response=admin_pb2.AdminMessage();response.get_config_response.lora.hop_limit=4
        self.read('config.lora',response)
        self.assertEqual(self.manager.state()['jobs'][1]['status'],'mismatch')

    def test_secrets_modem_managed_and_protected_nodes_rejected(self):
        self.metadata();report=self.lora()
        for changes in ({'modem_preset':'LONG_FAST'}, {'tx_enabled':False}, {'region':'US'},
                        {'ignore_incoming':[TARGET]},{'ignore_incoming':[GATEWAY]},{'ignore_incoming':[OTHER]},
                        {'session_passkey':'no'},{'unknown':1},{'hop_limit':8},{'tx_power':31}):
            with self.assertRaises(ValueError):self.manager.preview(dict(section='config.lora',revision=report['revision'],changes=changes))
        for op in ('ignore','unignore','favorite','unfavorite','remove_node'):
            with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_operation',operation=op,node_id=f'!{OTHER:08x}'))
        self.assertEqual(len(self.iface.sent),2)

    def test_session_and_preview_expiry_and_reconnect(self):
        self.metadata();report=self.lora()
        preview=self.manager.preview(dict(section='config.lora',revision=report['revision'],changes={'hop_limit':5}))
        self.now+=EXPIRY
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_apply',preview_id=preview['preview_id']))
        self.iface=FakeInterface()
        state=self.manager.state();self.assertFalse(state['metadata_ready']);self.assertFalse(state['session_ready'])
        with self.assertRaises(ValueError):self.manager.preview(dict(section='config.lora',revision=report['revision'],changes={'hop_limit':5}))

    def test_key_and_gateway_identity_gates(self):
        self.iface.localNode.nodeNum=OTHER
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='metadata'))
        self.iface.localNode.nodeNum=GATEWAY
        self.iface.nodesByNum[TARGET]['user']['publicKey']=base64.b64encode(b'X'*32).decode()
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='metadata'))
        self.assertEqual(self.iface.sent,[])

    def test_sensitive_values_never_persist(self):
        self.metadata()
        response=admin_pb2.AdminMessage(session_passkey=SESSION)
        response.get_config_response.security.private_key=b'private-canary-123456789012345678'
        response.get_config_response.security.admin_key.append(KEY)
        report=self.read('config.security',response)
        self.assertEqual(report['editable_fields'],[])
        data=json.dumps(self.manager.state()).encode()
        for canary in (SESSION,base64.b64encode(SESSION),b'private-canary',base64.b64encode(KEY)):
            self.assertNotIn(canary,data)
            self.assertNotIn(canary,Path(self.tmp.name,'solar-control.sqlite3').read_bytes())

    def test_raw_proto_unknown_fields_preserved(self):
        self.metadata();report=self.lora()
        item=self.manager.cache['config.lora'];original=item['message']
        # Unknown field1000, varint123 survives modifying a known field.
        original.MergeFromString(b'\xc0\x3e\x7b');item['revision']=revision(original)
        preview=self.manager.preview(dict(section='config.lora',revision=item['revision'],changes={'hop_limit':4}))
        modified=self.manager.previews[preview['preview_id']]['message']
        self.assertIn(b'\xc0\x3e\x7b',modified.SerializeToString())

    def test_inline_response_before_send_returns_is_correlated(self):
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_device_metadata_response.firmware_version='test'
        self.iface.inline=lambda packet_id:self.manager.receive(self.packet({'packet_id':packet_id},response),self.iface)
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        self.assertEqual(job['status'],'response');self.assertTrue(self.manager.state()['metadata_ready'])

    def test_admission_denial_no_transmission(self):
        def deny():raise ValueError('A manual operation is active')
        self.manager.admission=deny
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='metadata'))
        self.assertEqual(self.iface.sent,[])

    def test_operation_ack_only_and_reboot_explicit(self):
        self.metadata()
        job=self.manager.dispatch(self.request('solar_operation',operation='favorite',node_id='!456789ab'))
        self.manager.receive(self.packet(job),self.iface)
        self.assertEqual(self.manager.state()['jobs'][0]['status'],'acknowledged')
        self.assertEqual(self.iface.sent[-1][0].set_favorite_node,0x456789ab)
        self.now+=SPACING
        self.metadata()  # Explicit refresh, never an implicit session request.
        self.manager.dispatch(self.request('solar_operation',operation='reboot'))
        self.assertEqual(self.iface.sent[-1][0].reboot_seconds,5)


    def test_reconnect_cannot_accept_previous_generation_response(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_device_metadata_response.firmware_version='test'
        self.iface=FakeInterface()
        state=self.manager.state()
        self.assertEqual(state['jobs'][0]['status'],'uncertain')
        self.manager.receive(self.packet(job,response),self.iface)
        self.assertFalse(self.manager.state()['metadata_ready'])

    def test_audit_cannot_be_relabelled_for_another_identity(self):
        self.manager.close()
        for change in ({'target_id':'!456789ab'}, {'gateway_id':'!456789ab'}, {'target_public_key_sha256':'a'*64}):
            with self.assertRaises(ValueError):
                SolarRemoteAdmin(lambda:self.iface,self.tmp.name,dict(self.config,**change),clock=lambda:self.now)
        self.manager=SolarRemoteAdmin(lambda:self.iface,self.tmp.name,self.config,clock=lambda:self.now)

    def test_session_deadline_uses_request_not_arrival_and_length(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        response=admin_pb2.AdminMessage(session_passkey=SESSION);response.get_device_metadata_response.firmware_version='test'
        self.now+=121
        self.respond(job,response)
        state=self.manager.state()
        self.assertTrue(state['metadata_ready']);self.assertFalse(state['session_ready'])
        self.now+=60
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        response.session_passkey=b'wronglength'
        self.respond(job,response)
        self.assertFalse(self.manager.state()['session_ready'])

    def test_busy_is_passive_and_covers_spacing(self):
        self.assertFalse(self.manager.busy());self.assertEqual(self.iface.sent,[])
        self.metadata();self.now-=30
        self.assertTrue(self.manager.busy());self.assertEqual(len(self.iface.sent),1)
        self.now+=30;self.assertFalse(self.manager.busy())
        self.assertEqual(self.iface.sent[0][1]['publicKey'],KEY)

    def test_sdk_debug_logging_blocks_requests_without_changing_logger(self):
        logger=logging.getLogger('meshtastic.mesh_interface');old=logger.level
        try:
            logger.setLevel(logging.DEBUG)
            state=self.manager.state();self.assertFalse(state['connected'])
            with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_read',section='metadata'))
            self.assertEqual(logger.level,logging.DEBUG);self.assertEqual(self.iface.sent,[])
        finally:logger.setLevel(old)

    def test_local_nak_is_failure_and_local_ack_is_not_delivery(self):
        job=self.manager.dispatch(self.request('solar_read',section='metadata'))
        packet=self.packet(job,**{'from':GATEWAY,'transportMechanism':'TRANSPORT_INTERNAL'})
        self.manager.receive(packet,self.iface)
        self.assertEqual(self.manager.state()['jobs'][0]['status'],'waiting')
        packet['decoded']['routing']['errorReason']='PKI_FAILED'
        self.manager.receive(packet,self.iface)
        self.assertEqual(self.manager.state()['jobs'][0]['status'],'rejected')
        self.assertFalse(self.manager.state()['metadata_ready'])

    def test_cancel_reboot_is_not_exposed_with_incompatible_spacing(self):
        self.metadata()
        with self.assertRaises(ValueError):self.manager.dispatch(self.request('solar_operation',operation='cancel_reboot'))
        self.assertEqual(len(self.iface.sent),1)


if __name__=='__main__':unittest.main()
