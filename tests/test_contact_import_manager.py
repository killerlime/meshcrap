"""Offline contact-import regressions; no radio, network, or production data."""
import base64
import copy
import contextlib
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'source'))
from google.protobuf.json_format import MessageToDict
from meshtastic.protobuf import admin_pb2
import contact_import_manager as module
from contact_import import parse_contact_url

RECEIVER = 0x01020304
TARGET = 0x12345678


def link(number=TARGET, name='Garden', short='GARD', key=b'k' * 32, ignored=False, verified=False):
    contact = admin_pb2.SharedContact(node_num=number, should_ignore=ignored, manually_verified=verified)
    contact.user.id = f'!{number:08x}'
    contact.user.long_name = name
    contact.user.short_name = short
    contact.user.public_key = key
    contact.user.hw_model = 9
    return 'https://meshtastic.org/v/#' + base64.urlsafe_b64encode(contact.SerializeToString()).decode().rstrip('=')


class FakeInterface:
    def __init__(self):
        self.nodesByNum = {}
        self.nodes = {}
        self.isConnected = threading.Event()
        self.isConnected.set()
        self.calls = []
        self.fail = False
        self.none = False
        self.localNode = SimpleNamespace(nodeNum=RECEIVER, iface=self, noProto=False, _sendAdmin=self.send,
                                         ensureSessionKey=lambda: (_ for _ in ()).throw(AssertionError('No session-key probing')))

    def send(self, admin):
        self.calls.append(copy.deepcopy(admin))
        if self.fail:
            raise TimeoutError('sensitive transport exception')
        return None if self.none else SimpleNamespace(id=42)

    def receive_contact(self, url, last_heard=123):
        contact = parse_contact_url(url)
        user = MessageToDict(contact.user)
        node = dict(num=contact.node_num, user=user, lastHeard=last_heard)
        self.nodesByNum[contact.node_num] = node
        self.nodes[user['id']] = node


class ContactImportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base = Path(self.temporary.name)
        self.iface = FakeInterface()
        self.manager = module.ContactImportManager(self.base)
        self.url = link()
        self.key = 'request_0123456789abcdef'

    def request(self, url=None, request_id=None):
        url = self.url if url is None else url
        preview = self.manager.preview(self.iface, url)
        return dict(url=url, receiver_id=preview['receiver_id'], revision=preview['revision'],
                    request_id=request_id or self.key)

    def test_preview_is_offline_and_does_not_create_store(self):
        preview = self.manager.preview(self.iface, self.url)
        self.assertTrue(preview['allowed'])
        self.assertFalse(preview['duplicate'])
        self.assertEqual(preview['node_id'], '!12345678')
        self.assertEqual(preview['receiver_id'], '!01020304')
        self.assertEqual(len(preview['revision']), 64)
        self.assertFalse(list(self.base.iterdir()))
        self.assertFalse(self.iface.calls)

    def test_import_submitted_once_without_cache_or_history_mutation(self):
        history = self.base / 'mesh.db'
        history.write_bytes(b'unrelated collector history')
        digest = hashlib.sha256(history.read_bytes()).hexdigest()
        request = self.request(link(ignored=True, verified=True))
        result = self.manager.apply(self.iface, request)
        self.assertEqual(result['status'], 'submitted')
        self.assertEqual(result['packet_id'], 42)
        self.assertEqual(len(self.iface.calls), 1)
        sent = self.iface.calls[0]
        self.assertEqual(sent.WhichOneof('payload_variant'), 'add_contact')
        self.assertEqual(sent.add_contact.node_num, TARGET)
        self.assertFalse(sent.add_contact.should_ignore)
        self.assertFalse(sent.add_contact.manually_verified)
        self.assertFalse(self.iface.nodes)
        self.assertFalse(self.iface.nodesByNum)
        self.assertEqual(module.imported_contact_ids(self.base), {TARGET})
        self.assertEqual(hashlib.sha256(history.read_bytes()).hexdigest(), digest)

    def test_empty_key_contact_allowed_without_fabricating_key(self):
        request = self.request(link(key=b''))
        self.assertFalse(self.manager.preview(self.iface, request['url'])['has_public_key'])
        self.assertEqual(self.manager.apply(self.iface, request)['status'], 'submitted')
        self.assertFalse(self.iface.calls[0].add_contact.user.public_key)

    def test_status_waits_for_real_cached_identity(self):
        self.manager.apply(self.iface, self.request())
        self.assertEqual(self.manager.status(self.iface, self.key)['status'], 'submitted')
        self.iface.receive_contact(link(key=b'x' * 32))
        self.assertEqual(self.manager.status(self.iface, self.key)['status'], 'submitted')
        self.iface.receive_contact(self.url, last_heard=9876)
        result = self.manager.status(self.iface, self.key)
        self.assertEqual(result['status'], 'confirmed')
        self.assertIsNotNone(result['confirmed_at'])
        self.assertEqual(self.iface.nodesByNum[TARGET]['lastHeard'], 9876)
        self.assertEqual(len(self.iface.calls), 1)

    def test_restart_retry_never_resends(self):
        request = self.request()
        self.manager.apply(self.iface, request)
        restarted = module.ContactImportManager(self.base)
        self.assertEqual(restarted.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(len(self.iface.calls), 1)

    def test_request_identifier_cannot_be_reused_for_other_contact(self):
        self.manager.apply(self.iface, self.request())
        with self.assertRaisesRegex(ValueError, 'different contact'):
            self.manager.apply(self.iface, self.request(link(number=0x22345678)))
        self.assertEqual(len(self.iface.calls), 1)

    def test_timeout_persists_uncertain_and_does_not_leak_exception(self):
        request = self.request()
        self.iface.fail = True
        result = self.manager.apply(self.iface, request)
        self.assertEqual(result['status'], 'uncertain')
        self.assertNotIn('sensitive', json.dumps(result))
        self.assertEqual(module.imported_contact_ids(self.base), {TARGET})
        self.manager.apply(self.iface, request)
        self.assertEqual(len(self.iface.calls), 1)

    def test_none_send_result_remains_uncertain(self):
        self.iface.none = True
        self.assertEqual(self.manager.apply(self.iface, self.request())['status'], 'uncertain')
        self.assertEqual(module.imported_contact_ids(self.base), {TARGET})

    def test_exact_duplicate_is_noop_preserving_last_heard(self):
        self.iface.receive_contact(self.url)
        preview = self.manager.preview(self.iface, self.url)
        self.assertTrue(preview['duplicate'])
        result = self.manager.apply(self.iface, self.request())
        self.assertEqual(result['status'], 'already_present')
        self.assertFalse(self.iface.calls)
        self.assertEqual(self.iface.nodesByNum[TARGET]['lastHeard'], 123)
        self.assertFalse((self.base / module.DATABASE).exists())

    def test_conflicting_key_is_blocked(self):
        self.iface.receive_contact(link(key=b'x' * 32))
        preview = self.manager.preview(self.iface, self.url)
        self.assertFalse(preview['allowed'])
        self.assertIn('public key', preview['reason'])
        with self.assertRaisesRegex(ValueError, 'public key'):
            self.manager.apply(self.iface, self.request())
        self.assertFalse(self.iface.calls)

    def test_different_existing_identity_is_blocked(self):
        self.iface.receive_contact(link(name='Different'))
        preview = self.manager.preview(self.iface, self.url)
        self.assertFalse(preview['allowed'])
        self.assertIn('different identity', preview['reason'])
        self.assertFalse(self.iface.calls)

    def test_self_contact_is_blocked(self):
        url = link(number=RECEIVER)
        preview = self.manager.preview(self.iface, url)
        self.assertFalse(preview['allowed'])
        with self.assertRaisesRegex(ValueError, 'receiver itself'):
            self.manager.apply(self.iface, self.request(url))
        self.assertFalse(self.iface.calls)

    def test_invalid_link_never_creates_audit(self):
        with self.assertRaises(ValueError):
            self.manager.preview(self.iface, 'https://evil.invalid/v/#AAAA')
        self.assertFalse(list(self.base.iterdir()))
        self.assertFalse(self.iface.calls)

    def test_target_cache_change_invalidates_preview(self):
        request = self.request()
        self.iface.receive_contact(self.url)
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.manager.apply(self.iface, request)
        self.assertFalse(self.iface.calls)

    def test_receiver_change_invalidates_preview(self):
        request = self.request()
        self.iface.localNode.nodeNum = 0x81596948
        with self.assertRaisesRegex(ValueError, 'Receiver changed'):
            self.manager.apply(self.iface, request)
        self.assertFalse(self.iface.calls)

    def test_reconnection_invalidates_preview_even_same_receiver(self):
        request = self.request()
        replacement = FakeInterface()
        with self.assertRaisesRegex(ValueError, 'changed'):
            self.manager.apply(replacement, request)
        self.assertFalse(replacement.calls)

    def test_disconnected_receiver_is_rejected(self):
        self.iface.isConnected.clear()
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.manager.preview(self.iface, self.url)
        self.assertFalse(self.iface.calls)

    def test_unknown_cached_identity_is_not_overwritten(self):
        self.iface.nodesByNum[TARGET] = {'num': TARGET}
        self.assertFalse(self.manager.preview(self.iface, self.url)['allowed'])
        self.assertFalse(self.iface.calls)

    def test_status_checks_owning_receiver(self):
        self.manager.apply(self.iface, self.request())
        self.iface.localNode.nodeNum += 1
        with self.assertRaisesRegex(ValueError, 'different receiver'):
            self.manager.status(self.iface, self.key)
        self.assertEqual(len(self.iface.calls), 1)

    def test_missing_provenance_store_not_created(self):
        self.assertEqual(module.imported_contact_ids(self.base), set())
        self.assertFalse(list(self.base.iterdir()))

    def test_corrupt_provenance_fails_closed(self):
        (self.base / module.DATABASE).write_bytes(b'not sqlite')
        with self.assertRaisesRegex(ValueError, 'provenance'):
            module.imported_contact_ids(self.base)

    def test_audit_never_stores_raw_url(self):
        self.manager.apply(self.iface, self.request())
        dbpath = self.base / module.DATABASE
        self.assertNotIn(self.url.encode(), dbpath.read_bytes())
        with contextlib.closing(sqlite3.connect(dbpath)) as db:
            row = db.execute('SELECT before_json, status, contact FROM contact_imports').fetchone()
        self.assertEqual(json.loads(row[0]), {'exists': False})
        self.assertEqual(row[1], 'submitted')
        stored = admin_pb2.SharedContact()
        stored.ParseFromString(row[2])
        self.assertEqual(stored.node_num, TARGET)

    def test_audit_cap_never_discards_idempotency_or_sends_new_contact(self):
        request = self.request()
        self.manager.apply(self.iface, request)
        with patch.object(module, 'MAX_AUDIT', 1):
            with self.assertRaisesRegex(ValueError, 'audit is full'):
                self.manager.apply(self.iface, self.request(link(number=0x22345678), 'second_0123456789abcdef'))
        self.assertEqual(len(self.iface.calls), 1)
        self.assertEqual(self.manager.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(len(self.iface.calls), 1)

    def test_new_action_identifier_cannot_repeat_an_unconfirmed_import(self):
        self.manager.apply(self.iface, self.request())
        preview = self.manager.preview(self.iface, self.url)
        self.assertFalse(preview['allowed'])
        self.assertEqual(preview['pending_request_id'], self.key)
        with self.assertRaisesRegex(ValueError, 'still unconfirmed'):
            self.manager.apply(self.iface, self.request(request_id='retry_0123456789abcdef'))
        self.assertEqual(len(self.iface.calls), 1)

    def test_uncertain_timeout_cannot_be_retried_under_another_identifier(self):
        self.iface.fail = True
        self.manager.apply(self.iface, self.request())
        restarted = module.ContactImportManager(self.base)
        preview = restarted.preview(self.iface, self.url)
        self.assertFalse(preview['allowed'])
        self.assertEqual(preview['pending_request_id'], self.key)
        self.assertEqual(len(self.iface.calls), 1)

    def confirmed_then_cache_lost(self):
        request = self.request()
        self.manager.apply(self.iface, request)
        self.iface.receive_contact(self.url)
        self.assertEqual(self.manager.status(self.iface, self.key)['status'], 'confirmed')
        self.iface.nodes.clear()
        self.iface.nodesByNum.clear()
        return request

    def test_confirmed_key_conflict_remains_blocked_after_cache_loss(self):
        self.confirmed_then_cache_lost()
        restarted = module.ContactImportManager(self.base)
        other_url = link(key=b'x' * 32)
        preview = restarted.preview(self.iface, other_url)
        self.assertFalse(preview['allowed'])
        self.assertIn('previously confirmed public key', preview['reason'])
        self.assertEqual(preview['confirmed_request_id'], self.key)
        request = dict(url=other_url, receiver_id=preview['receiver_id'], revision=preview['revision'], request_id='new_key_0123456789abcdef')
        with self.assertRaisesRegex(ValueError, 'previously confirmed public key'):
            restarted.apply(self.iface, request)
        self.assertEqual(len(self.iface.calls), 1)

    def test_confirmed_identity_conflict_remains_blocked_after_cache_loss(self):
        self.confirmed_then_cache_lost()
        other_url = link(name='Changed')
        preview = self.manager.preview(self.iface, other_url)
        self.assertFalse(preview['allowed'])
        self.assertIn('previously confirmed identity', preview['reason'])
        with self.assertRaisesRegex(ValueError, 'previously confirmed identity'):
            self.manager.apply(self.iface, self.request(other_url, 'new_name_0123456789abcdef'))
        self.assertEqual(len(self.iface.calls), 1)

    def test_same_confirmed_identity_does_not_resend_after_cache_loss(self):
        original = self.confirmed_then_cache_lost()
        restarted = module.ContactImportManager(self.base)
        preview = restarted.preview(self.iface, self.url)
        self.assertFalse(preview['allowed'])
        self.assertFalse(preview['duplicate'])
        self.assertEqual(preview['status'], 'blocked')
        self.assertIn('already confirmed', preview['reason'])
        self.assertEqual(preview['confirmed_request_id'], self.key)
        with self.assertRaisesRegex(ValueError, 'already confirmed'):
            restarted.apply(self.iface, dict(url=self.url, receiver_id=preview['receiver_id'], revision=preview['revision'], request_id='repeat_0123456789abcdef'))
        self.assertEqual(restarted.apply(self.iface, original)['status'], 'confirmed')
        self.assertEqual(len(self.iface.calls), 1)

    def test_durable_confirmed_key_conflict_cannot_be_hidden_by_new_cache(self):
        self.confirmed_then_cache_lost()
        changed = link(key=b'x' * 32)
        self.iface.receive_contact(changed)
        preview = self.manager.preview(self.iface, changed)
        self.assertFalse(preview['allowed'])
        self.assertFalse(preview['duplicate'])
        self.assertIn('previously confirmed public key', preview['reason'])
        self.assertEqual(len(self.iface.calls), 1)

    def test_confirmed_history_rechecked_inside_reservation_transaction(self):
        self.confirmed_then_cache_lost()
        # Simulate a second worker confirming after the preview read by hiding
        # history only from the preflight lookup, never from the transaction.
        with patch.object(self.manager, '_confirmed_for', return_value=[]):
            request = self.request(link(key=b'x' * 32), 'racing_0123456789abcdef')
            with self.assertRaisesRegex(ValueError, 'confirmed contact import'):
                self.manager.apply(self.iface, request)
        self.assertEqual(len(self.iface.calls), 1)
        self.assertEqual(module.imported_contact_ids(self.base), {TARGET})

    def test_rollout_hold_blocks_send_and_store_but_allows_preview(self):
        request = self.request()
        hold = self.base / module.ROLLOUT_HOLD
        hold.write_text('Rollout in progress', encoding='utf-8')
        self.assertTrue(self.manager.preview(self.iface, self.url)['allowed'])
        with self.assertRaisesRegex(ValueError, 'temporarily unavailable while controls are being updated'):
            self.manager.apply(self.iface, request)
        self.assertFalse(self.iface.calls)
        self.assertFalse((self.base / module.DATABASE).exists())
        hold.unlink()
        self.assertEqual(self.manager.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(len(self.iface.calls), 1)

    def test_dangling_symlink_rollout_hold_blocks_send_and_store(self):
        request = self.request()
        hold = self.base / module.ROLLOUT_HOLD
        try:
            hold.symlink_to(self.base / 'missing-rollout-target')
        except (OSError, NotImplementedError) as error:
            self.skipTest('This platform does not permit test symlinks: ' + type(error).__name__)
        self.assertTrue(hold.is_symlink())
        self.assertFalse(hold.exists())
        self.assertTrue(self.manager.preview(self.iface, self.url)['allowed'])
        with self.assertRaisesRegex(ValueError, 'temporarily unavailable while controls are being updated'):
            self.manager.apply(self.iface, request)
        self.assertFalse(self.iface.calls)
        self.assertFalse((self.base / module.DATABASE).exists())
        hold.unlink()
        self.assertEqual(self.manager.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(len(self.iface.calls), 1)

    def test_optional_readback_failure_cannot_trigger_resend(self):
        manager = module.ContactImportManager(self.base, readback=lambda *args: (_ for _ in ()).throw(TimeoutError()))
        request = self.request()
        self.assertEqual(manager.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(manager.apply(self.iface, request)['status'], 'submitted')
        self.assertEqual(len(self.iface.calls), 1)


if __name__ == '__main__':
    unittest.main()
