"""Locally selected, key-pinned remote-admin targets on one collector owner.

Discovery is passive. A name match is not evidence of administrative access.
Only explicit selection registers a new cached key; keys are never repinned.
Each target owns a separate engine, session, preview cache, and audit database.
"""
from contextlib import contextmanager
import hashlib
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time

from solar_remote_admin import SolarRemoteAdmin, SPACING, WAIT, ACTIVE, node_num, _public_key

RF_ACTIONS = {'solar_read', 'solar_apply', 'solar_operation'}
PASSIVE_ACTIONS = {'solar_state', 'solar_report'}


def signature(request):
    # Target binding is a separate mandatory column. The normalized body matches
    # pre-fleet engine idempotency records, which had no target_id in requests.
    body = {key: value for key, value in request.items() if key != 'target_id'}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def pending_job(job, now):
    if now - job['requested_at'] >= WAIT:
        return False
    return job['status'] in ACTIVE and not (job['status'] == 'acknowledged' and job['action'] != 'solar_read')


class RemoteAdminFleet:
    def __init__(self, get_interface, base_dir, config, log=None, clock=time.time, admission=None):
        self.get_interface = get_interface
        self.base = Path(base_dir)
        self.config = dict(config or {})
        self.log = log
        self.clock = clock
        self.admission = admission
        self.gateway = node_num(self.config.get('gateway_id'))
        self.gateway_id = f'!{self.gateway:08x}'
        # Old configurations can identify the original audit location, but no
        # radio is preferred or used as an implicit request target.
        legacy_target = (f"!{node_num(self.config['target_id']):08x}"
                         if self.config.get('target_id') is not None else None)
        if legacy_target == self.gateway_id:
            raise ValueError('Remote target must differ from the gateway')
        self.prefix = self.config.get('candidate_name_prefix')
        if not isinstance(self.prefix, str) or not self.prefix.strip() or len(self.prefix) > 40:
            raise ValueError('Configure an explicit remote-admin candidate name prefix')
        self.prefix = self.prefix.strip()
        legacy_pin = self.config.get('target_public_key_sha256')
        if legacy_target and (not isinstance(legacy_pin, str) or not re.fullmatch('[0-9a-f]{64}', legacy_pin)):
            raise ValueError('Existing target requires its verified key fingerprint')
        self.limit = int(self.config.get('max_selected_instances', 100))
        if not 1 <= self.limit <= 100:
            raise ValueError('Selected-instance limit must be between 1 and 100')
        self.lock = threading.RLock()
        self.instances = {}
        self.current_send = None
        self.path = self.base / 'remote-admin-registry.sqlite3'
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        self._regular(self.path)
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS fleet_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1), gateway_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS targets(target_id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, label TEXT NOT NULL,
                    pinned_at REAL NOT NULL, provenance TEXT NOT NULL, legacy INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS requests(request_id TEXT PRIMARY KEY, target_id TEXT NOT NULL, signature TEXT NOT NULL,
                    requested_at REAL NOT NULL, sent_possible INTEGER NOT NULL, pending_until REAL NOT NULL,
                    result TEXT, error TEXT);
                CREATE TABLE IF NOT EXISTS selection_audit(id INTEGER PRIMARY KEY, at REAL NOT NULL, target_id TEXT NOT NULL,
                    event TEXT NOT NULL, details TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS requests_sent_at ON requests(sent_possible,requested_at);
                CREATE INDEX IF NOT EXISTS requests_pending ON requests(sent_possible,pending_until);''')
            row = db.execute('SELECT gateway_id FROM fleet_identity WHERE singleton=1').fetchone()
            if row is not None and row['gateway_id'] != self.gateway_id:
                raise ValueError('Fleet registry belongs to another gateway; retain its audit separately')
            db.execute('INSERT OR IGNORE INTO fleet_identity VALUES(1,?)', (self.gateway_id,))
            if legacy_target:
                row = db.execute('SELECT * FROM targets WHERE target_id=?', (legacy_target,)).fetchone()
                if row is not None and (row['fingerprint'] != legacy_pin or not row['legacy']):
                    raise ValueError('Existing registration conflicts with the configured key or original audit location')
                if row is None:
                    provenance = dict(source='EXPLICIT_CONFIG_PIN', registered_at=self.clock())
                    db.execute('INSERT INTO targets VALUES(?,?,?,?,?,1)',
                               (legacy_target, legacy_pin, str(self.config.get('label', 'Remote radio')),
                                self.clock(), json.dumps(provenance, sort_keys=True)))
        # Read and import old request identities before any candidate can transmit.
        # This never initializes, moves, renames, or modifies the original database.
        for registration in self._registrations().values():
            snapshot = self._snapshot(registration)
            with self.db() as db:
                for job in snapshot['jobs']:
                    row = db.execute('SELECT target_id,signature FROM requests WHERE request_id=?', (job['request_id'],)).fetchone()
                    if row is not None and (row['target_id'] != registration['target_id'] or row['signature'] != job['request_hash']):
                        raise ValueError('Conflicting historical remote request identity requires review')
                    if row is None:
                        deadline = job['requested_at'] + WAIT if pending_job(job, self.clock()) or job['status'] == 'uncertain' else 0
                        db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,?,NULL)',
                                   (job['request_id'], registration['target_id'], job['request_hash'], job['requested_at'],
                                    1, deadline, json.dumps(self._public_job(job, registration['target_id']))))

    @staticmethod
    def _regular(path):
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink() or info.st_nlink != 1:
            raise ValueError('Remote-admin audit must be a regular private file with one link')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def _registrations(self):
        with self.db() as db:
            return {row['target_id']: dict(row) for row in db.execute('SELECT * FROM targets')}

    def _target_base(self, registration, create=False):
        if registration['legacy']:
            return self.base
        # A canonical numeric ID is the only path component supplied by callers.
        target = f"{node_num(registration['target_id']):08x}"
        path = self.base / 'remote-admin' / target
        for parent in (self.base / 'remote-admin', path):
            if parent.exists() or parent.is_symlink():
                if parent.is_symlink() or not parent.is_dir():
                    raise ValueError('Remote-admin directory is not a normal private directory')
            elif create:
                parent.mkdir(mode=0o700)
        if path.resolve().parent.parent != self.base.resolve():
            raise ValueError('Remote-admin audit path is outside its configured base')
        return path

    def _snapshot(self, registration, jobs_limit=None, request_ids=None, include_reports=True, include_jobs=True):
        path = self._target_base(registration) / 'solar-control.sqlite3'
        if not path.exists():
            return dict(jobs=[], reports={})
        self._regular(path)
        db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            row = db.execute('SELECT data FROM identity WHERE singleton=1').fetchone()
            expected = dict(target_id=registration['target_id'], receiver_id=self.gateway_id,
                            target_public_key_sha256=registration['fingerprint'])
            if row is None or json.loads(row['data']) != expected:
                raise ValueError('Remote audit identity does not match its pinned target and gateway')
            jobs = []
            if include_jobs:
                sql = 'SELECT * FROM jobs'
                args = []
                if request_ids is not None:
                    sql += ' WHERE request_id IN (' + ','.join('?' for _ in request_ids) + ')'
                    args += request_ids
                sql += ' ORDER BY requested_at DESC'
                if jobs_limit is not None:
                    sql += ' LIMIT ?'; args.append(jobs_limit)
                jobs = [dict(row) for row in db.execute(sql, args)]
            reports = ({row['section']: json.loads(row['data']) for row in db.execute('SELECT * FROM reports')}
                       if include_reports else {})
            return dict(jobs=jobs, reports=reports)
        finally:
            db.close()

    def _cache(self):
        iface = self.get_interface()
        if iface is None or not iface.isConnected.is_set() or getattr(iface.localNode, 'nodeNum', None) != self.gateway:
            return {}, False
        result = {}
        for number, node in list((getattr(iface, 'nodesByNum', {}) or {}).items()):
            if type(number) is not int or not 0 < number < 0xffffffff or number == self.gateway or not isinstance(node, dict):
                continue
            user = node.get('user')
            if not isinstance(user, dict):
                continue
            target_id = f'!{number:08x}'
            supplied = user.get('id')
            if supplied is not None and (not isinstance(supplied, str) or supplied.lower() != target_id):
                continue
            label = user.get('longName', user.get('long_name', ''))
            label = label.strip() if isinstance(label, str) else ''
            folded = label.casefold()
            prefix = self.prefix.casefold()
            tail = folded[len(prefix):] if folded.startswith(prefix) else None
            matches = tail is not None and (not tail or tail[0].isspace() or tail[0] in '-_')
            key = _public_key(user.get('publicKey', user.get('public_key')))
            fingerprint = hashlib.sha256(key).hexdigest() if len(key) == 32 else None
            last_heard = node.get('lastHeard', node.get('last_heard'))
            if not isinstance(last_heard, (int, float)) or isinstance(last_heard, bool):
                last_heard = None
            result[target_id] = dict(target_id=target_id, label=label or target_id,
                                     short_name=user.get('shortName', user.get('short_name', '')),
                                     name_matches_prefix=matches, cached_key_fingerprint=fingerprint,
                                     last_heard=last_heard)
        return result, True

    def _target(self, target_id, registrations=None, cache=None):
        target_id = f'!{node_num(target_id):08x}'
        registrations = self._registrations() if registrations is None else registrations
        cache = self._cache()[0] if cache is None else cache
        saved = registrations.get(target_id)
        current = cache.get(target_id)
        if saved is None and (current is None or not current['name_matches_prefix'] or not current['cached_key_fingerprint']):
            raise ValueError('Choose a matching named candidate with a cached public key')
        fingerprint = saved['fingerprint'] if saved else current['cached_key_fingerprint']
        if not current or not current['cached_key_fingerprint']:
            key_status, eligible, reason = 'unavailable', False, 'Current identity or public key is unavailable; saved reports remain available'
        elif saved and fingerprint != current['cached_key_fingerprint']:
            key_status, eligible, reason = 'changed', False, 'Cached public key changed; automatic repinning is disabled'
        else:
            key_status, eligible, reason = ('pinned' if saved else 'unregistered'), True, None
        return dict(target_id=target_id, label=(current or {}).get('label', saved['label'] if saved else target_id),
                    short_name=(current or {}).get('short_name', ''), key_fingerprint=fingerprint,
                    cached_key_fingerprint=(current or {}).get('cached_key_fingerprint'), key_status=key_status,
                    eligible=eligible, eligibility_reason=reason, registration_status='registered' if saved else 'unregistered',
                    selected=bool(saved), default=False,
                    name_matches_prefix=(current or {}).get('name_matches_prefix', False),
                    last_heard=(current or {}).get('last_heard'),
                    admin_access='undetermined')

    def targets(self):
        with self.lock:
            saved = self._registrations()
            cache, connected = self._cache()
            ids = set(saved) | {key for key, row in cache.items() if row['name_matches_prefix'] and row['cached_key_fingerprint']}
            result = []
            for target_id in sorted(ids):
                entry = self._target(target_id, saved, cache)
                if target_id in saved:
                    reports = self._snapshot(saved[target_id], include_jobs=False)['reports']
                    if any(report.get('admin_access_confirmed') for report in reports.values()):
                        entry['admin_access'] = 'previously_confirmed'
                result.append(entry)
            return dict(configured=True, targets=result, default_target_id=None, gateway_id=self.gateway_id,
                        gateway_label=self.config.get('gateway_label', 'Collector radio'), connected=connected,
                        candidate_name_prefix=self.prefix,
                        warning='A matching name and cached key do not prove remote administrative access.')

    def _engine(self, registration):
        target_id = registration['target_id']
        if target_id in self.instances:
            return self.instances[target_id]
        if len(self.instances) >= self.limit:
            raise ValueError('Selected radio limit reached; current sessions are preserved')
        config = dict(self.config, target_id=target_id, target_public_key_sha256=registration['fingerprint'], label=registration['label'])
        engine = SolarRemoteAdmin(self.get_interface, self._target_base(registration, create=True), config,
                                  log=self.log, clock=self.clock, admission=lambda: self._engine_admission(target_id))
        self.instances[target_id] = engine
        return engine

    def _public_job(self, row, target_id):
        data = json.loads(row['data'])
        data.update(target_id=target_id, request_id=row['request_id'], action=row['action'], section=row['section'],
                    requested_at=row['requested_at'], status=row['status'], packet_id=row['packet_id'],
                    pending=pending_job(row, self.clock()))
        if row['status'] in ACTIVE and not (row['status'] == 'acknowledged' and row['action'] != 'solar_read') and self.clock() - row['requested_at'] >= WAIT:
            data['status'] = 'timeout'
        return data

    def _refresh(self, request_id=None):
        """Reconcile durable per-target outcomes without constructing any engine."""
        registrations = self._registrations()
        with self.db() as db:
            rows = [dict(row) for row in db.execute('SELECT * FROM requests WHERE sent_possible=1 AND (pending_until>? OR result IS NULL OR request_id=?)', (self.clock(), request_id))]
        snapshots = {}
        for row in rows:
            if row['target_id'] not in snapshots:
                ids = [item['request_id'] for item in rows if item['target_id'] == row['target_id']]
                snapshots[row['target_id']] = {job['request_id']: job for job in self._snapshot(registrations[row['target_id']], request_ids=ids, include_reports=False)['jobs']}
            job = snapshots[row['target_id']].get(row['request_id'])
            deadline = row['pending_until']
            result = row['result']
            if job:
                if job['request_hash'] != row['signature']:
                    raise ValueError('Remote request ledger differs from its target audit')
                data = self._public_job(job, row['target_id'])
                result = json.dumps(data, sort_keys=True)
                if pending_job(job, self.clock()) or job['status'] == 'uncertain':
                    deadline = job['requested_at'] + WAIT
                else:
                    deadline = 0
            with self.db() as db:
                db.execute('UPDATE requests SET pending_until=?,result=? WHERE request_id=?', (deadline, result, row['request_id']))

    def _global_status(self, exclude=None):
        self._refresh()
        with self.db() as db:
            condition = 'sent_possible=1 AND (? IS NULL OR request_id!=?)'
            last = db.execute('SELECT MAX(requested_at) FROM requests WHERE ' + condition, (exclude, exclude)).fetchone()[0]
            pending = db.execute('SELECT target_id FROM requests WHERE ' + condition + ' AND pending_until>? ORDER BY requested_at LIMIT 1',
                                 (exclude, exclude, self.clock())).fetchone()
        return dict(pending=bool(pending), global_pending=bool(pending),
                    global_pending_target_id=pending['target_id'] if pending else None,
                    retry_after=max(0, math.ceil(SPACING - (self.clock() - last))) if last is not None else 0)

    def _gate(self, exclude=None):
        status = self._global_status(exclude)
        if status['pending']:
            raise ValueError('Wait for the pending remote request on another selected radio to finish')
        if status['retry_after']:
            raise ValueError(f"Wait {status['retry_after']} seconds before another remote request")
        if self.admission:
            self.admission()

    def _engine_admission(self, target_id):
        token = self.current_send
        if not token or token['target_id'] != target_id or token['thread'] != threading.get_ident():
            raise ValueError('Remote sends must go through the fleet coordinator')
        current = self._target(target_id)
        if not current['eligible'] or not current['selected']:
            raise ValueError(current['eligibility_reason'] or 'Select the target first')
        self._gate(exclude=token['request_id'])

    def busy(self):
        with self.lock:
            state = self._global_status()
            return state['pending'] or state['retry_after'] > 0

    def state(self, target_id):
        with self.lock:
            current = self._target(target_id)
            target_id = current['target_id']
            saved = self._registrations().get(target_id)
            if target_id in self.instances:
                result = self.instances[target_id].state()
            else:
                snapshot = self._snapshot(saved, jobs_limit=60) if saved else dict(jobs=[], reports={})
                reports = snapshot['reports']
                for report in reports.values():
                    report['stale'] = True; report['can_edit'] = False
                result = dict(configured=True, target_id=target_id, receiver_id=self.gateway_id,
                              target_label=current['label'], receiver_label=self.config.get('gateway_label', 'Collector radio'),
                              connected=current['eligible'], metadata_ready=False, session_ready=False,
                              reports=reports, snapshots=list(reports.values()), catalog=SolarRemoteAdmin.section_catalog(),
                              jobs=[self._public_job(job, target_id) for job in snapshot['jobs'][:60]])
            result.update(self._global_status())
            result.update(selected=bool(saved), eligible=current['eligible'], key_status=current['key_status'],
                          key_fingerprint=current['key_fingerprint'], name_matches_prefix=current['name_matches_prefix'],
                          target_label=current['label'], target_id=target_id)
            if not current['eligible']:
                result['connected'] = False
                result['connection_error'] = current['eligibility_reason']
                result['session_ready'] = False
                for report in result['reports'].values():
                    report['stale'] = True; report['can_edit'] = False
            result['admin_access'] = ('previously_confirmed' if any(report.get('admin_access_confirmed') for report in result['reports'].values()) else 'undetermined')
            if not saved:
                result['connection_error'] = 'Select this radio to pin the displayed cached public key before requesting data'
            return result

    def select(self, request):
        target_id = f"!{node_num(request.get('target_id')):08x}"
        fingerprint = request.get('key_fingerprint')
        if not isinstance(fingerprint, str) or not re.fullmatch('[0-9a-f]{64}', fingerprint):
            raise ValueError('Select the displayed key fingerprint')
        current = self._target(target_id)
        registrations = self._registrations()
        registration = registrations.get(target_id)
        if fingerprint != current['key_fingerprint']:
            raise ValueError('Candidate key changed since listing; refresh before selecting')
        if registration is None:
            if not current['eligible'] or not current['name_matches_prefix']:
                raise ValueError('Only matching named candidates with a cached public key can be registered')
            # Re-read the owner cache immediately before freezing the displayed pin.
            current = self._target(target_id)
            if fingerprint != current['cached_key_fingerprint']:
                raise ValueError('Candidate key changed before selection')
            provenance = dict(source='COLLECTOR_NODE_CACHE', selected_at=self.clock(),
                              gateway_id=self.gateway_id, cached_last_heard=current['last_heard'],
                              observed_label=current['label'], administrative_access='undetermined')
            with self.db() as db:
                db.execute('INSERT INTO targets VALUES(?,?,?,?,?,0)',
                           (target_id, fingerprint, current['label'], self.clock(), json.dumps(provenance, sort_keys=True)))
                db.execute('INSERT INTO selection_audit(at,target_id,event,details) VALUES(?,?,?,?)',
                           (self.clock(), target_id, 'cached_key_selected', json.dumps(provenance, sort_keys=True)))
            registration = self._registrations()[target_id]
        if current['eligible']:
            self._engine(registration)
        return self.state(target_id)

    def dispatch(self, request):
        if not isinstance(request, dict):
            raise ValueError('Invalid remote request')
        action = request.get('action')
        with self.lock:
            if action == 'solar_targets':
                return self.targets()
            if action == 'solar_select':
                return self.select(request)
            target_id = request.get('target_id')
            if target_id is None:
                raise ValueError('A target ID is required')
            target_id = f'!{node_num(target_id):08x}'
            if action in PASSIVE_ACTIONS:
                return self.state(target_id)
            if action not in RF_ACTIONS | {'solar_preview', 'solar_contact_preview'}:
                raise ValueError('Unsupported remote-admin action')
            registrations = self._registrations()
            registration = registrations.get(target_id)
            if registration is None:
                raise ValueError('Explicitly select and pin this radio first')
            current = self._target(target_id, registrations)
            if not current['eligible']:
                raise ValueError(current['eligibility_reason'])
            if action in ('solar_preview', 'solar_contact_preview'):
                if target_id not in self.instances:
                    raise ValueError('Read this target section before preparing a preview')
                result = self.instances[target_id].dispatch({key: value for key, value in request.items() if key != 'target_id'})
                return dict(result, target_id=target_id)
            request_id = request.get('request_id')
            if not isinstance(request_id, str) or not re.fullmatch('[A-Za-z0-9_-]{16,80}', request_id):
                raise ValueError('A unique request ID is required')
            digest = signature(request)
            self._refresh(request_id)
            with self.db() as db:
                old = db.execute('SELECT * FROM requests WHERE request_id=?', (request_id,)).fetchone()
            if old is not None:
                if old['target_id'] != target_id or old['signature'] != digest:
                    raise ValueError('Request ID already belongs to a different target or action')
                if old['error']:
                    raise ValueError(old['error'])
                if old['result']:
                    return dict(json.loads(old['result']), target_id=target_id)
                return dict(target_id=target_id, request_id=request_id, status='uncertain',
                            message='This action was already reserved; no automatic retry')
            self._gate()
            engine = self._engine(registration)
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,NULL,NULL)',
                           (request_id, target_id, digest, self.clock(), 1, self.clock() + WAIT))
            self.current_send = dict(target_id=target_id, request_id=request_id, thread=threading.get_ident())
            try:
                result = engine.dispatch({key: value for key, value in request.items() if key != 'target_id'})
                result = dict(result, target_id=target_id)
                with self.db() as db:
                    db.execute('UPDATE requests SET result=? WHERE request_id=?', (json.dumps(result, sort_keys=True), request_id))
                self._refresh()
                return result
            except Exception as error:
                jobs = self._snapshot(registration, request_ids=[request_id], include_reports=False)['jobs']
                job = next((item for item in jobs if item['request_id'] == request_id), None)
                message = str(error) if isinstance(error, ValueError) else 'Remote action failed; check the saved report before submitting a new action'
                with self.db() as db:
                    if job is None:
                        db.execute('UPDATE requests SET sent_possible=0,pending_until=0,error=? WHERE request_id=?', (message, request_id))
                    else:
                        db.execute('UPDATE requests SET error=? WHERE request_id=?', (message, request_id))
                raise ValueError(message) from error
            finally:
                self.current_send = None

    def close(self):
        with self.lock:
            for engine in self.instances.values():
                engine.close()
            self.instances.clear()
