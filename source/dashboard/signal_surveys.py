"""Private passive-survey imports, isolated from collector packets and node metadata."""
import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import statistics
import stat
import time
from contextlib import contextmanager, closing
from pathlib import Path
from flask import jsonify, request, Response

HEADER = ['time_ms','latitude','longitude','accuracy_m','from','rssi','snr','direct']
MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 30000
BODY_LIMIT = 4 * 1024 * 1024
IDENTITY = re.compile(r'![0-9a-fA-F]{8}\Z')


def node_id(value):
    if not isinstance(value, str) or not IDENTITY.fullmatch(value) or not 3 < int(value[1:],16) < 0xffffffff:
        raise ValueError('Use a receiver ID in !xxxxxxxx format')
    return value.lower()


def finite(value, low, high, optional=False):
    if optional and value == '':
        return None
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError('Survey contains an out-of-range signal or location')
    return number


def parse_csv(text, excluded=(), now=None):
    if not isinstance(text, str) or not text or len(text.encode('utf-8')) > MAX_BYTES:
        raise ValueError('Choose a UTF-8 signal-survey CSV of at most 2 MiB')
    reader = csv.reader(io.StringIO(text.lstrip('\ufeff')), strict=True)
    if next(reader, None) != HEADER:
        raise ValueError('Expected Meshtastic Signal Survey CSV: ' + ','.join(HEADER))
    samples = []; removed = 0; total = 0
    for total, row in enumerate(reader, 1):
        if total > MAX_ROWS:
            raise ValueError('A survey import is limited to 30,000 readings')
        if len(row) != len(HEADER):
            raise ValueError('Each CSV reading must have eight fields')
        stamp = int(row[0])
        if not 946684800000 <= stamp <= ((time.time() if now is None else now) + 120) * 1000:
            raise ValueError('Survey timestamp is invalid or in the future')
        lat, lon = finite(row[1], -85, 85), finite(row[2], -180, 180)
        if lat == lon == 0:
            raise ValueError('Survey contains an unset position')
        accuracy = finite(row[3], 0, 100000, True)
        sender = node_id(row[4]); rssi = finite(row[5], -200, -1); snr = finite(row[6], -100, 100, True)
        if row[7] not in ('true', 'false', ''):
            raise ValueError('The direct field must be true, false, or empty for unknown')
        if sender in excluded:
            removed += 1; continue
        samples.append((stamp, lat, lon, accuracy, sender, rssi, snr, None if row[7] == '' else int(row[7] == 'true')))
    if not samples:
        raise ValueError('No permitted readings are present in this CSV')
    return samples, dict(source_rows=total, excluded_rows=removed)


def cells(samples, size=100, metric='snr', include_approximate=False, direct_only=False):
    if size not in (100, 250, 500, 1000) or metric not in ('snr','rssi'):
        raise ValueError('Choose a supported grid size and signal measurement')
    usable = [s for s in samples if (include_approximate or s[3] is not None and s[3] <= 100)
              and (not direct_only or s[7]) and s[6 if metric == 'snr' else 5] is not None]
    selected = size
    while True:
        groups = {}
        for s in usable:
            # A session uses one latitude scale; projected cells retain their
            # labelled approximate ground size instead of shrinking at high latitude.
            scale = math.cos(math.radians(usable[0][1]))
            x = math.radians(s[2]) * 6371008.8 * scale
            y = math.radians(s[1]) * 6371008.8
            key = (math.floor(x/selected), math.floor(y/selected))
            groups.setdefault(key, []).append(s)
        if len(groups) <= 3000:
            break
        selected *= 2
    result = []
    scale = math.cos(math.radians(usable[0][1])) if usable else 1
    for (x,y), rows in groups.items():
        values = [s[6 if metric == 'snr' else 5] for s in rows]
        south = math.degrees(y*selected/6371008.8); north = math.degrees((y+1)*selected/6371008.8)
        west = math.degrees(x*selected/(6371008.8*scale)); east = math.degrees((x+1)*selected/(6371008.8*scale))
        result.append(dict(bounds=[[south,west],[north,east]],value=statistics.median(values),
                           best=max(values),readings=len(rows),senders=len({s[4] for s in rows}),
                           direct=sum(s[7] == 1 for s in rows),last_ms=max(s[0] for s in rows)))
    return dict(cells=result,cell_metres=selected,readings=len(samples),mapped_readings=len(usable),
                excluded_from_map=len(samples)-len(usable),metric=metric,
                note='Measured last-hop signal at reported sample locations. CSV does not include GPS fix age or position source. '
                'Map excludes missing or >100 m accuracy unless Approximate is selected. Colored cells are not a coverage guarantee.')


