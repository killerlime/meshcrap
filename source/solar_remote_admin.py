"""Explicit, collector-owned PKI controls for one configured remote radio.

No background requests, retries, connection ownership, or implicit channel reads.
Only redacted reports and operation audit records are durable. Full settings and
validated session keys stay in memory and expire with their interface generation.
"""
import base64
from contextlib import contextmanager
import copy
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from google.protobuf.json_format import MessageToDict, ParseDict
from meshtastic.protobuf import admin_pb2, config_pb2, module_config_pb2, portnums_pb2
from pubsub import pub

SPACING = 60
EXPIRY = 240
SESSION_TTL = 120
WAIT = 180
ACTIVE = ('reserved', 'waiting', 'submitted', 'acknowledged')
SECRET = ('key', 'password', 'psk', 'session', 'pin', 'credential', 'token', 'secret')
CONFIG_ENUM = {'device_ui': 'DEVICEUI_CONFIG', 'sessionkey': 'SESSIONKEY_CONFIG'}
MODULE_ENUM = {'external_notification': 'EXTNOTIF_CONFIG', 'store_forward': 'STOREFORWARD_CONFIG',
               'range_test': 'RANGETEST_CONFIG', 'canned_message': 'CANNEDMSG_CONFIG',
               'remote_hardware': 'REMOTEHARDWARE_CONFIG', 'neighbor_info': 'NEIGHBORINFO_CONFIG',
               'ambient_lighting': 'AMBIENTLIGHTING_CONFIG', 'detection_sensor': 'DETECTIONSENSOR_CONFIG',
               'traffic_management': 'TRAFFICMANAGEMENT_CONFIG'}
LORA_LOCKED = {'use_preset', 'modem_preset', 'bandwidth', 'spread_factor', 'coding_rate',
               'frequency_offset', 'region', 'tx_enabled', 'channel_num', 'override_frequency',
               'override_duty_cycle', 'serial_hal_only'}
OPERATIONS = {'ignore': 'set_ignored_node', 'unignore': 'remove_ignored_node',
              'favorite': 'set_favorite_node', 'unfavorite': 'remove_favorite_node',
              'remove_node': 'remove_by_nodenum', 'reboot': 'reboot_seconds'}
WARNING = ('Settings may reboot the remote radio or interrupt its connection, reporting, or power schedule. '
           'A delivery acknowledgement is not confirmation of the settings. Explicitly read this section again to verify.')


def node_num(value):
    if not isinstance(value, str) or not re.fullmatch(r'![0-9a-fA-F]{8}', value):
        raise ValueError('Use a canonical node ID')
    number = int(value[1:], 16)
    if number in (0, 0xffffffff):
        raise ValueError('A specific node is required')
    return number


def secret(name):
    return any(word in name.lower() for word in SECRET)


def revision(message):
    return hashlib.sha256(message.SerializeToString(deterministic=True)).hexdigest()


def _public_key(value):
    if isinstance(value, bytes):
        return value
    if isinstance(value, str):
        try:
            return base64.b64decode(value, validate=True)
        except (ValueError, TypeError):
            pass
    return b''


def _editable(section, path, field):
    if any(secret(part) for part in path.split('.')) or field.type == field.TYPE_BYTES:
        return False
    if section == 'owner':
        return path in ('long_name', 'short_name')
    if section.startswith('channel.') or section in ('metadata', 'config.security', 'config.sessionkey'):
        return False
    if section == 'config.lora' and path.split('.')[0] in LORA_LOCKED:
        return False
    if section == 'config.device' and path == 'is_managed':
        return False
    return section.startswith(('config.', 'module.'))


