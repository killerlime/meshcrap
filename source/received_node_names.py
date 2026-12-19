"""Names learned from fresh received NODEINFO_APP packets; no radio operations."""
import math
import time


def meaningful_name(value, number):
    if not isinstance(value, str):
        return None
    value = value.strip()
    ident = f'{number:08x}'
    defaults = {'', 'unknown', 'unset', 'none', ident, '!' + ident,
                ident[-4:], 'meshtastic ' + ident[-4:],
                'node ' + ident, 'node !' + ident}
    return None if value.casefold() in defaults else value


def apply_received_names(db, packet, decoded, now=None):
    """Use only this sender's fresh identity, inside the owner's transaction.

    A node can first be heard through telemetry and learn its name later.
    Startup replay and older observations never replace newer local metadata.
    """
    if decoded.get('portnum') != 'NODEINFO_APP':
        return False
    if packet.get('_collectorObservationType') not in (None, 'LIVE'):
        return False
    if any(packet.get(key) for key in ('viaMqtt', 'pkiEncrypted', 'encrypted')):
        return False
    number, received = packet.get('from'), packet.get('rxTime')
    now = time.time() if now is None else now
    if type(number) is not int or not 0 < number < 0xffffffff:
        return False
    if type(received) not in (int, float) or not math.isfinite(received) or not -30 <= now - received <= 120:
        return False
    user = decoded.get('user')
    if not isinstance(user, dict):
        return False
    ident = f'!{number:08x}'
    if user.get('id') not in (None, '', ident) or packet.get('fromId') not in (None, '', ident):
        return False
    long_name = meaningful_name(user.get('longName'), number)
    short_name = meaningful_name(user.get('shortName'), number)
    if long_name is None and short_name is None:
        return False
    old = db.execute('SELECT long_name,last_heard FROM nodes WHERE node_num=?', (number,)).fetchone()
    if old is not None and old[1] is not None and received < old[1]:
        return False
    previous_name = old[0] if old else None
    # A link by name is unambiguous only when this was its sole node.
    sole_name = bool(previous_name and db.execute(
        'SELECT COUNT(*) FROM nodes WHERE long_name=?', (previous_name,)).fetchone()[0] == 1)
    db.execute('''INSERT INTO nodes(node_num,node_id,long_name,short_name)
                  VALUES(?,?,?,?) ON CONFLICT(node_num) DO UPDATE SET
                  node_id=COALESCE(nodes.node_id,excluded.node_id),
                  long_name=COALESCE(excluded.long_name,nodes.long_name),
                  short_name=COALESCE(excluded.short_name,nodes.short_name)''',
               (number, ident, long_name, short_name))
    if long_name is not None and long_name != previous_name:
        tables = {row[0] for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('sites','node_notes')")}
        if 'sites' in tables and sole_name:
            db.execute('UPDATE sites SET node_long_name=? WHERE node_long_name=?', (long_name, previous_name))
        if 'node_notes' in tables:
            db.execute('UPDATE node_notes SET long_name=? WHERE node_num=?', (long_name, number))
    return True
