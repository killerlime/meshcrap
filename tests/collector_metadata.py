"""Offline reconnect-metadata regressions using the real snapshot SQL."""
import ast
import re
import sqlite3
import sys
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace

SOURCE = Path(__file__).resolve().parents[1] / 'source' / 'collector.py'
sys.path.insert(0, str(SOURCE.parent))
NUM = 0x1234ABCD
IDENT = '!1234abcd'


class CollectorMetadataTests(unittest.TestCase):
    def setUp(self):
        rendered = re.sub(r'@@[A-Z_]+@@', '1', SOURCE.read_text(encoding='utf-8'))
        names = {'open_database', 'snapshot_identity_value', 'snapshot_nodes',
                 'update_node_from_packet', 'extract_position', 'extract_metrics'}
        functions = [n for n in ast.parse(rendered).body if isinstance(n, ast.FunctionDef) and n.name in names]
        self.assertEqual({n.name for n in functions}, names)
        self.imported_contacts = set()
        provenance = SimpleNamespace(imported_contact_ids=lambda base: set(self.imported_contacts))
        module_patch = patch.dict(sys.modules, {'contact_import_manager': provenance})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        self.env = {'sqlite3': sqlite3, 'DB_FILE': ':memory:', 'BASE_DIR': Path('unused-test-data'), 'db_lock': threading.Lock(),
                    'now_iso': lambda: 'new-time', 'log_event': lambda *args: None,
                    'reported_role': lambda user: user.get('role')}
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), 'exec'), self.env)
        self.db = self.env['db'] = self.env['open_database']()
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('ALTER TABLE nodes ADD COLUMN notes TEXT')
        self.db.execute('CREATE TABLE sites (name TEXT, node_long_name TEXT, notes TEXT)')
        self.db.execute('CREATE TABLE node_notes(node_num INTEGER PRIMARY KEY,long_name TEXT,note TEXT)')

    def seed(self):
        self.db.execute('INSERT INTO nodes (node_num,node_id,long_name,short_name,hw_model,role,latitude,longitude,battery_level,notes) VALUES (?,?,?,?,?,?,?,?,?,?)',
                        (NUM, IDENT, 'Garden Relay', 'GARD', 'RAK4631', 'ROUTER', 10.0, 20.0, 85, 'Operator note'))
        self.db.execute("INSERT INTO sites VALUES ('Garden','Garden Relay','Site note')")
        self.db.commit()

    def snapshot(self, user, **extra):
        self.env['snapshot_nodes'](SimpleNamespace(nodes={IDENT: dict(num=NUM, user=user, **extra)}))
        return dict(self.db.execute('SELECT * FROM nodes WHERE node_num=?', (NUM,)).fetchone())

    def test_imported_contact_snapshot_preserves_measured_last_heard(self):
        self.seed()
        self.db.execute('UPDATE nodes SET last_heard=777 WHERE node_num=?', (NUM,))
        self.db.commit()
        self.imported_contacts.add(NUM)
        row = self.snapshot({'longName': 'Garden Relay'}, lastHeard=2000)
        self.assertEqual(row['last_heard'], 777)

    def test_default_names_preserve_meaningful_saved_metadata(self):
        self.seed()
        for name in (None, '', '  ', 'UNKNOWN', 'none', 'UNSET', IDENT, '1234ABCD',
                     'abcd', 'Meshtastic abcd', 'Node !1234abcd', ' NODE 1234ABCD '):
            with self.subTest(name=name):
                row = self.snapshot({'longName': name, 'shortName': name, 'hwModel': 'UNSET'})
                self.assertEqual((row['long_name'], row['short_name'], row['hw_model']),
                                 ('Garden Relay', 'GARD', 'RAK4631'))

    def test_unknown_hardware_and_enum_zero_preserve_saved_model(self):
        self.seed()
        for model in (None, '', '  ', 'UNSET', 'unknown', 'NONE', 0, '0', False, True):
            with self.subTest(model=model):
                self.assertEqual(self.snapshot({'hwModel': model})['hw_model'], 'RAK4631')
        self.assertEqual(self.snapshot({'hwModel': 37})['hw_model'], '37')

    def test_legitimate_names_and_hardware_still_update(self):
        self.seed()
        row = self.snapshot({'longName': 'Node Garden East', 'shortName': 'EAST', 'hwModel': 'T_ECHO'})
        self.assertEqual((row['long_name'], row['short_name'], row['hw_model']),
                         ('Node Garden East', 'EAST', 'T_ECHO'))

    def test_repeated_reconnects_cannot_undo_valid_update(self):
        self.seed()
        self.snapshot({'longName': 'Garden East', 'shortName': 'EAST', 'hwModel': 'T_ECHO'})
        for _ in range(4):
            row = self.snapshot({'longName': 'Meshtastic abcd', 'shortName': 'abcd', 'hwModel': 0})
            self.assertEqual((row['long_name'], row['short_name'], row['hw_model']),
                             ('Garden East', 'EAST', 'T_ECHO'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM nodes').fetchone()[0], 1)

    def test_unknown_new_node_can_later_receive_meaningful_metadata(self):
        row = self.snapshot({'longName': 'Node !1234abcd', 'shortName': 'abcd', 'hwModel': 'UNSET'})
        self.assertEqual(row['node_id'], IDENT)
        self.assertEqual((row['long_name'], row['short_name'], row['hw_model']), (None, None, None))
        row = self.snapshot({'longName': 'New Relay', 'shortName': 'NEW', 'hwModel': 'T_ECHO'})
        self.assertEqual((row['long_name'], row['short_name'], row['hw_model']), ('New Relay', 'NEW', 'T_ECHO'))

    def test_notes_sites_and_measurement_behavior_remain_intact(self):
        self.seed()
        row = self.snapshot({'longName': 'Meshtastic abcd', 'shortName': 'abcd', 'hwModel': 'UNSET'})
        self.assertEqual((row['role'], row['latitude'], row['longitude'], row['battery_level']),
                         ('ROUTER', 10.0, 20.0, 85))
        row = self.snapshot({'hwModel': 'UNSET', 'role': 'CLIENT'},
                            position={'latitude': 11.0, 'longitude': 21.0, 'altitude': 50},
                            deviceMetrics={'batteryLevel': 75, 'voltage': 3.9}, lastHeard=2000)
        self.assertEqual((row['role'], row['latitude'], row['longitude'], row['altitude'],
                          row['battery_level'], row['voltage'], row['last_heard']),
                         ('CLIENT', 11.0, 21.0, 50, 75, 3.9, 2000))
        self.assertEqual(row['notes'], 'Operator note')
        self.assertEqual([tuple(r) for r in self.db.execute('SELECT * FROM sites')],
                         [('Garden', 'Garden Relay', 'Site note')])
        self.assertEqual(self.db.execute('SELECT count(*) FROM packets').fetchone()[0], 0)
        self.assertEqual(self.db.execute('PRAGMA quick_check').fetchone()[0], 'ok')

    def receive(self, user=None, *, port='NODEINFO_APP', rx=10000, **extra):
        packet = {'from': NUM, 'fromId': IDENT, 'rxTime': rx, **extra}
        decoded = {'portnum': port}
        if user is not None:
            decoded['user'] = user
        with patch('received_node_names.time.time', return_value=10000):
            self.env['update_node_from_packet'](packet, decoded)
        return dict(self.db.execute('SELECT * FROM nodes WHERE node_num=?', (NUM,)).fetchone())

    def test_first_live_nodeinfo_creates_named_node(self):
        row = self.receive({'id': IDENT, 'longName': 'Unit New Relay', 'shortName': 'UNIT'})
        self.assertEqual((row['node_id'], row['long_name'], row['short_name']), (IDENT, 'Unit New Relay', 'UNIT'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM packets').fetchone()[0], 0)

    def test_node_first_heard_without_identity_gets_name_later(self):
        row = self.receive(port='TELEMETRY_APP', rx=9999)
        self.assertIsNone(row['long_name'])
        row = self.receive({'id': IDENT, 'longName': 'Unit Later Identity', 'shortName': 'UNIT'})
        self.assertEqual(row['long_name'], 'Unit Later Identity')

    def test_live_rename_preserves_notes_links_and_measurements(self):
        self.seed()
        self.db.execute('INSERT INTO node_notes VALUES(?,?,?)', (NUM, 'Garden Relay', 'Keep this note'))
        self.db.commit()
        row = self.receive({'id': IDENT, 'longName': 'Garden East', 'shortName': 'EAST'})
        self.assertEqual((row['long_name'], row['short_name']), ('Garden East', 'EAST'))
        self.assertEqual((row['latitude'], row['longitude'], row['battery_level'], row['hw_model'], row['notes']),
                         (10, 20, 85, 'RAK4631', 'Operator note'))
        self.assertEqual(tuple(self.db.execute('SELECT node_long_name,notes FROM sites').fetchone()), ('Garden East', 'Site note'))
        self.assertEqual(tuple(self.db.execute('SELECT long_name,note FROM node_notes').fetchone()), ('Garden East', 'Keep this note'))

    def test_non_nodeinfo_and_encrypted_packets_cannot_rename(self):
        self.seed()
        user = {'longName': 'Wrong', 'shortName': 'WRNG'}
        for port, flags in [('TELEMETRY_APP', {}), ('ADMIN_APP', {}),
                            ('NODEINFO_APP', {'encrypted': 'opaque'}),
                            ('NODEINFO_APP', {'pkiEncrypted': True}),
                            ('NODEINFO_APP', {'viaMqtt': True})]:
            with self.subTest(port=port, flags=flags):
                row = self.receive(user, port=port, **flags)
                self.assertEqual(row['long_name'], 'Garden Relay')

    def test_buffered_stale_and_future_nodeinfo_cannot_rename(self):
        self.seed()
        for rx, flags in [(10000, {'_collectorObservationType': 'BUFFERED'}),
                          (9879, {}), (10031, {}), (float('nan'), {})]:
            with self.subTest(rx=rx, flags=flags):
                row = self.receive({'longName': 'Wrong'}, rx=rx, **flags)
                self.assertEqual(row['long_name'], 'Garden Relay')

    def test_later_local_observation_preserves_name(self):
        self.seed()
        self.db.execute('UPDATE nodes SET last_heard=10001 WHERE node_num=?', (NUM,))
        self.db.commit()
        row = self.receive({'longName': 'Older name'})
        self.assertEqual(row['long_name'], 'Garden Relay')

    def test_partial_identity_and_defaults_preserve_other_name(self):
        self.seed()
        for value in ('', 'UNKNOWN', 'Meshtastic abcd', 'abcd', IDENT, False, 123):
            with self.subTest(value=value):
                row = self.receive({'longName': value, 'shortName': value})
                self.assertEqual((row['long_name'], row['short_name']), ('Garden Relay', 'GARD'))
        row = self.receive({'shortName': 'NEW'})
        self.assertEqual((row['long_name'], row['short_name']), ('Garden Relay', 'NEW'))

    def test_payload_identity_must_match_sender(self):
        self.seed()
        row = self.receive({'id': '!23456789', 'longName': 'Wrong'})
        self.assertEqual(row['long_name'], 'Garden Relay')

    def test_duplicate_names_do_not_move_another_nodes_site(self):
        self.seed()
        self.db.execute('INSERT INTO nodes(node_num,node_id,long_name) VALUES(?,?,?)', (NUM+1, '!1234abce', 'Garden Relay'))
        self.db.commit()
        row = self.receive({'longName': 'Garden East'})
        self.assertEqual(row['long_name'], 'Garden East')
        self.assertEqual(self.db.execute('SELECT node_long_name FROM sites').fetchone()[0], 'Garden Relay')

    def test_secondary_receive_path_also_updates_names(self):
        rendered = re.sub(r'@@[A-Z_]+@@', '1', (SOURCE.parent/'secondary_storage.py').read_text())
        function = next(n for n in ast.parse(rendered).body if isinstance(n, ast.FunctionDef) and n.name=='update_node_from_packet')
        exec(compile(ast.Module(body=[function], type_ignores=[]), 'secondary_storage.py', 'exec'), self.env)
        row = self.receive({'longName': 'Unit Secondary Heard', 'shortName': 'UNIT'})
        self.assertEqual(row['long_name'], 'Unit Secondary Heard')


if __name__ == '__main__':
    unittest.main()
