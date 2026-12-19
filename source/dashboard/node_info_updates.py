"""Small indexed passive NodeInfo change feed; never accesses a radio."""
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

BATCH_SIZE = 100


def timestamp(value):
    try:
        return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return None


def updates(database, cursor=None, now=None):
    now = time.time() if now is None else now
    with closing(sqlite3.connect(Path(database).resolve().as_uri() + '?mode=ro', uri=True, timeout=.5)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA query_only=ON')
        # portnum's index includes rowid, so quiet polls never scan history.
        order = 'DESC' if cursor is None else 'ASC'
        clause, params = ('', []) if cursor is None else ('AND p.row_id > ?', [cursor])
        rows = db.execute(f'''SELECT p.row_id,p.from_num,p.rx_time,p.collector_time,
            p.observation_type,p.transport,n.node_id,n.long_name,n.short_name,n.hw_model,n.role,
            n.updated_at,n.last_heard,
            json_extract(CASE WHEN json_valid(p.raw_json) THEN p.raw_json ELSE '{{}}' END,'$.viaMqtt') via_mqtt,
            json_extract(CASE WHEN json_valid(p.raw_json) THEN p.raw_json ELSE '{{}}' END,'$.via_mqtt') via_mqtt_snake
            FROM packets p LEFT JOIN nodes n ON n.node_num=p.from_num
            WHERE p.portnum='NODEINFO_APP' {clause}
            ORDER BY p.row_id {order} LIMIT ?''', params + [BATCH_SIZE]).fetchall()
        if cursor is None:
            rows = list(reversed(rows))
            cursor = rows[0]['row_id'] - 1 if rows else 0
        changed = {}
        for row in rows:
            received = row['rx_time']
            fresh = (type(received) in (int, float) and math.isfinite(received)
                     and -30 <= now - received <= 120)
            eligible = (row['observation_type'] in (None, 'LIVE') and fresh
                        and row['transport'] == 'TRANSPORT_LORA'
                        and not row['via_mqtt'] and not row['via_mqtt_snake'])
            if eligible and row['updated_at']:
                stored, observed = timestamp(row['updated_at']), timestamp(row['collector_time'])
                if stored is not None and observed is not None and stored < observed:
                    # Packet persistence precedes its node-row transaction. Retry
                    # this cursor on the next check instead of announcing old data.
                    break
            cursor = row['row_id']
            number = row['from_num']
            if not eligible or type(number) is not int or not 0 < number < 0xffffffff:
                continue
            if not row['updated_at']:
                continue  # Excluded/removed nodes must not be reintroduced by the UI.
            ident = f'!{number:08x}'
            if row['node_id'] not in (None, '', ident):
                continue
            changed[number] = dict(node_num=number,node_id=ident,long_name=row['long_name'],
                short_name=row['short_name'],hw_model=row['hw_model'],role=row['role'],
                node_updated_at=row['updated_at'],event_id=row['row_id'])
        return dict(cursor=cursor,nodes=list(changed.values()),more=bool(rows and len(rows)==BATCH_SIZE and cursor==rows[-1]['row_id']))


def register_node_info_updates(app, database):
    from flask import jsonify, request

    @app.get('/api/node-info/updates')
    def node_info_updates():
        raw = request.args.get('after')
        if raw is not None and (not raw.isascii() or not raw.isdecimal() or len(raw)>19 or int(raw)>9223372036854775807):
            return jsonify(error='Invalid NodeInfo cursor'),400
        try:
            response = jsonify(updates(database, int(raw) if raw is not None else None))
        except sqlite3.Error:
            response = jsonify(error='NodeInfo updates temporarily unavailable')
            response.status_code = 503
        response.headers['Cache-Control'] = 'no-store'
        return response
