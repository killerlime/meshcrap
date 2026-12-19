"""Measured before/after receiver performance. Read-only SQLite; no radio API."""
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
import statistics
import threading
import time
from bisect import bisect_right
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

MAX_ROWS = 100000
MAX_COUNTER_GAP = 1800
MAX_ROLE_ROWS = 10000
TIME_WINDOWS = ((6, '6 hours'), (24, '24 hours'), (72, '72 hours'),
                (168, '7 days'), (336, '14 days'), (720, '30 days'),
                (1440, '60 days'), (2160, '90 days'), (4320, '180 days'))
COUNTERS = {'tx': 'numPacketsTx', 'rx': 'numPacketsRx', 'bad': 'numPacketsRxBad',
            'duplicates': 'numRxDupe', 'relays': 'numTxRelay', 'canceled': 'numTxRelayCanceled'}


def epoch(value):
    try:
        if isinstance(value, bool): return None
        if isinstance(value, str):
            d = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return d.timestamp() if d.tzinfo else None
        value = float(value)
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError, OverflowError): return None


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def number(value, minimum=None, maximum=None):
    if type(value) not in (int, float) or not math.isfinite(value): return None
    if minimum is not None and value < minimum: return None
    if maximum is not None and value > maximum: return None
    return value


def field(data, name):
    snake = re.sub(r'(?<!^)(?=[A-Z])', '_', name).lower()
    return data.get(name, data.get(snake))


def merge_intervals(values, start, end):
    merged = []
    for a, b in sorted((max(start, a), min(end, b)) for a, b in values if b > start and a < end):
        if b <= a: continue
        if merged and a <= merged[-1][1]: merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else: merged.append((a, b))
    return merged


def coverage(intervals, start, end):
    return sum(max(0, min(b, end) - max(a, start)) for a, b in intervals)


def summary(values):
    if not values: return {'samples': 0, 'median': None, 'p95': None, 'latest': None}
    ordered = sorted(values)
    return {'samples': len(values), 'median': statistics.median(values),
            'p95': ordered[max(0, math.ceil(len(values) * .95) - 1)], 'latest': values[-1]}


def chart_bins(intervals, start, end, before_end, changed, hours):
    """Bound chart size using available history, without mixing role periods."""
    span = hours if hours <= 72 else max(0, before_end-start, end-changed)/3600
    step = (3600 if span <= 24 else 10800 if span <= 72 else
            21600 if span <= 336 else 86400 if span <= 1440 else 259200)
    edges = sorted({start, end, *[t for t in (before_end, changed) if start < t < end]})
    bins = []
    for a, b in zip(edges, edges[1:]):
        phase = 'before' if a < before_end else 'unconfirmed' if a < changed else 'after'
        while a < b:
            stop = b if phase == 'unconfirmed' else min(a+step, b)
            bins.append({'time': iso(a), 'end': iso(stop), 'phase': phase, 'rf_packets': 0,
                         'connected_hours': coverage(intervals, a, stop)/3600,
                         'channel_values': [], 'air_values': []})
            a = stop
    return step, bins