class SurveyStore:
    def __init__(self, root):
        self.root = Path(root); self.path = self.root/'signal-surveys.sqlite3'

    def excluded(self):
        policy = self.root/'node-exclusions.json'
        result = set()
        if policy.exists():
            data = json.loads(policy.read_text())
            if data.get('version') != 1:
                raise ValueError('Node exclusion policy is unavailable')
            result.update(x['node_id'] for x in data['excluded_nodes'])
        return result

    @contextmanager
    def db(self, write=False):
        if self.path.is_symlink() or self.path.exists() and (self.path.stat().st_nlink != 1 or not stat.S_ISREG(self.path.stat().st_mode)):
            raise ValueError('Survey store is not a regular private file')
        if write and not self.path.exists():
            self.root.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600); os.close(fd)
        connection = sqlite3.connect(self.path if write else self.path.resolve().as_uri()+'?mode=ro', uri=not write, timeout=3)
        connection.row_factory = sqlite3.Row
        try:
            if write:
                connection.executescript('''CREATE TABLE IF NOT EXISTS sessions(
                    id TEXT PRIMARY KEY,label TEXT NOT NULL,receiver TEXT NOT NULL,preset TEXT NOT NULL,
                    source_sha256 TEXT NOT NULL,imported_at REAL NOT NULL,start_ms INTEGER NOT NULL,end_ms INTEGER NOT NULL,
                    readings INTEGER NOT NULL,excluded_rows INTEGER NOT NULL);
                    CREATE TABLE IF NOT EXISTS samples(session TEXT NOT NULL,time_ms INTEGER NOT NULL,
                    latitude REAL NOT NULL,longitude REAL NOT NULL,accuracy_m REAL,sender TEXT NOT NULL,
                    rssi REAL NOT NULL,snr REAL,direct INTEGER);
                    CREATE INDEX IF NOT EXISTS samples_session_time ON samples(session,time_ms);''')
            else:
                connection.execute('PRAGMA query_only=ON')
            with connection:
                yield connection
        finally:
            connection.close()

    def import_csv(self, body, preview=False):
        if set(body) != {'csv','receiver','preset','label'}:
            raise ValueError('Specify CSV, receiver, preset and label')
        receiver = node_id(body['receiver']); excluded = self.excluded()
        if receiver in excluded:
            raise ValueError('The survey receiver is excluded')
        for name, limit in [('label',100),('preset',40)]:
            value = body[name]
            if not isinstance(value,str) or not value.strip() or len(value)>limit or any(ord(c)<32 for c in value):
                raise ValueError('Enter a short survey label and modem preset, or Unknown')
        samples, counts = parse_csv(body['csv'], excluded)
        if any(s[4] == receiver for s in samples):
            raise ValueError('The receiver cannot be its own received sender')
        digest = hashlib.sha256(body['csv'].encode()).hexdigest()
        identity = hashlib.sha256((digest+receiver+body['preset']).encode()).hexdigest()
        summary = dict(id=identity,label=body['label'].strip(),receiver=receiver,preset=body['preset'].strip(),
                       source_sha256=digest,readings=len(samples),start_ms=min(s[0] for s in samples),
                       end_ms=max(s[0] for s in samples),**counts,
                       approximate_readings=sum(s[3] is None or s[3]>100 for s in samples),
                       source='Meshtastic Android CSV · receiver and preset supplied by importer',preview=preview)
        if preview:
            return summary
        with self.db(True) as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM sessions WHERE id=?',(identity,)).fetchone():
                return dict(summary,duplicate=True)
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (identity,summary['label'],receiver,summary['preset'],digest,time.time(),summary['start_ms'],summary['end_ms'],len(samples),counts['excluded_rows']))
            db.executemany('INSERT INTO samples VALUES(?,?,?,?,?,?,?,?,?)',((identity,*s) for s in samples))
        return dict(summary,duplicate=False)

    def sessions(self):
        imported = []
        if self.path.exists():
            with self.db() as db:
                imported = [dict(r,source='Android CSV') for r in db.execute('SELECT * FROM sessions ORDER BY start_ms DESC LIMIT 100')]
        phone = self.root/'survey-phone.sqlite3'
        if phone.exists():
            with closing(sqlite3.connect(phone.resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
                db.execute('PRAGMA query_only=ON');deadline=time.monotonic()+2
                db.set_progress_handler(lambda:int(time.monotonic()>deadline),1000)
                for survey,source,count in db.execute("SELECT survey,source,count(*) FROM events WHERE kind='reception' GROUP BY survey,source ORDER BY survey DESC LIMIT 100"):
                    imported.append(dict(id=f'phone-{survey}-{source}',label=f'Companion outing {survey}',receiver=f'!{source:08x}',
                                         preset='Unknown',readings=count,source='Existing companion receptions'))
        return imported

    def samples(self, identity):
        excluded=self.excluded()
        if re.fullmatch(r'[0-9a-f]{64}',identity):
            with self.db() as db:
                session=db.execute('SELECT * FROM sessions WHERE id=?',(identity,)).fetchone()
                if session is None:raise ValueError('Unknown signal survey')
                if session['receiver'] in excluded:raise ValueError('The survey receiver is excluded')
                rows=db.execute('SELECT time_ms,latitude,longitude,accuracy_m,sender,rssi,snr,direct FROM samples WHERE session=? ORDER BY time_ms LIMIT 30001',(identity,)).fetchall()
                return [tuple(r) for r in rows if r['sender'] not in excluded]
        match=re.fullmatch(r'phone-([0-9]{1,10})-([0-9]{1,10})',identity)
        if not match:raise ValueError('Unknown signal survey')
        survey,source=map(int,match.groups());samples=[]
        if f'!{source:08x}' in excluded:raise ValueError('The survey receiver is excluded')
        with closing(sqlite3.connect((self.root/'survey-phone.sqlite3').resolve().as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            db.execute('PRAGMA query_only=ON')
            rows=db.execute("SELECT body FROM events WHERE survey=? AND source=? AND kind='reception' ORDER BY received LIMIT 30001",(survey,source)).fetchall()
        if len(rows)>MAX_ROWS:raise ValueError('This outing exceeds 30,000 readings; export a smaller session')
        for row in rows:
            e=json.loads(row[0]);p=e.get('position');sender=f"!{e['sender']:08x}"
            if not p or sender in excluded or e.get('via_mqtt') is not False or e.get('rssi') is None:continue
            at=e.get('rx_time',e['time']);accuracy=p.get('accuracy_m') if p.get('source')=='phone_gps' and 0<=at-p['time']<=120 else None
            samples.append((at*1000,p['lat'],p['lon'],accuracy,sender,e['rssi'],e['snr'],None))
        return samples


def register_signal_surveys(app, database):
    store=SurveyStore(Path(database).parent);app.extensions['signal_surveys']=store
    app.config['MAX_CONTENT_LENGTH']=BODY_LIMIT
    def error(e):return jsonify(error=str(e) if isinstance(e,ValueError) else 'Signal survey storage is busy; retry shortly'),400 if isinstance(e,ValueError) else 503
    @app.get('/api/signal-surveys')
    def list_sessions():
        try:return jsonify(sessions=store.sessions(),passive=True)
        except (ValueError,sqlite3.Error,OSError) as e:return error(e)
    @app.post('/api/signal-surveys/<operation>')
    def import_session(operation):
        security=app.extensions.get('dashboard_security')
        if not security or not security.admin():return jsonify(error='Unlock settings before importing a private survey'),401
        if request.headers.get('Origin')!=request.host_url.rstrip('/') or not request.is_json:return jsonify(error='Open this import from the dashboard'),403
        if operation not in ('preview','import'):return jsonify(error='Unknown survey action'),404
        try:
            body=request.get_json(silent=True)
            if not isinstance(body,dict):raise ValueError('Expected a survey import')
            return jsonify(store.import_csv(body,operation=='preview'))
        except (ValueError,TypeError,OverflowError,csv.Error,sqlite3.Error,OSError) as e:return error(e if isinstance(e,(ValueError,sqlite3.Error,OSError)) else ValueError('Invalid signal-survey CSV'))
    @app.get('/api/signal-surveys/<identity>')
    def survey_data(identity):
        try:
            samples=store.samples(identity)
            if request.args.get('format')=='csv':
                out=io.StringIO();writer=csv.writer(out);writer.writerow(HEADER)
                for s in samples:writer.writerow([*s[:4],s[4],s[5],'' if s[6] is None else s[6],'true' if s[7] else 'false' if s[7] is not None else ''])
                return Response(out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename="signal-survey.csv"','Cache-Control':'no-store'})
            return jsonify(cells(samples,int(request.args.get('cell','100')),request.args.get('metric','snr'),request.args.get('approximate')=='true',request.args.get('direct')=='true'))
        except (ValueError,sqlite3.Error,OSError) as e:return error(e)
