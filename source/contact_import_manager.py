"""Local contact imports with durable idempotency and no fabricated RF evidence."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time

from google.protobuf.json_format import MessageToDict, ParseDict
from meshtastic.protobuf import admin_pb2, mesh_pb2
from contact_import import parse_contact_url, contact_preview

DATABASE = 'contact-imports.sqlite3'
ROLLOUT_HOLD = '.contact-import-rollout'
MAX_AUDIT = 1000
IDENTITY_FIELDS = ('id', 'long_name', 'short_name', 'hw_model', 'role',
                   'public_key', 'is_licensed', 'is_unmessagable')
REQUEST_ID = re.compile(r'[A-Za-z0-9_-]{16,80}\Z')


def _private_path(base):
    path = Path(base) / DATABASE
    if path.exists() or path.is_symlink():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('Contact import records are unavailable')
    return path


def _safe_user(user):
    value = mesh_pb2.User()
    for name in IDENTITY_FIELDS:
        setattr(value, name, getattr(user, name))
    return value


def _user_bytes(user):
    return _safe_user(user).SerializeToString(deterministic=True)


def _cache(iface, number):
    ident = f'!{number:08x}'
    by_num = getattr(iface, 'nodesByNum', None) or {}
    by_id = getattr(iface, 'nodes', None) or {}
    found = number in by_num or ident in by_id
    raw = by_num.get(number, by_id.get(ident))
    if not found:
        return {'exists': False, 'user': None, 'valid': True}
    try:
        if not isinstance(raw, dict) or not isinstance(raw.get('user'), dict):
            raise ValueError()
        user = mesh_pb2.User()
        ParseDict(raw['user'], user, ignore_unknown_fields=True)
        if not user.id:
            user.id = ident
        if user.id.lower() != ident:
            raise ValueError()
        user.id = ident
        user = _safe_user(user)
        return {'exists': True, 'user': user, 'valid': True}
    except Exception:
        return {'exists': True, 'user': None, 'valid': False}


def _receiver(iface):
    connected = getattr(iface, 'isConnected', None)
    node = getattr(iface, 'localNode', None)
    number = getattr(node, 'nodeNum', None)
    if connected is None or not connected.is_set() or type(number) is not int or not 3 < number < 0xffffffff:
        raise ValueError('Receiver is unavailable; refresh the controls')
    if getattr(node, 'iface', iface) is not iface:
        raise ValueError('Receiver connection changed; refresh the controls')
    if getattr(node, 'noProto', False) or not callable(getattr(node, '_sendAdmin', None)):
        raise ValueError('This receiver connection cannot import contacts')
    if 'add_contact' not in admin_pb2.AdminMessage.DESCRIPTOR.fields_by_name:
        raise ValueError('Contact import is not supported by the installed Meshtastic library')
    return number


def imported_contact_ids(base):
    """Read provenance once per reconnect snapshot; never create a missing store.

    All attempted imports are included, even uncertain submissions: firmware may
    have stamped last_heard before a transport error. Real receive processing is
    unaffected; callers suppress only the radio-cache lastHeard snapshot value.
    """
    path = _private_path(base)
    if not path.exists():
        return set()
    try:
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            return {row[0] for row in db.execute('SELECT node_num FROM imported_contacts')}
    except sqlite3.Error:
        raise ValueError('Contact import provenance is unavailable; skip cached last-heard values') from None


class ContactImportManager:
    def __init__(self, base, readback=None):
        self.base = Path(base)
        self.readback = readback
        self.lock = threading.RLock()

    @contextlib.contextmanager
    def _database(self):
        path = _private_path(self.base)
        self.base.mkdir(parents=True, exist_ok=True)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            _private_path(self.base)
        else:
            os.close(descriptor)
        path.chmod(0o600)
        db = sqlite3.connect(path, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            db.execute('CREATE TABLE IF NOT EXISTS contact_imports (request_id TEXT PRIMARY KEY, receiver_num INTEGER NOT NULL, node_num INTEGER NOT NULL, contact_sha256 TEXT NOT NULL, preview_revision TEXT NOT NULL, contact BLOB NOT NULL, before_json TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL, created_at REAL NOT NULL, submitted_at REAL, confirmed_at REAL, packet_id INTEGER)')
            db.execute('CREATE TABLE IF NOT EXISTS imported_contacts (node_num INTEGER PRIMARY KEY, first_attempt_at REAL NOT NULL)')
            db.commit()
            yield db
        finally:
            db.close()

    def _existing_request(self, request_id):
        path = _private_path(self.base)
        if not path.exists():
            return None
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT * FROM contact_imports WHERE request_id=?', (request_id,)).fetchone()
            return dict(row) if row else None

    def _pending_for(self, receiver, number):
        path = _private_path(self.base)
        if not path.exists():
            return None
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            row = db.execute("SELECT request_id FROM contact_imports WHERE receiver_num=? AND node_num=? AND status IN ('submitted','uncertain') ORDER BY created_at DESC LIMIT 1", (receiver, number)).fetchone()
            return row[0] if row else None

    def _confirmed_for(self, receiver, number):
        path = _private_path(self.base)
        if not path.exists():
            return []
        with contextlib.closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=2)) as db:
            rows = db.execute("SELECT request_id,contact FROM contact_imports WHERE receiver_num=? AND node_num=? AND status='confirmed' ORDER BY created_at", (receiver, number)).fetchall()
        result = []
        for request_id, raw in rows:
            try:
                contact = admin_pb2.SharedContact()
                contact.ParseFromString(raw)
                if contact.node_num != number or not contact.HasField('user'):
                    raise ValueError()
            except Exception:
                raise ValueError('Confirmed contact identity records cannot be compared safely') from None
            result.append((request_id, _safe_user(contact.user)))
        return result

    def _preview(self, iface, contact):
        receiver = _receiver(iface)
        number = contact.node_num
        cached = _cache(iface, number)
        known = cached['user']
        allowed = True
        duplicate = False
        reason = ''
        pending = self._pending_for(receiver, number)
        confirmed = self._confirmed_for(receiver, number)
        conflicting = [user for _, user in confirmed if _user_bytes(user) != _user_bytes(contact.user)]
        if number == receiver:
            allowed = False
            reason = 'This link belongs to the receiver itself'
        elif conflicting:
            allowed = False
            if any(user.public_key != contact.user.public_key for user in conflicting):
                reason = 'This node has a different previously confirmed public key; the saved contact identity will be preserved'
            else:
                reason = 'This node has different previously confirmed identity details; the saved contact identity will be preserved'
        elif cached['exists']:
            if not cached['valid']:
                allowed = False
                reason = 'This node already exists but its cached identity cannot be compared safely'
            elif _user_bytes(known) == _user_bytes(contact.user):
                duplicate = True
                reason = 'This contact is already in the receiver list; no changes are needed'
            elif known.public_key != contact.user.public_key:
                allowed = False
                reason = 'This node already has a different public key; the existing contact will be preserved'
            else:
                allowed = False
                reason = 'This node already exists with different identity details; the existing contact will be preserved'
        elif pending:
            allowed = False
            reason = 'An earlier import of this node is still unconfirmed; check that action instead of submitting it again'
        elif confirmed:
            allowed = False
            reason = 'This contact was already confirmed by the receiver but is absent from its current cached list; check the existing action instead of importing it again'
        cache_marker = _user_bytes(known).hex() if known is not None else ('invalid' if cached['exists'] else 'absent')
        confirmed_marker = [(key, _user_bytes(user).hex()) for key, user in confirmed]
        revision_data = [receiver, id(iface), contact.SerializeToString(deterministic=True).hex(), cached['exists'], cache_marker, pending, confirmed_marker]
        revision = hashlib.sha256(json.dumps(revision_data, separators=(',', ':')).encode()).hexdigest()
        value = contact_preview(contact)
        value.update(receiver_id=f'!{receiver:08x}', revision=revision, allowed=allowed,
                     duplicate=duplicate, reason=reason, pending_request_id=pending, confirmed_request_id=confirmed[-1][0] if confirmed else None, status='already_present' if duplicate else 'ready' if allowed else 'blocked',
                     message=reason or 'Review this contact before importing it to the receiver.',
                     warnings=['The radio may replace an unprotected entry if its node list is full.',
                               'The import is not an RF reception and does not establish reachability.',
                               'The contact will not be marked manually verified or ignored.'])
        return value

    def preview(self, iface, url):
        with self.lock:
            return self._preview(iface, parse_contact_url(url))

    @staticmethod
    def _response(row):
        return dict(status=row['status'], message=row['message'], request_id=row['request_id'],
                    node_id=f"!{row['node_num']:08x}", receiver_id=f"!{row['receiver_num']:08x}",
                    packet_id=row.get('packet_id'), submitted_at=row.get('submitted_at'),
                    confirmed_at=row.get('confirmed_at'))

    def apply(self, iface, request):
        with self.lock:
            hold = self.base / ROLLOUT_HOLD
            if hold.exists() or hold.is_symlink():
                raise ValueError('Contact imports are temporarily unavailable while controls are being updated. Try again after the update.')
            if not isinstance(request, dict):
                raise ValueError('Invalid contact import request')
            request_id = request.get('request_id')
            if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
                raise ValueError('Missing contact import action identifier')
            contact = parse_contact_url(request.get('url'))
            receiver = _receiver(iface)
            if request.get('receiver_id') != f'!{receiver:08x}':
                raise ValueError('Receiver changed; preview this link again')
            raw = contact.SerializeToString(deterministic=True)
            digest = hashlib.sha256(raw).hexdigest()
            prior = self._existing_request(request_id)
            if prior:
                if prior['receiver_num'] != receiver or prior['node_num'] != contact.node_num or prior['contact_sha256'] != digest:
                    raise ValueError('This action identifier belongs to a different contact import')
                return self.status(iface, request_id)
            preview = self._preview(iface, contact)
            if preview['revision'] != request.get('revision'):
                raise ValueError('The receiver or contact list changed; preview this link again')
            if not preview['allowed']:
                raise ValueError(preview['reason'])
            if preview['duplicate']:
                return dict(status='already_present', message=preview['reason'], request_id=request_id,
                            node_id=preview['node_id'], receiver_id=preview['receiver_id'])
            now = time.time()
            message = 'Submission is uncertain. Check the contact list before attempting another import.'
            with self._database() as db:
                db.execute('BEGIN IMMEDIATE')
                # A separate control worker must not bypass the same-node hold.
                concurrent = db.execute("SELECT request_id FROM contact_imports WHERE receiver_num=? AND node_num=? AND status IN ('submitted','uncertain') LIMIT 1", (receiver, contact.node_num)).fetchone()
                if concurrent:
                    db.rollback()
                    raise ValueError('An earlier import of this node is still unconfirmed; check that action instead of submitting it again')
                # Confirmed identities remain protected even if the SDK cache lost
                # the node. Recheck here to cover a second worker confirming it
                # after this action's preview validation.
                confirmed = db.execute("SELECT request_id FROM contact_imports WHERE receiver_num=? AND node_num=? AND status='confirmed' LIMIT 1", (receiver, contact.node_num)).fetchone()
                if confirmed:
                    db.rollback()
                    raise ValueError('This node already has a confirmed contact import; check that action instead of importing it again')
                # Bound storage without discarding durable no-retry identifiers.
                # Reaching the limit requires deliberate operator review.
                if db.execute('SELECT count(*) FROM contact_imports').fetchone()[0] >= MAX_AUDIT:
                    db.rollback()
                    raise ValueError('Contact import audit is full; review the stored actions before importing more')
                # Reserved durably BEFORE invoking a method that might transmit to the local device.
                db.execute('INSERT INTO contact_imports VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
                           (request_id, receiver, contact.node_num, digest, preview['revision'], raw,
                            json.dumps({'exists': False}), 'uncertain', message, now, now, None, None))
                db.execute('INSERT OR IGNORE INTO imported_contacts VALUES (?,?)', (contact.node_num, now))
                db.commit()
            # Recheck the connection and absence once more after durable reservation.
            if _receiver(iface) != receiver or _cache(iface, contact.node_num)['exists']:
                with self._database() as db:
                    db.execute("UPDATE contact_imports SET status='not_sent',message=? WHERE request_id=?",
                               ('The receiver or contact list changed before submission. Preview again with a new action.', request_id))
                    db.commit()
                return self._response(self._existing_request(request_id))
            admin = admin_pb2.AdminMessage()
            admin.add_contact.CopyFrom(contact)
            try:
                packet = iface.localNode._sendAdmin(admin)
            except Exception:
                return self._response(self._existing_request(request_id))
            if packet is None:
                return self._response(self._existing_request(request_id))
            packet_id = getattr(packet, 'id', None)
            if type(packet_id) is not int:
                packet_id = None
            message = 'Contact submitted to the receiver. Its saved entry has not yet been confirmed; confirmation can follow a normal reconnection.'
            with self._database() as db:
                db.execute("UPDATE contact_imports SET status='submitted',message=?,packet_id=? WHERE request_id=?",
                           (message, packet_id, request_id))
                db.commit()
            if self.readback is not None:
                # Optional integration may read the owning connection; never open a new client.
                # A failed verification read must never cause the original add to be retried.
                try:
                    self.readback(iface, contact.node_num)
                except Exception:
                    pass
            return self.status(iface, request_id)

    def status(self, iface, request_id):
        with self.lock:
            if not isinstance(request_id, str) or not REQUEST_ID.fullmatch(request_id):
                raise ValueError('Invalid contact import action identifier')
            row = self._existing_request(request_id)
            if row is None:
                raise ValueError('Contact import action was not found')
            if _receiver(iface) != row['receiver_num']:
                raise ValueError('This import belongs to a different receiver')
            if row['status'] in ('submitted', 'uncertain'):
                contact = admin_pb2.SharedContact()
                contact.ParseFromString(row['contact'])
                cached = _cache(iface, row['node_num'])
                if cached['valid'] and cached['exists'] and _user_bytes(cached['user']) == _user_bytes(contact.user):
                    message = 'The receiver now reports this contact with the imported identity and public key. This is not evidence of an RF reception.'
                    with self._database() as db:
                        db.execute("UPDATE contact_imports SET status='confirmed',message=?,confirmed_at=? WHERE request_id=? AND status IN ('submitted','uncertain')", (message, time.time(), request_id))
                        db.commit()
                    row = self._existing_request(request_id)
            return self._response(row)