def analyze(rows, receiver_id, intervals, start, end, changed, hours, zero_defaults=(), before_end=None):
    """No inferred deliveries, counter allocation across reboots, or missing-as-zero."""
    own = int(receiver_id[1:], 16)
    before_end = changed if before_end is None else before_end
    # Role announcements bound the transition; do not assign the unknown gap
    # to either role or let counter deltas bridge it.
    intervals = merge_intervals([(a, min(b, before_end)) for a, b in intervals if a < before_end]
                                + [(max(a, changed), b) for a, b in intervals if b > changed], start, end)
    phases = []
    for label, a, b in [('before', start, before_end), ('after', changed, end)]:
        observed = coverage(intervals, a, b)
        phases.append({'id': label, 'start': iso(a), 'end': iso(b), 'elapsed_hours': max(0, b-a)/3600,
                       'connected_hours': observed/3600, 'coverage_pct': 100*observed/(b-a) if b > a else None,
                       'rf_packets': 0, 'senders': set(), 'direct_senders': set(), 'snr_values': [],
                       'channel_values': [], 'air_values': [], 'voltage_values': [], 'noise_values': [],
                       'battery_values': [], 'external_power': None, 'latest_telemetry': None,
                       'counter_totals': {k: 0 for k in COUNTERS}, 'counter_seconds': {k: 0 for k in COUNTERS},
                       'bad_rx': 0, 'bad_bad': 0, 'bad_seconds': 0, 'resets': 0, 'counter_gaps': 0})
    step, bins = chart_bins(intervals, start, end, before_end, changed, hours)
    bucket_starts = [epoch(bucket['time']) for bucket in bins]
    excluded = {'buffered_or_non_rf': 0, 'outside_collection': 0, 'invalid': 0, 'duplicates': 0, 'role_unconfirmed': 0}
    beginnings = [a for a, _ in intervals]
    previous = None
    metrics = {}
    seen = {}
    latest_role = None
    for row in rows:
        at = epoch(row['collector_time'])
        if at is None or not start <= at <= end: continue
        if before_end <= at < changed:
            excluded['role_unconfirmed'] += 1; continue
        index = bisect_right(beginnings, at)-1
        if index < 0 or at > intervals[index][1]:
            excluded['outside_collection'] += 1; continue
        try: raw = json.loads(row['raw_json'])
        except (TypeError, ValueError): excluded['invalid'] += 1; continue
        if not isinstance(raw, dict) or raw.get('_collectorReceiverId') != receiver_id:
            excluded['invalid'] += 1; continue
        rx = epoch(row['rx_time'])
        original = epoch(raw.get('_collectorOriginalRxTime')) or rx
        if (row.get('observation_type') != 'LIVE' or raw.get('_collectorObservationType', 'LIVE') != 'LIVE'
                or raw.get('viaMqtt') or raw.get('via_mqtt')
                or original is not None and (original < intervals[index][0]-5 or original > at+60 or at-original > 120)):
            excluded['buffered_or_non_rf'] += 1; continue
        phase = phases[0 if at < changed else 1]
        bucket = bins[max(0, bisect_right(bucket_starts, at)-1)]
        decoded = raw.get('decoded') or {}
        if not isinstance(decoded, dict): decoded = {}
        if row['from_num'] == own:
            user = decoded.get('user') or {}
            if isinstance(user, dict) and isinstance(user.get('role'), str): latest_role = user['role']
            telemetry = decoded.get('telemetry') or {}
            if not isinstance(telemetry, dict): continue
            stats = field(telemetry, 'localStats')
            device = field(telemetry, 'deviceMetrics')
            measured = stats if isinstance(stats, dict) else device if isinstance(device, dict) else None
            if measured is None: continue
            # DeviceMetrics and LocalStats often contain the same one-second sample.
            key = int(rx or at)
            point = metrics.setdefault(key, {'at': at, 'phase': phase['id'], 'bucket': bucket, 'values': {}})
            for name, low, high in [('channelUtilization', 0, 100), ('airUtilTx', 0, 100),
                                    ('voltage', .001, 60), ('batteryLevel', 0, 100), ('noiseFloor', -200, -1)]:
                value = number(field(measured, name), low, high)
                if value is not None: point['values'][name] = value
            battery = field(measured, 'batteryLevel')
            if battery == 101: point['external_power'] = True
            elif number(battery, 0, 100) is not None: point['external_power'] = False
            phase['latest_telemetry'] = iso(at)
            if not isinstance(stats, dict): continue
            uptime = number(field(stats, 'uptimeSeconds'), 0)
            values = {}
            for k, name in COUNTERS.items():
                value = field(stats, name)
                # Proto3 omits scalar zeros. Apply that rule only for counters
                # explicitly verified for the receiver's current firmware.
                if value is None and k in zero_defaults: value = 0
                values[k] = number(value, 0, 4294967295)
            current = {'at': at, 'uptime': uptime, 'phase': phase['id'], 'values': values}
            if previous:
                dt = at-previous['at']
                continuous = (uptime is not None and previous['uptime'] is not None
                              and uptime >= previous['uptime']
                              and abs((uptime-previous['uptime'])-dt) <= 120)
                if not continuous:
                    if uptime is not None and previous['uptime'] is not None: phase['resets'] += 1
                    else: phase['counter_gaps'] += 1
                elif previous['phase'] == phase['id'] and 0 < dt <= MAX_COUNTER_GAP and coverage(intervals, previous['at'], at) >= dt-.01:
                    deltas = {}
                    for key, value in current['values'].items():
                        old = previous['values'][key]
                        if value is not None and old is not None and value >= old:
                            delta = value-old; deltas[key] = delta
                            phase['counter_totals'][key] += delta; phase['counter_seconds'][key] += dt
                    if 'rx' in deltas and 'bad' in deltas and deltas['bad'] <= deltas['rx']:
                        phase['bad_rx'] += deltas['rx']; phase['bad_bad'] += deltas['bad']; phase['bad_seconds'] += dt
                elif previous['phase'] == phase['id']: phase['counter_gaps'] += 1
            previous = current
            continue
        if row.get('transport') != 'TRANSPORT_LORA' or rx is None:
            excluded['buffered_or_non_rf'] += 1; continue
        if row['from_num'] is None or type(row['packet_id']) is not int: continue
        key = (row['from_num'], row['packet_id'], row.get('to_num'), row.get('channel'))
        if key in seen and at-seen[key] < 86400:
            excluded['duplicates'] += 1; continue
        seen[key] = at
        phase['rf_packets'] += 1; phase['senders'].add(row['from_num']); bucket['rf_packets'] += 1
        if row.get('hops_used') == 0: phase['direct_senders'].add(row['from_num'])
        snr = number(row.get('rx_snr'), -100, 100)
        if snr is not None: phase['snr_values'].append(snr)
    mapping = {'channelUtilization': 'channel', 'airUtilTx': 'air', 'voltage': 'voltage',
               'batteryLevel': 'battery', 'noiseFloor': 'noise'}
    for point in sorted(metrics.values(), key=lambda p: p['at']):
        phase = phases[0 if point['phase']=='before' else 1]
        for key, dest in mapping.items():
            if key in point['values']: phase[dest+'_values'].append(point['values'][key])
        for key, dest in [('channelUtilization', 'channel'), ('airUtilTx', 'air')]:
            if key in point['values']: point['bucket'][dest+'_values'].append(point['values'][key])
        if 'external_power' in point: phase['external_power'] = point['external_power']
    for phase in phases:
        phase['unique_senders'] = len(phase.pop('senders')); phase['direct_senders'] = len(phase['direct_senders'])
        phase['rf_per_hour'] = phase['rf_packets']/phase['connected_hours'] if phase['connected_hours'] else None
        if not phase['connected_hours']:
            phase['rf_packets'] = phase['unique_senders'] = phase['direct_senders'] = None
        for key in ['snr', 'channel', 'air', 'voltage', 'battery', 'noise']:
            phase[key] = summary(phase.pop(key+'_values'))
        phase['counter_rates'] = {k: phase['counter_totals'][k]/seconds*3600 if seconds else None for k, seconds in phase['counter_seconds'].items()}
        phase['counter_hours'] = {k: seconds/3600 for k, seconds in phase.pop('counter_seconds').items()}
        phase['counter_totals'] = {k: v if phase['counter_hours'][k] else None for k, v in phase['counter_totals'].items()}
        phase['bad_pct'] = 100*phase['bad_bad']/phase['bad_rx'] if phase['bad_rx'] else None
        phase['bad_counter_hours'] = phase.pop('bad_seconds')/3600
        phase.pop('bad_rx'); phase.pop('bad_bad')
    for bucket in bins:
        bucket['rf_per_hour'] = bucket['rf_packets']/bucket['connected_hours'] if bucket['connected_hours'] else None
        for key in ['channel', 'air']: bucket[key] = summary(bucket.pop(key+'_values'))['median']
    minimum = min(6, hours*.8)
    ready = all(p['connected_hours'] >= minimum and p['channel']['samples'] >= 6 for p in phases)
    warnings = [f"{p['id'].capitalize()} collection covers only {p['coverage_pct']:.1f}% of its elapsed window; gaps limit the comparison."
                for p in phases if p['coverage_pct'] is not None and p['coverage_pct'] < 80]
    if ready: assessment = 'Enough observation time for a preliminary comparison; traffic and conditions may still differ.'
    elif phases[0]['connected_hours'] < minimum: assessment = 'The baseline has limited connected time in this window. Try a longer comparison window; missing history cannot be reconstructed.'
    else: assessment = f'Collecting after-change evidence. Allow at least {minimum:g} connected hours on each side; a full day is more useful.'
    return {'phases': phases, 'bins': bins, 'bucket_seconds': step, 'excluded': excluded, 'latest_observed_role': latest_role,
            'comparison_ready': ready, 'sample_minutes': MAX_COUNTER_GAP/60, 'warnings': warnings, 'assessment': assessment}


