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
NUM = 0x1234ABCD
IDENT = '!1234abcd'


class CollectorMetadataTests(unittest.TestCase):
    def setUp(self):
        rendered = re.sub(r'@@[A-Z_]+@@', '1', SOURCE.read_text(encoding='utf-8'))
        names = {'open_database', 'snapshot_identity_value', 'snapshot_nodes'}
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


if __name__ == '__main__':
    unittest.main()