def safe_fields(message, section, prefix=''):
    values = MessageToDict(message, preserving_proto_field_name=True,
                           always_print_fields_with_no_presence=True)
    result = []
    for field in message.DESCRIPTOR.fields:
        path = prefix + field.name
        hidden = secret(field.name) or field.type == field.TYPE_BYTES
        entry = dict(name=field.name, label=field.name.replace('_', ' ').capitalize(),
                     repeated=field.is_repeated, secret=hidden,
                     editable=_editable(section, path, field) and not hidden)
        if hidden:
            entry.update(type='bytes' if field.type == field.TYPE_BYTES else 'string', value=None,
                         configured=bool(getattr(message, field.name)), editable=False)
        elif field.message_type:
            entry['type'] = 'message'
            if field.is_repeated:
                entry['items'] = [safe_fields(item, section, path + '.') for item in getattr(message, field.name)]
                entry['editable'] = False
            else:
                entry['fields'] = safe_fields(getattr(message, field.name), section, path + '.')
        else:
            entry['value'] = values.get(field.name)
            if field.enum_type:
                entry.update(type='enum', options=[item.name for item in field.enum_type.values])
            elif field.type == field.TYPE_BOOL:
                entry['type'] = 'boolean'
            elif field.type == field.TYPE_STRING:
                entry['type'] = 'string'
            else:
                entry['type'] = 'number'
        result.append(entry)
    return result


def _safe_values(fields):
    result = {}
    for field in fields:
        if field['secret']:
            continue
        if field['type'] == 'message':
            result[field['name']] = ([_safe_values(items) for items in field.get('items', [])]
                                    if field['repeated'] else _safe_values(field.get('fields', [])))
        else:
            result[field['name']] = field.get('value')
    return result


def _editable_paths(fields, prefix=''):
    result = []
    for field in fields:
        path = prefix + field['name']
        if field['type'] == 'message':
            result += _editable_paths(field.get('fields', []), path + '.')
        elif field.get('editable'):
            result.append(path)
    return result


from remote_contacts import RemoteContactSupport


