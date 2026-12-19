"""Index installation must preserve history and reject unexpected definitions."""
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'source/dashboard'))
from read_indexes import install,statements


class Tests(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript((ROOT/'schema.sql').read_text())
        self.db.execute("INSERT INTO packets(row_id,collector_time,from_num,raw_json) VALUES(1,'2026-01-01',42,'{}')")

    def test_idempotent_install_preserves_rows(self):
        sql=statements('from_num != 99')
        install(self.db,sql)
        install(self.db,sql)
        self.assertEqual(self.db.execute('SELECT count(*) FROM packets').fetchone()[0],1)
        for name in sql:
            self.assertIsNotNone(self.db.execute('SELECT sql FROM sqlite_master WHERE name=?',(name,)).fetchone())

    def test_mismatched_index_rejects_before_any_install(self):
        self.db.execute('CREATE INDEX idx_packets_port_time ON packets(from_num)')
        with self.assertRaises(ValueError):install(self.db,statements('from_num != 99'))
        self.assertIsNone(self.db.execute("SELECT 1 FROM sqlite_master WHERE name='idx_packets_sender_time'").fetchone())


if __name__=='__main__':unittest.main()
