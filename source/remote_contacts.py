"""Explicit remote contact previews; all transmission stays in the admin owner."""
import hashlib
import json
import sqlite3
import uuid
from pathlib import Path
from google.protobuf.json_format import ParseDict
from meshtastic.protobuf import admin_pb2, mesh_pb2
from contact_import import _sanitized, parse_contact_url, contact_preview


def allowed_contact(base, identity):
    base = Path(base)
    if base.parent.name == 'remote-admin':
        base = base.parent.parent
    policy = Path(base) / 'node-exclusions.json'
    if policy.exists():
        data = json.loads(policy.read_text())
        if data.get('version') != 1 or identity in {x['node_id'] for x in data['excluded_nodes']}:
            raise ValueError('This contact is excluded from this installation')
    database = Path(base) / 'mesh.db'
    if database.exists():
        with sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True, timeout=2) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='node_rf_reappearance_guards'").fetchone():
                row = db.execute('SELECT released_at FROM node_rf_reappearance_guards WHERE node_id=?', (identity,)).fetchone()
                if row is not None and row[0] is None:
                    raise ValueError('This contact must first return through fresh RF')


def cached_contact(iface, identity):
    number = int(identity[1:], 16)
    raw = (getattr(iface, 'nodesByNum', {}) or {}).get(number)
    if not isinstance(raw, dict) or not isinstance(raw.get('user'), dict):
        raise ValueError('Contact is not in the current receiver cache')
    user = mesh_pb2.User()
    ParseDict(raw['user'], user, ignore_unknown_fields=True)
    if not user.id:
        user.id = identity
    contact = admin_pb2.SharedContact(node_num=number)
    contact.user.CopyFrom(user)
    return _sanitized(contact)


class RemoteContactSupport:
    def contact_candidates(self):
        try:
            iface, _ = self._iface()
        except ValueError:
            return []
        result = []
        for number, raw in list((getattr(iface, 'nodesByNum', {}) or {}).items())[:1000]:
            if type(number) is not int or not 3 < number < 0xffffffff or number == self.target:
                continue
            identity = f'!{number:08x}'
            user = raw.get('user', {}) if isinstance(raw, dict) else {}
            item = dict(node_id=identity, name=user.get('longName') or user.get('long_name') or identity,
                        eligible=False, reason='A valid public key and contact identity are required')
            try:
                allowed_contact(self.base, identity)
                contact = cached_contact(iface, identity)
                if len(contact.user.public_key) == 32:
                    item.update(eligible=True, reason=None)
            except (ValueError, TypeError, KeyError, sqlite3.Error):
                pass
            result.append(item)
        return sorted(result, key=lambda x: (x['node_id'] != self.gateway_id, str(x['name']).casefold()))

    def preview_contact(self, request):
        iface, _ = self._iface()
        if not self.metadata_ready:
            raise ValueError('Read device metadata first on this connection')
        self._session_key()
        if 'add_contact' not in admin_pb2.AdminMessage.DESCRIPTOR.fields_by_name:
            raise ValueError('The installed library cannot send remote contacts')
        if 'contact_url' in request:
            contact = parse_contact_url(request['contact_url'])
            source = 'contact_link'
        else:
            identity = request.get('node_id')
            if not isinstance(identity, str) or len(identity) != 9 or identity[0] != '!':
                raise ValueError('Choose a contact from the receiver cache')
            contact = cached_contact(iface, identity)
            source = 'receiver_cache'
        identity = f'!{contact.node_num:08x}'
        allowed_contact(self.base, identity)
        if identity == self.target_id:
            raise ValueError('The contact must differ from the remote target')
        if len(contact.user.public_key) != 32 or not any(contact.user.public_key):
            raise ValueError('A nonzero 32-byte contact public key is required')
        cache = (getattr(iface, 'nodesByNum', {}) or {}).get(contact.node_num)
        cache_revision = None
        if cache is not None:
            known = cached_contact(iface, identity)
            if bytes(known.user.public_key) != bytes(contact.user.public_key):
                raise ValueError('Contact key differs from the current receiver cache')
            cache_revision = hashlib.sha256(known.SerializeToString(deterministic=True)).hexdigest()
        detail = contact_preview(contact)
        key = uuid.uuid4().hex
        now = self.clock()
        self.previews = {k: v for k, v in self.previews.items() if now < v['expires_at']}
        if len(self.previews) >= 40:
            raise ValueError('Too many outstanding previews; wait for old previews to expire')
        result = dict(preview_id=key, section='contact', contact=detail, source=source,
                      expires_at=min(now + 120, self.session['at'] + 120),
                      warning='Confirm the contact identity and key fingerprint. This changes the selected remote radio, '
                      'not dashboard RF history, and does not grant admin access. Firmware may favorite an added contact; '
                      'CLIENT_BASE needs a separate Favorite action after acknowledgment. An ACK does not verify its node database.')
        self.previews[key] = dict(result, kind='contact', contact_message=contact, consumed=False,
                                  interface=iface, cache_bound=cache is not None, cache_revision=cache_revision)
        return result

    def apply_contact(self, request, signature, iface, key, preview):
        if preview['consumed'] or self.clock() >= preview['expires_at'] or preview['interface'] is not iface:
            raise ValueError('Contact review expired; prepare it again')
        contact = preview['contact_message']
        identity = f'!{contact.node_num:08x}'
        allowed_contact(self.base, identity)
        if preview['cache_bound']:
            current = cached_contact(iface, identity)
            if hashlib.sha256(current.SerializeToString(deterministic=True)).hexdigest() != preview['cache_revision']:
                raise ValueError('Contact changed since review; prepare it again')
        elif contact.node_num in (getattr(iface, 'nodesByNum', {}) or {}):
            if bytes(cached_contact(iface, identity).user.public_key) != bytes(contact.user.public_key):
                raise ValueError('Contact key differs from the current receiver cache')
        message = admin_pb2.AdminMessage()
        message.add_contact.CopyFrom(contact)
        message.session_passkey = self._session_key()
        data = dict(operation='add_contact', node_id=identity, contact=preview['contact'],
                    message='Contact submitted once. ACK confirms delivery only; the remote node database is not readable here.')
        result = self._send(request, signature, None, message, data, iface, key)
        preview['consumed'] = True
        return result