def safe_path(root, relative):
    if not isinstance(relative, str) or Path(relative).is_absolute(): raise ValueError('Invalid measurement path')
    path = root/relative
    if '..' in Path(relative).parts or path.resolve() != path.absolute() or not path.is_relative_to(root): raise ValueError('Invalid measurement path')
    return path


def read_config(root):
    path = root/'performance-monitor.json'
    if not path.exists(): return {'receivers': {}, 'experiments': []}
    data = json.loads(path.read_text()); assert data['version'] == 1
    receivers = {}
    for row in data['receivers']:
        assert re.fullmatch('[a-z0-9-]{1,48}', row['id']) and re.fullmatch('![0-9a-f]{8}', row['node_id'])
        receivers[row['id']] = dict(row, database=safe_path(root, row['database']), status=safe_path(root, row['status']))
    for trial in data['experiments']:
        assert trial['receiver'] in receivers and re.fullmatch('[a-z0-9-]{1,64}', trial['id'])
        assert epoch(trial['changed_at'])
        assert trial.get('mode', 'role_change') in ('role_change', 'baseline')
        if trial.get('mode') == 'baseline': assert epoch(trial.get('started_at'))
        if trial.get('ended_at'):
            assert trial.get('mode') == 'baseline' and epoch(trial['ended_at']) > epoch(trial['started_at'])
        if trial.get('last_from_role_at'):
            assert epoch(trial['last_from_role_at']) < epoch(trial['changed_at'])
        if trial.get('baseline_started_at'): assert epoch(trial['baseline_started_at'])
        if trial.get('after_ended_at'):
            assert epoch(trial['after_ended_at']) >= epoch(trial['changed_at'])
    return {'receivers': receivers, 'experiments': data['experiments']}


