"""Bounded, envelope-only packet inspection. Relay bytes are not unique IDs."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path


def describe_packet(packet, nodes=()):
    if not isinstance(packet, dict):
        return {}
    tag = packet.get('relayNode', packet.get('relay_node'))
    relay = None
    if type(tag) is int and 0 < tag < 256:
        candidates = []
        for node in nodes:
            number = node.get('node_num')
            identity = f'!{number:08x}' if type(number) is int else node.get('node_id')
            if (type(number) is int and number & 255 == tag
                    and identity != packet.get('_collectorReceiverId')):
                candidates.append(dict(node_id=identity, name=node.get('long_name') or node.get('short_name') or identity))
        relay = dict(tag=f'0x{tag:02X}', candidates=candidates[:12], candidate_count=len(candidates),
                     certainty='tag_only', note='Only the relay byte is known; candidate names are not verified identities.')
    pid = packet.get('id')
    return dict(packet_id=f'0x{pid:08X}' if type(pid) is int and 0 <= pid <= 0xffffffff else None,
                sender=packet.get('fromId') or packet.get('from'), destination=packet.get('toId') or packet.get('to'),
                receiver=packet.get('_collectorReceiverId'), radio_time=packet.get('_collectorOriginalRxTime') or packet.get('rxTime'),
                observation=packet.get('_collectorObservationType', 'Not recorded'),
                transport=packet.get('transportMechanism', packet.get('transport_mechanism', 'Not recorded')),
                via_mqtt=bool(packet.get('viaMqtt') or packet.get('via_mqtt')),
                rssi=packet.get('rxRssi'), snr=packet.get('rxSnr'), channel=packet.get('channel'),
                hop_limit=packet.get('hopLimit'), hop_start=packet.get('hopStart'), relay=relay)


def enrich_packet_details(database, messages):
    ids = [m['id'] for m in messages if type(m.get('id')) is int][:101]
    if not ids:
        return
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        packets = {r['row_id']: r['raw_json'] for r in db.execute(
            'SELECT row_id,raw_json FROM packets WHERE row_id IN (' + ','.join('?' for _ in ids) + ')', ids)}
        nodes = [dict(r) for r in db.execute('SELECT node_num,node_id,long_name,short_name FROM nodes LIMIT 3000')]
    for message in messages:
        raw = packets.get(message.get('id'))
        if raw:
            try:
                message['packet_details'] = describe_packet(json.loads(raw), nodes)
            except (ValueError, TypeError):
                pass