class SolarRemoteAdmin(RemoteContactSupport):
    def __init__(self, get_interface, base_dir, config, log=None, clock=time.time, admission=None):
        self.get_interface = get_interface
        self.base = Path(base_dir)
        self.config = dict(config or {})
        self.target = node_num(self.config.get('target_id'))
        self.gateway = node_num(self.config.get('gateway_id'))
        pin = self.config.get('target_public_key_sha256')
        if not isinstance(pin, str) or not re.fullmatch(r'[0-9a-f]{64}', pin):
            raise ValueError('Configure the verified target public-key fingerprint before using remote controls')
        if self.target == self.gateway:
            raise ValueError('Remote target must differ from the collector radio')
        self.protected = {self.target, self.gateway} | {node_num(x) for x in self.config.get('protected_ids', [])}
        self.target_id = f'!{self.target:08x}'
        self.gateway_id = f'!{self.gateway:08x}'
        self.identity = dict(target_id=self.target_id, receiver_id=self.gateway_id, target_public_key_sha256=pin)
        self.log = log or (lambda *args: None)
        self.clock = clock
        self.admission = admission
        self.target_key = None
        self.lock = threading.RLock()
        self.interface = None
        self.cache = {}
        self.previews = {}
        self.expected = {}
        self.session = None
        self.metadata_ready = False
        self.sending = None
        self.early = []
        self.path = self.base / 'solar-control.sqlite3'
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(
                request_id TEXT PRIMARY KEY, request_hash TEXT NOT NULL, requested_at REAL NOT NULL,
                action TEXT NOT NULL, section TEXT, status TEXT NOT NULL, packet_id INTEGER, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reports(section TEXT PRIMARY KEY, observed_at REAL NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, request_id TEXT,
                                             event TEXT NOT NULL, data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1), data TEXT NOT NULL);''')
            identity = json.dumps(self.identity, sort_keys=True)
            existing = db.execute('SELECT data FROM identity WHERE singleton=1').fetchone()
            if existing is not None and existing['data'] != identity:
                raise ValueError('Saved Solar audit belongs to a different target, gateway, or key; retain it separately before changing configuration')
            if existing is None:
                if db.execute('SELECT 1 FROM jobs LIMIT 1').fetchone() or db.execute('SELECT 1 FROM reports LIMIT 1').fetchone():
                    raise ValueError('Unbound legacy Solar audit requires review before use')
                db.execute('INSERT INTO identity VALUES(1,?)', (identity,))
            db.execute("UPDATE jobs SET status='uncertain' WHERE status IN ('reserved','waiting','submitted','acknowledged')")
        self.catalog = self.section_catalog()
        pub.subscribe(self.receive, 'meshtastic.receive')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def close(self):
        pub.unsubscribe(self.receive, 'meshtastic.receive')
        with self.lock:
            self.cache.clear(); self.previews.clear(); self.session = None; self.expected.clear()

    @staticmethod
    def section_catalog():
        result = [dict(id='metadata', label='Device metadata', editable=False),
                  dict(id='owner', label='Owner', editable=True)]
        for prefix, cls in [('config', config_pb2.Config), ('module', module_config_pb2.ModuleConfig)]:
            for field in cls.DESCRIPTOR.fields:
                if prefix == 'config' and field.name == 'sessionkey':
                    continue
                result.append(dict(id=prefix + '.' + field.name,
                                   label=field.name.replace('_', ' ').capitalize(),
                                   editable=not (prefix == 'config' and field.name in ('security', 'sessionkey'))))
        result += [dict(id=f'channel.{index}', label=f'Channel {index}', editable=False) for index in range(8)]
        return result

    def _invalidate(self, iface):
        if self.interface is not iface:
            self.interface = iface
            self.cache.clear(); self.previews.clear(); self.session = None; self.metadata_ready = False
            self.expected.clear()
            with self.db() as db:
                for row in db.execute('SELECT request_id FROM jobs WHERE status IN (?,?,?,?)', ACTIVE).fetchall():
                    db.execute("UPDATE jobs SET status='uncertain' WHERE request_id=?", (row['request_id'],))
                    self._audit(db, row['request_id'], 'connection_changed', {'message': 'Old connection response cannot confirm this action'})

    def _iface(self):
        sdk_loggers = {name for name in logging.root.manager.loggerDict if name == 'meshtastic' or name.startswith('meshtastic.')}
        sdk_loggers.update(('meshtastic', 'meshtastic.mesh_interface', 'meshtastic.node',
                            'meshtastic.stream_interface', 'meshtastic.protocols'))
        if any(logging.getLogger(name).getEffectiveLevel() <= logging.DEBUG for name in sdk_loggers):
            raise ValueError('Disable Meshtastic debug logging before remote administration')
        iface = self.get_interface()
        self._invalidate(iface)
        if iface is None or not iface.isConnected.is_set():
            self._invalidate(None)
            raise ValueError('Collector connection unavailable; no action was sent')
        if getattr(iface.localNode, 'nodeNum', None) != self.gateway:
            self._invalidate(None)
            raise ValueError('Collector radio identity does not match the configured gateway')
        user = (getattr(iface, 'nodesByNum', {}) or {}).get(self.target, {}).get('user', {})
        key = _public_key(user.get('publicKey', user.get('public_key')))
        if len(key) != 32:
            self._invalidate(None)
            raise ValueError('Target public key is unavailable; verify the trusted node first')
        pin = self.config.get('target_public_key_sha256')
        if pin and hashlib.sha256(key).hexdigest() != pin:
            self._invalidate(None)
            raise ValueError('Target public key changed; verify the trusted node before sending')
        if self.target_key is not None and self.target_key != key:
            self.cache.clear(); self.previews.clear(); self.session = None; self.metadata_ready = False
            self.expected.clear()
        self.target_key = key
        return iface, key

    def _audit(self, db, request_id, event, data=None):
        db.execute('INSERT INTO audit(at,request_id,event,data) VALUES(?,?,?,?)',
                   (self.clock(), request_id, event, json.dumps(data or {}, sort_keys=True)))

    def _expire(self, db):
        for row in db.execute('SELECT * FROM jobs WHERE status IN (?,?,?,?)', ACTIVE).fetchall():
            if row['status'] == 'acknowledged' and row['action'] != 'solar_read':
                continue
            if self.clock() - row['requested_at'] >= WAIT:
                db.execute("UPDATE jobs SET status='timeout' WHERE request_id=?", (row['request_id'],))
                self._audit(db, row['request_id'], 'timeout', {'message': 'No confirmed response; no automatic retry'})

    def _job(self, row):
        if row is None:
            return None
        result = json.loads(row['data'])
        result.update(pending=row['status'] in ACTIVE and not (row['status'] == 'acknowledged' and row['action'] != 'solar_read'),
                      request_id=row['request_id'], action=row['action'], section=row['section'],
                      status=row['status'], requested_at=row['requested_at'], packet_id=row['packet_id'])
        return result

    def busy(self):
        """Passive reciprocal admission gate for other collector-owned sends."""
        state = self.state()
        return state['pending'] or state['retry_after'] > 0

    def state(self):
        with self.lock:
            try:
                self._iface(); connected = True; connection_error = None
            except ValueError as error:
                connected = False; connection_error = str(error)
            with self.db() as db:
                self._expire(db)
                jobs = [self._job(row) for row in db.execute('SELECT * FROM jobs ORDER BY requested_at DESC LIMIT 60')]
                reports = {row['section']: json.loads(row['data']) for row in db.execute('SELECT * FROM reports')}
                last = db.execute('SELECT MAX(requested_at) FROM jobs').fetchone()[0]
            for section, report in reports.items():
                item = self.cache.get(section)
                report['stale'] = not item or self.clock() - item['at'] > EXPIRY or not connected
                report['can_edit'] = bool(item and not report['stale'] and report['editable_fields'])
            return dict(configured=True, target_id=self.target_id, receiver_id=self.gateway_id,
                        target_label=self.config.get('label', 'Remote radio'),
                        receiver_label=self.config.get('gateway_label', 'Collector radio'),
                        connected=connected, connection_error=connection_error, metadata_ready=self.metadata_ready,
                        contacts=self.contact_candidates(),
                        catalog=self.catalog, reports=reports, snapshots=list(reports.values()), jobs=jobs,
                        pending=any(job['pending'] for job in jobs),
                        retry_after=max(0, math.ceil(SPACING - (self.clock() - last))) if last is not None else 0,
                        session_ready=bool(self.session and self.clock() - self.session['at'] < SESSION_TTL))

    def _read_message(self, section):
        if section not in {entry['id'] for entry in self.catalog}:
            raise ValueError('Unknown remote section')
        message = admin_pb2.AdminMessage()
        if section == 'metadata':
            message.get_device_metadata_request = True
        elif section == 'owner':
            message.get_owner_request = True
        elif section.startswith('channel.'):
            message.get_channel_request = int(section.split('.')[1]) + 1
        else:
            prefix, group = section.split('.', 1)
            name = ((CONFIG_ENUM if prefix == 'config' else MODULE_ENUM).get(group)
                    or group.upper() + '_CONFIG')
            enum = admin_pb2.AdminMessage.DESCRIPTOR.fields_by_name[
                'get_config_request' if prefix == 'config' else 'get_module_config_request'].enum_type
            if name not in enum.values_by_name:
                raise ValueError('This SDK cannot request that section')
            setattr(message, 'get_config_request' if prefix == 'config' else 'get_module_config_request',
                    enum.values_by_name[name].number)
        return message

    def _get_existing(self, request):
        request_id = request.get('request_id')
        if not isinstance(request_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{16,80}', request_id):
            raise ValueError('A unique request ID is required')
        signature = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
        with self.db() as db:
            row = db.execute('SELECT * FROM jobs WHERE request_id=?', (request_id,)).fetchone()
            if row:
                if row['request_hash'] != signature:
                    raise ValueError('Request ID already belongs to a different action')
                return self._job(row), signature
        return None, signature

    def _reserve(self, request, signature, section, data):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            self._expire(db)
            if db.execute("SELECT 1 FROM jobs WHERE status IN (?,?,?,?) AND NOT(status='acknowledged' AND action!='solar_read') LIMIT 1", ACTIVE).fetchone():
                raise ValueError('Wait for the pending remote request to finish')
            last = db.execute('SELECT MAX(requested_at) FROM jobs').fetchone()[0]
            if last is not None and self.clock() - last < SPACING:
                raise ValueError(f'Wait {math.ceil(SPACING - (self.clock() - last))} seconds before another remote request')
            db.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?,?,?)',
                       (request['request_id'], signature, self.clock(), request['action'], section,
                        'reserved', None, json.dumps(data, sort_keys=True)))
            self._audit(db, request['request_id'], 'reserved', data)

    def _session_key(self):
        if not self.session or self.clock() - self.session['at'] >= SESSION_TTL:
            raise ValueError('Read a section again to obtain a fresh remote session before writing')
        return self.session['key']

    def _send(self, request, signature, section, message, data, iface, key):
        if self.admission:
            self.admission()
        data = dict(data, **self.identity)
        self._reserve(request, signature, section, data)
        self.sending = request['request_id']; self.early = []
        try:
            checked_iface, checked_key = self._iface()
            if checked_iface is not iface or checked_key != key:
                raise ValueError('Connection or target identity changed before transmission')
            if self.admission:
                self.admission()
            if request['action'] != 'solar_read' and message.session_passkey != self._session_key():
                raise ValueError('Remote session changed before transmission')
            # Serialized bytes also avoid the SDK protobuf repr; the admission guard
            # blocks SDK DEBUG because other send/receive logs can expose payloads.
            packet = iface.sendData(message.SerializeToString(), destinationId=self.target_id,
                                    portNum=portnums_pb2.PortNum.ADMIN_APP, wantAck=True,
                                    wantResponse=request['action'] == 'solar_read', channelIndex=0,
                                    hopLimit=min(7, max(0, int(self.config.get('hop_limit', 7)))), pkiEncrypted=True,
                                    publicKey=key)
            status = 'waiting' if request['action'] == 'solar_read' else 'submitted'
            with self.db() as db:
                db.execute('UPDATE jobs SET status=?,packet_id=? WHERE request_id=?',
                           (status, packet.id, request['request_id']))
                self._audit(db, request['request_id'], 'sent', {'packet_id': packet.id})
            self.log('SOLAR_ADMIN_SENT', f"action={request['action']}; packet={packet.id}")
        except Exception:
            with self.db() as db:
                db.execute("UPDATE jobs SET status='uncertain' WHERE request_id=?", (request['request_id'],))
                self._audit(db, request['request_id'], 'uncertain', {'message': 'Send outcome unknown; no automatic retry'})
        finally:
            self.sending = None
            buffered, self.early = self.early, []
            for packet, source in buffered:
                self.receive(packet, source)
        with self.db() as db:
            return self._job(db.execute('SELECT * FROM jobs WHERE request_id=?', (request['request_id'],)).fetchone())

    def _patch(self, message, changes, section, prefix=''):
        if not isinstance(changes, dict) or not changes or len(changes) > 80:
            raise ValueError('Provide the changed settings as an object')
        for name, value in changes.items():
            field = message.DESCRIPTOR.fields_by_name.get(name)
            path = prefix + name
            if field is None or not _editable(section, path, field):
                raise ValueError(f'This field is read-only: {path}')
            if field.message_type:
                if field.is_repeated:
                    raise ValueError('Repeated message settings are read-only')
                self._patch(getattr(message, name), value, section, path + '.')
                continue
            if value is None or isinstance(value, dict):
                raise ValueError('A setting value is required')
            if field.is_repeated and (not isinstance(value, list) or len(value) > 100):
                raise ValueError('Provide a bounded list')
            values = value if field.is_repeated else [value]
            for item in values:
                if field.type == field.TYPE_BOOL and type(item) is not bool:
                    raise ValueError('Expected true or false')
                if field.type == field.TYPE_STRING and (not isinstance(item, str) or len(item.encode()) > 512):
                    raise ValueError('Invalid text setting')
                if field.type not in (field.TYPE_BOOL, field.TYPE_STRING, field.TYPE_BYTES) and not field.enum_type:
                    if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
                        raise ValueError('Expected a finite number')
                if field.enum_type and (not isinstance(item, str) or item not in field.enum_type.values_by_name):
                    raise ValueError('Select a known enum value')
            if section == 'owner':
                limit = 39 if name == 'long_name' else 4
                if not value.strip() or len(value.encode()) > limit:
                    raise ValueError(f'{name} must contain 1–{limit} UTF-8 bytes')
            if section == 'config.lora' and name == 'hop_limit' and (type(value) is not int or not 0 <= value <= 7):
                raise ValueError('Hop limit must be an integer from 0 to 7')
            if section == 'config.lora' and name == 'tx_power' and (type(value) is not int or not -20 <= value <= 30):
                raise ValueError('Transmit power must be an integer from -20 to 30 dBm; radio and regional limits still apply')
            if section == 'config.lora' and name == 'ignore_incoming':
                if any(type(item) is not int or item in self.protected or item in (0, 0xffffffff) for item in value):
                    raise ValueError('Cannot ignore the remote radio, collector, or another protected controller')
            try:
                ParseDict({name: value}, message, ignore_unknown_fields=False)
            except Exception as error:
                raise ValueError(f'Invalid setting: {path}') from error

    def preview(self, request):
        self._iface()
        section = request.get('section')
        item = self.cache.get(section)
        if not item or self.clock() - item['at'] >= EXPIRY:
            raise ValueError('Read this section again before preparing changes')
        if request.get('revision') != item['revision']:
            raise ValueError('Settings changed; refresh and review again')
        self._session_key()
        updated = copy.deepcopy(item['message'])
        self._patch(updated, request.get('changes'), section)
        before = _safe_values(safe_fields(item['message'], section))
        after = _safe_values(safe_fields(updated, section))
        differences = []
        def diff(left, right, prefix=''):
            for name in sorted(set(left) | set(right)):
                a, b = left.get(name), right.get(name)
                if isinstance(a, dict) and isinstance(b, dict):
                    diff(a, b, prefix + name + '.')
                elif a != b:
                    differences.append(dict(field=prefix + name, before=a, after=b))
        diff(before, after)
        if not differences:
            raise ValueError('No settings changed')
        key = uuid.uuid4().hex
        self.previews = {k: v for k, v in self.previews.items() if self.clock() < v['expires_at']}
        if len(self.previews) >= 40:
            raise ValueError('Too many outstanding previews; wait for old previews to expire')
        result = dict(preview_id=key, section=section, changes=differences, warning=WARNING,
                      expires_at=min(item['at'] + EXPIRY, self.session['at'] + SESSION_TTL))
        self.previews[key] = dict(result, message=updated, revision=item['revision'], consumed=False)
        return result

    def dispatch(self, request):
        if not isinstance(request, dict):
            raise ValueError('Invalid remote request')
        action = request.get('action')
        with self.lock:
            if action in ('solar_state', 'solar_report'):
                return self.state()
            if action == 'solar_contact_preview':
                return self.preview_contact(request)
            if action == 'solar_preview':
                return self.preview(request)
            if action not in ('solar_read', 'solar_apply', 'solar_operation'):
                raise ValueError('Unsupported remote action')
            existing, signature = self._get_existing(request)
            if existing:
                return existing
            iface, key = self._iface()
            if action == 'solar_apply':
                contact_preview = self.previews.get(request.get('preview_id'))
                if contact_preview and contact_preview.get('kind') == 'contact':
                    return self.apply_contact(request, signature, iface, key, contact_preview)
            if action == 'solar_read':
                section = request.get('section')
                if section != 'metadata' and not self.metadata_ready:
                    raise ValueError('Read device metadata first on this connection')
                message = self._read_message(section)
                data = dict(message='Read requested; awaiting a correlated response')
            elif action == 'solar_apply':
                preview = self.previews.get(request.get('preview_id'))
                if not preview or preview['consumed'] or self.clock() >= preview['expires_at']:
                    raise ValueError('Preview expired or was used; read and preview again')
                section = preview['section']
                item = self.cache.get(section)
                if not item or item['revision'] != preview['revision']:
                    raise ValueError('Settings changed after preview; read and review again')
                message = admin_pb2.AdminMessage()
                if section == 'owner':
                    message.set_owner.CopyFrom(preview['message'])
                else:
                    prefix, group = section.split('.', 1)
                    parent = message.set_config if prefix == 'config' else message.set_module_config
                    getattr(parent, group).CopyFrom(preview['message'])
                message.session_passkey = self._session_key()
                data = dict(message='Submitted once; explicitly read this section again to verify',
                            changes=preview['changes'], preview_id=preview['preview_id'])
            else:
                if not self.metadata_ready:
                    raise ValueError('Read device metadata first on this connection')
                operation = request.get('operation')
                if operation not in OPERATIONS:
                    raise ValueError('Unsupported remote operation')
                message = admin_pb2.AdminMessage()
                if operation == 'reboot':
                    if request.get('node_id') not in (None, ''):
                        raise ValueError('Reboot operates only on the configured remote radio')
                    value = 5
                else:
                    value = node_num(request.get('node_id'))
                    if value in self.protected:
                        raise ValueError('Cannot modify a protected controller or the remote radio itself')
                setattr(message, OPERATIONS[operation], value)
                message.session_passkey = self._session_key()
                section = None
                data = dict(operation=operation, node_id=request.get('node_id'),
                            message='Submitted once. ACK confirms delivery only; a missing node may be a no-op.')
            result = self._send(request, signature, section, message, data, iface, key)
            if action == 'solar_apply' and result['status'] not in ('reserved',):
                preview['consumed'] = True
                self.expected[section] = dict(request_id=request['request_id'], message=copy.deepcopy(preview['message']))
            return result

    def receive(self, packet, interface):
        if not isinstance(packet, dict):
            return
        envelope = packet.get('decoded') or {}
        if not isinstance(envelope, dict) or envelope.get('portnum') not in ('ADMIN_APP', 'ROUTING_APP'):
            return
        if packet.get('from') not in (self.target, self.gateway) or not envelope.get('requestId'):
            return
        with self.lock:
            if interface is not self.interface or interface is not self.get_interface():
                return
            if self.sending:
                if len(self.early) < 8:
                    self.early.append((copy.deepcopy(packet), interface))
                return
            try:
                iface, key = self._iface()
                decoded = packet.get('decoded') or {}
                request_id = decoded.get('requestId')
                if type(request_id) is not int or not request_id:
                    return
                with self.db() as db:
                    self._expire(db)
                    row = db.execute('SELECT * FROM jobs WHERE packet_id=? ORDER BY requested_at DESC LIMIT 1', (request_id,)).fetchone()
                    if not row or row['status'] not in ACTIVE:
                        return
                    if packet.get('to') != self.gateway or packet.get('viaMqtt'):
                        return
                    if decoded.get('portnum') == 'ROUTING_APP' and packet.get('from') == self.gateway:
                        # A local routing failure is useful evidence, but a gateway
                        # implicit ACK never proves that the remote node received it.
                        reason = (decoded.get('routing') or {}).get('errorReason', 'NONE')
                        if packet.get('transportMechanism') in (None, 0, 'TRANSPORT_INTERNAL', 'TRANSPORT_API') and reason not in ('NONE', 0, None):
                            self._audit(db, row['request_id'], 'local_routing_rejected', {'reason': str(reason)[:80]})
                            db.execute("UPDATE jobs SET status='rejected' WHERE request_id=?", (row['request_id'],))
                        return
                    if packet.get('transportMechanism') != 'TRANSPORT_LORA':
                        return
                    if decoded.get('portnum') == 'ROUTING_APP':
                        if packet.get('from') not in (self.target, self.gateway):
                            return
                        routing = decoded.get('routing') or {}
                        reason = routing.get('errorReason', 'NONE')
                        if reason not in ('NONE', 0):
                            self._audit(db, row['request_id'], 'routing_rejected', {'reason': str(reason)[:80]})
                            db.execute("UPDATE jobs SET status='rejected' WHERE request_id=?", (row['request_id'],))
                        else:
                            db.execute("UPDATE jobs SET status='acknowledged' WHERE request_id=?", (row['request_id'],))
                        return
                    if row['action'] != 'solar_read' or decoded.get('portnum') != 'ADMIN_APP':
                        return
                    if packet.get('from') != self.target or packet.get('pkiEncrypted') is not True:
                        return
                    packet_key = _public_key(packet.get('publicKey'))
                    if len(packet_key) != 32 or packet_key != key:
                        return
                    rx = packet.get('rxTime')
                    if not isinstance(rx, (int, float)) or not row['requested_at'] - 5 <= rx <= self.clock() + 120:
                        return
                    payload = decoded.get('payload')
                    if not isinstance(payload, bytes):
                        return
                    response = admin_pb2.AdminMessage()
                    response.ParseFromString(payload)
                    section = row['section']
                    variant = response.WhichOneof('payload_variant')
                    if section == 'metadata' and variant == 'get_device_metadata_response':
                        value = response.get_device_metadata_response
                        if not value.firmware_version:
                            return
                    elif section == 'owner' and variant == 'get_owner_response':
                        value = response.get_owner_response
                    elif section.startswith('channel.') and variant == 'get_channel_response':
                        value = response.get_channel_response
                        if value.index != int(section.split('.')[1]):
                            return
                    elif section.startswith('config.') and variant == 'get_config_response':
                        group = section.split('.')[1]
                        if not response.get_config_response.HasField(group):
                            return
                        value = getattr(response.get_config_response, group)
                    elif section.startswith('module.') and variant == 'get_module_config_response':
                        group = section.split('.')[1]
                        if not response.get_module_config_response.HasField(group):
                            return
                        value = getattr(response.get_module_config_response, group)
                    else:
                        return
                    if len(response.session_passkey) == 8 and self.clock() - row['requested_at'] < SESSION_TTL:
                        self.session = dict(key=bytes(response.session_passkey), at=row['requested_at'])
                    else:
                        self.session = None
                    fields = safe_fields(value, section)
                    report = dict(section=section, observed_at=self.clock(), revision=revision(value), fields=fields,
                                  values=_safe_values(fields), editable_fields=_editable_paths(fields),
                                  source='PKI_ADMIN_RESPONSE', request_id=row['request_id'],
                                  admin_access_confirmed=bool(self.session), **self.identity)
                    self.cache[section] = dict(message=copy.deepcopy(value), at=self.clock(), revision=report['revision'])
                    if section == 'metadata':
                        self.metadata_ready = True
                    expected = self.expected.pop(section, None)
                    if expected:
                        matched = value == expected['message']
                        report['verification'] = dict(request_id=expected['request_id'], matched=matched)
                        db.execute('UPDATE jobs SET status=? WHERE request_id=?',
                                   ('verified' if matched else 'mismatch', expected['request_id']))
                        self._audit(db, expected['request_id'], 'readback', {'matched': matched})
                    db.execute('INSERT OR REPLACE INTO reports VALUES(?,?,?)',
                               (section, self.clock(), json.dumps(report, sort_keys=True)))
                    db.execute("UPDATE jobs SET status='response' WHERE request_id=?", (row['request_id'],))
                    self._audit(db, row['request_id'], 'response', {'section': section, 'revision': report['revision']})
            except Exception:
                # Malformed or unmatched packets never change a job into success.
                return