def session_intervals(conn, status, start, end):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='collection_sessions' AND type='table'").fetchone():
        raise ValueError('Verified collection sessions are required for this receiver')
    heartbeat = min(end, epoch(status.get('heartbeat')) or start)
    rows = conn.execute('SELECT started_at,ended_at FROM collection_sessions WHERE started_at<=? ORDER BY session_id', (iso(end),)).fetchall()
    intervals = []
    for index, row in enumerate(rows):
        a = epoch(row['started_at']); b = epoch(row['ended_at'])
        if a is None: continue
        if b is None:
            next_start = epoch(rows[index+1]['started_at']) if index+1 < len(rows) else None
            b = min(heartbeat, next_start) if next_start else heartbeat
        if b > a: intervals.append((a, b))
    return merge_intervals(intervals, start, end)


def role_observations(paths, node_id, now, since=0):
    """Read peer-received, fresh RF NodeInfo only; never use the mutable node cache."""
    observations = []
    for path in sorted(set(paths)):
        if not path.is_file(): continue
        with closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row; conn.execute('PRAGMA query_only=ON')
            began = time.monotonic()
            conn.set_progress_handler(lambda: int(time.monotonic()-began > 3), 10000)
            # Existing sender/time indexes bound the read to this receiver and
            # reset epoch, rather than scanning every node's advertisements.
            rows = conn.execute('''SELECT row_id,collector_time,rx_time,packet_id,transport,observation_type,raw_json
                FROM packets WHERE from_num=? AND portnum='NODEINFO_APP' AND collector_time>=?
                ORDER BY collector_time,row_id LIMIT ?''', (int(node_id[1:], 16), iso(since), MAX_ROLE_ROWS+1)).fetchall()
            if len(rows) > MAX_ROLE_ROWS: raise ValueError('Too many role observations; no partial role history was used')
        for row in rows:
            at, rx = epoch(row['collector_time']), epoch(row['rx_time'])
            if at is None or rx is None or at > now or not -60 <= at-rx <= 120: continue
            if row['transport'] != 'TRANSPORT_LORA' or row['observation_type'] != 'LIVE': continue
            try:
                raw = json.loads(row['raw_json']); user = raw.get('decoded', {}).get('user', {})
                # In a genuine User protobuf, omitted role is CLIENT (enum zero).
                # This default is never applied to imported/cached node metadata.
                peer = raw.get('_collectorReceiverId'); role = user.get('role', 'CLIENT')
                original = epoch(raw.get('_collectorOriginalRxTime')) or rx
                if (raw.get('_collectorObservationType', 'LIVE') != 'LIVE' or raw.get('viaMqtt') or raw.get('via_mqtt')
                        or not -60 <= at-original <= 120 or user.get('id') != node_id
                        or type(row['packet_id']) is not int
                        or not isinstance(peer, str) or not re.fullmatch('![0-9a-f]{8}', peer) or peer == node_id
                        or not isinstance(role, str) or not re.fullmatch('[A-Z][A-Z0-9_]{0,47}', role)):
                    continue
            except (ValueError, TypeError, AttributeError): continue
            observations.append({'at': at, 'rx': original, 'role': role, 'packet_id': row['packet_id'],
                                 'collector_time': iso(at), 'receiver_id': peer, 'database': path.name,
                                 'row_id': row['row_id'], 'source': 'PEER_RF_NODEINFO'})
    accepted = []; seen = {}; watermark = 0
    for item in sorted(observations, key=lambda x: (x['at'], x['rx'])):
        # Relay copies and delayed older announcements cannot manufacture another switch.
        key = item['packet_id']
        if key in seen and abs(item['rx']-seen[key]) < 86400: continue
        if item['rx'] < watermark: continue
        seen[key] = item['rx']; watermark = item['rx']; accepted.append(item)
    return accepted


