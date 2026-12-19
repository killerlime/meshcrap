"""Explicit, backed-up maintenance for dashboard read indexes; no radio access."""
from pathlib import Path
import sqlite3


def statements(rf_predicate):
    return {
        'idx_packets_node_statistics': 'CREATE INDEX idx_packets_node_statistics ON packets(collector_time,from_num,from_id,rx_snr,rx_rssi,hops_used,latitude,longitude,CASE WHEN '+rf_predicate+" THEN 1 ELSE 0 END) WHERE COALESCE(observation_type,'LIVE')='LIVE' AND from_num IS NOT NULL",
        'idx_packets_sender_time': 'CREATE INDEX idx_packets_sender_time ON packets(from_num,collector_time)',
        'idx_packets_time_header': 'CREATE INDEX idx_packets_time_header ON packets(collector_time,from_num,observation_type,transport)',
        'idx_packets_port_time': 'CREATE INDEX idx_packets_port_time ON packets(portnum,collector_time)',
        'idx_packets_position_sender': 'CREATE INDEX idx_packets_position_sender ON packets(from_num,latitude,longitude) WHERE latitude IS NOT NULL OR longitude IS NOT NULL',
        'idx_packets_distance_evidence': "CREATE INDEX idx_packets_distance_evidence ON packets(row_id,from_num,from_id,packet_id,collector_time,rx_time,latitude,longitude,rx_snr,rx_rssi,hops_used) WHERE observation_type='LIVE' AND packet_id IS NOT NULL AND hops_used >= 0 AND rx_snr IS NOT NULL AND " + rf_predicate,
        'idx_packets_coverage_evidence': 'CREATE INDEX idx_packets_coverage_evidence ON packets(latitude,longitude,collector_time,from_num,from_id,rx_snr,rx_rssi,hops_used) WHERE latitude BETWEEN -90 AND 90 AND longitude BETWEEN -180 AND 180 AND NOT (latitude=0 AND longitude=0) AND ' + rf_predicate,
    }


def install(conn, sql):
    normalize = lambda value: ' '.join(value.strip().rstrip(';').split()).replace('IF NOT EXISTS ', '')
    for name, statement in sql.items():
        old = conn.execute("SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
        if old and normalize(old[0]) != normalize(statement):
            raise ValueError('Unexpected existing index: ' + name)
    for name, statement in sql.items():
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone():
            conn.execute(statement)


def main():
    import argparse
    from contextlib import closing
    from rf_evidence import rf_sql
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    parser.add_argument('--backup', required=True, type=Path)
    args = parser.parse_args()
    database = args.database.resolve(strict=True)
    backup = args.backup.resolve()
    if backup.exists() or backup == database:
        parser.error('Backup must be a new separate file')
    with closing(sqlite3.connect(database.as_uri()+'?mode=ro', uri=True)) as source:
        source.execute('BEGIN')
        source.execute('SELECT count(*) FROM sqlite_master').fetchone()
        with closing(sqlite3.connect(backup)) as target:
            source.backup(target)
            if target.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise RuntimeError('Backup integrity failed')
    with closing(sqlite3.connect(database, timeout=10)) as conn:
        with conn:
            conn.execute('BEGIN IMMEDIATE')
            install(conn, statements(rf_sql('p').replace('p.', '')))
        if conn.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise RuntimeError('Database integrity failed')
    print('Dashboard indexes verified; history preserved. Backup:', backup)


if __name__ == '__main__':
    main()