def observed_experiments(settings, primary_db, now):
    """Derive repeated role periods without editing configuration or retained history."""
    paths = [Path(primary_db).resolve(), *[r['database'] for r in settings['receivers'].values()]]
    experiments = []; tracking = {}
    for receiver_id, receiver in settings['receivers'].items():
        configured = [dict(t) for t in settings['experiments'] if t['receiver'] == receiver_id]
        resets = [t for t in configured if t.get('mode') == 'baseline']
        reset = max(resets, key=lambda t: epoch(t['started_at'])) if resets else None
        floor = epoch(reset['started_at']) if reset else max([epoch(t.get('baseline_started_at')) or 0 for t in configured] or [0])
        observations = role_observations(paths, receiver['node_id'], now, floor)
        periods = []
        if reset:
            periods.append({'role': reset['to_role'], 'start': floor, 'last_confirmed': floor,
                            'first_evidence': None, 'last_evidence': None})
        for observation in observations:
            if periods and periods[-1]['role'] == observation['role']:
                periods[-1].update(last_confirmed=observation['at'], last_evidence=observation)
                if periods[-1]['first_evidence'] is None: periods[-1]['first_evidence'] = observation
            else:
                if periods: periods[-1]['end'] = periods[-1]['last_confirmed']
                periods.append({'role': observation['role'], 'start': observation['at'],
                                'last_confirmed': observation['at'], 'first_evidence': observation,
                                'last_evidence': observation})
        # Keep existing recorded runs usable if there is not yet enough RF evidence.
        if len(periods) < 2:
            experiments.extend(configured)
        else:
            if reset:
                baseline = dict(reset); baseline['ended_at'] = iso(periods[0]['end'])
                baseline['label'] = receiver['name']+' · completed '+periods[0]['role']+' baseline'
                experiments.append(baseline)
            for old, new in zip(periods, periods[1:]):
                known = next((t for t in configured if t.get('mode', 'role_change') == 'role_change'
                              and t['from_role'] == old['role'] and t['to_role'] == new['role']
                              and abs(epoch(t['changed_at'])-new['start']) < .001), None)
                trial = dict(known) if known else {'id': receiver_id[:24]+'-role-'+str(int(new['start']*1000000))}
                trial.update(receiver=receiver_id, receiver_name=receiver['name'], mode='role_change', from_role=old['role'], to_role=new['role'],
                             changed_at=iso(new['start']), last_from_role_at=iso(old['last_confirmed']),
                             baseline_started_at=iso(old['start']), automatic=True, evidence=new['first_evidence'],
                             label=receiver['name']+' · '+old['role']+' → '+new['role']+' · '+iso(new['start'])[:10],
                             marker_source='Automatically tracked from peer-received live RF NodeInfo. The change is bounded by the last old-role announcement and the first new-role announcement; the intervening time is excluded.')
                if 'end' in new: trial['after_ended_at'] = iso(new['end'])
                else: trial.pop('after_ended_at', None)
                experiments.append(trial)
        if periods and observations:
            last = periods[-1]
            tracking[receiver_id] = {'automatic': True, 'current_role': last['role'],
                'last_confirmed_at': iso(last['last_confirmed']), 'rf_observations': len(observations),
                'periods': [{'role': p['role'], 'start': iso(p['start']), 'last_confirmed_at': iso(p['last_confirmed']),
                             'end': iso(p['end']) if 'end' in p else None,
                             'source': 'PEER_RF_NODEINFO' if p['first_evidence'] else 'RECORDED_BASELINE'} for p in periods]}
    experiments.sort(key=lambda t: epoch(t['changed_at']), reverse=True)
    return dict(settings, experiments=experiments, role_tracking=tracking)


def register_receiver_performance(app, db_path):
    from flask import Response, jsonify, request
    root = Path(db_path).resolve().parent
    cache = {}; lock = threading.Lock()

    def config(): return observed_experiments(read_config(root), db_path, time.time())

    def compute(trial_id, hours, settings):
        trial = next((x for x in settings['experiments'] if x['id']==trial_id), None)
        if trial is None: raise ValueError('Choose a recorded role change')
        receiver = settings['receivers'][trial['receiver']]
        changed = epoch(trial['changed_at']); now = time.time()
        baseline = trial.get('mode') == 'baseline'
        before_end = None
        if baseline:
            reset = epoch(trial['started_at'])
            if reset > now: raise ValueError('Baseline start is in the future')
            end = min(now, epoch(trial.get('ended_at')) or now)
            start = max(reset, end-hours*3600); changed = start
        else:
            before_end = epoch(trial.get('last_from_role_at')) or changed
            start = max(epoch(trial.get('baseline_started_at')) or 0, before_end-hours*3600)
            end = max(changed, min(now, changed+hours*3600, epoch(trial.get('after_ended_at')) or now))
        try:
            status = json.loads(receiver['status'].read_text())
            if status.get('receiver_id') != receiver['node_id']: raise ValueError('Receiver identity mismatch')
        except (OSError, ValueError): status = {}
        began = time.monotonic()
        with closing(sqlite3.connect(receiver['database'].as_uri()+'?mode=ro', uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row; conn.execute('PRAGMA query_only=ON')
            conn.set_progress_handler(lambda: int(time.monotonic()-began > 8), 10000)
            conn.execute('BEGIN')
            intervals = session_intervals(conn, status, start, end)
            rows = conn.execute('''SELECT collector_time,rx_time,packet_id,from_num,to_num,channel,portnum,
                rx_snr,hops_used,transport,observation_type,raw_json FROM packets INDEXED BY idx_packets_collector_time
                WHERE collector_time>=? AND collector_time<=? ORDER BY collector_time,row_id LIMIT ?''',
                (iso(start), iso(end), MAX_ROWS+1)).fetchall()
            if len(rows)>MAX_ROWS: raise ValueError('Too much data for this window; choose a shorter comparison. No partial result was used.')
            metadata = ((status.get('profile') or {}).get('metadata') or {})
            verified = receiver.get('verified_firmware')
            defaults = receiver.get('zero_counter_fields', []) if verified and metadata.get('firmwareVersion') == verified else []
            data = analyze((dict(row) for row in rows), receiver['node_id'], intervals, start, end, changed, hours, defaults, before_end)
            if baseline:
                for bucket in data['bins']: bucket['phase'] = 'after'
                data['comparison_ready'] = False
                data['assessment'] = ('Completed ' if trial.get('ended_at') else 'Collecting a fresh ')+trial['to_role']+' baseline. Only measurements received since the reset'+(' and before its recorded end' if trial.get('ended_at') else '')+' are included.'
            elif before_end < changed:
                data['warnings'].append('The exact setting-change time is unknown. Measurements between the last confirmed '+trial['from_role']+' announcement and the first confirmed '+trial['to_role']+' announcement are excluded from both periods.')
                data['role_uncertainty'] = {'start': iso(before_end), 'end': iso(changed), 'excluded_hours': (changed-before_end)/3600}
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='nodes'").fetchone():
                current = conn.execute('SELECT role,updated_at FROM nodes WHERE node_num=?',(int(receiver['node_id'][1:],16),)).fetchone()
                if current and current['role']:
                    data['saved_role'] = {'role':current['role'], 'at':current['updated_at']}
                    if current['role'] != trial['to_role'] and not trial.get('ended_at') and not trial.get('after_ended_at'):
                        data['warnings'].append('Latest saved role is '+str(current['role'])+'; this baseline may include a role change.' if baseline else 'Latest saved role is '+str(current['role'])+'; the after period may include another role change.')
        age = now-(epoch(status.get('heartbeat')) or 0)
        role_tracking = settings['role_tracking'].get(receiver['id'])
        if role_tracking: data['latest_observed_role'] = role_tracking['current_role']
        data.update(experiment=trial, receiver={'id': receiver['id'], 'name': receiver['name'], 'node_id': receiver['node_id']},
                    hours=hours, generated=iso(now), connected=status.get('connected') is True and 0<=age<=25,
                    heartbeat=status.get('heartbeat'), latest_rf=status.get('last_packet'),
                    query_seconds=round(time.monotonic()-began, 3), passive=True, role_tracking=role_tracking)
        return data

    @app.get('/api/receiver-performance/config')
    def performance_config():
        try:
            settings = config()
            response = jsonify(experiments=settings['experiments'], enabled=bool(settings['experiments']),
                               automatic_role_tracking=True, role_tracking=settings['role_tracking'],
                               windows=[{'hours': hours, 'label': label} for hours, label in TIME_WINDOWS])
            response.headers['Cache-Control'] = 'no-store'; return response
        except (OSError, ValueError, KeyError, AssertionError, sqlite3.Error): return jsonify(error='Performance setup is unavailable.'), 503

    @app.get('/api/receiver-performance')
    def receiver_performance():
        try:
            hours = int(request.args.get('hours', 24))
            if hours not in dict(TIME_WINDOWS): raise ValueError('Choose a supported comparison window, from 6 hours through 180 days')
            trial = request.args.get('experiment', '')
            with lock:
                # A reset must invalidate cached experiments immediately.
                settings = config()
                if trial == 'latest': trial = settings['experiments'][0]['id'] if settings['experiments'] else ''
                revision = hashlib.sha256(json.dumps({'experiments': settings['experiments'],
                                                     'tracking': settings['role_tracking']}, sort_keys=True).encode()).hexdigest()
                key = (trial, hours, revision); saved = cache.get(key)
                if saved and time.monotonic()-saved[0] < 60: data = saved[1]
                else:
                    data = compute(trial, hours, settings); cache[key] = (time.monotonic(), data)
                    if len(cache)>12: cache.pop(next(iter(cache)))
            if request.args.get('format') == 'csv':
                output = io.StringIO(); writer = csv.writer(output)
                writer.writerow(['phase','from_utc','to_utc','connected_hours','collection_coverage_pct','unique_saved_rf_packets','saved_rf_per_connected_hour','unique_senders','direct_senders','channel_median_pct','tx_airtime_median_pct','bad_rx_pct','bad_counter_hours','tx_per_counter_hour','rx_per_counter_hour','relay_per_counter_hour','duplicate_per_counter_hour','cancel_per_counter_hour','voltage_median_v','battery_latest_pct','role'])
                for p in data['phases']:
                    baseline = data['experiment'].get('mode') == 'baseline'
                    if baseline and p['id'] == 'before': continue
                    writer.writerow(['baseline' if baseline else p['id'],p['start'],p['end'],p['connected_hours'],p['coverage_pct'],p['rf_packets'],p['rf_per_hour'],p['unique_senders'],p['direct_senders'],p['channel']['median'],p['air']['median'],p['bad_pct'],p['bad_counter_hours'],*[p['counter_rates'][k] for k in ('tx','rx','relays','duplicates','canceled')],p['voltage']['median'],p['battery']['latest'],data['experiment']['from_role' if p['id']=='before' else 'to_role']])
                return Response(output.getvalue(), mimetype='text/csv', headers={'Content-Disposition':'attachment; filename="receiver-performance-'+trial+'.csv"','Cache-Control':'no-store'})
            response = jsonify(data); response.headers['Cache-Control'] = 'no-store'; return response
        except ValueError as exc: return jsonify(error=str(exc)), 400
        except (OSError, sqlite3.Error, KeyError, AssertionError): return jsonify(error='Saved measurements are unavailable or the read exceeded its time limit. Try a shorter window.'), 503
