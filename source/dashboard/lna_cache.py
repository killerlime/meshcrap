"""Bounded shared snapshots for the three read-only LNA analytics views."""
from collections import OrderedDict
from functools import wraps
from pathlib import Path
import re
from threading import Event, Lock
from time import monotonic
from flask import current_app, jsonify, make_response, request

_cache = OrderedDict()
_pending = {}
_lock = Lock()
_bytes = 0
_TTL = 5
_MAX_BYTES = 8_000_000


def shared_lna_snapshot(db_path):
    """Share internal view calls and concurrent HTTP reads, including failures.

    Only successful public analytics responses are stored, never controls or
    session state. Atomic changes to the recorded experiment invalidate keys.
    """
    config = Path(db_path).parent / 'reports' / 'lna-experiment.json'

    def decorate(fn):
        @wraps(fn)
        def read(*args, **kwargs):
            global _bytes
            stat = config.stat()
            # All three views use this normalized scope; irrelevant URL/cache
            # busters must not create duplicate underlying hourly computations.
            try:
                hours = max(1, min(4320, int(request.args.get('hours', 24))))
            except (TypeError, ValueError):
                hours = 24
            scope = (hours, request.args.get('device_mode', 'ALL').strip().upper(),
                     request.args.get('node_group', 'all'))
            key = (id(current_app._get_current_object()), str(config), stat.st_ino,
                   stat.st_mtime_ns, stat.st_size, fn.__module__, fn.__qualname__, scope)
            while True:
                with _lock:
                    item = _cache.get(key)
                    if item and monotonic() - item[0] < _TTL:
                        _cache.move_to_end(key)
                        response = make_response(item[1])
                        response.content_type = item[2]
                        response.headers['Cache-Control'] = 'no-store'
                        response.headers['X-LNA-Cache'] = 'hit'
                        return response
                    event = _pending.get(key)
                    if event is None:
                        event = Event()
                        _pending[key] = event
                        break
                if not event.wait(15):
                    response = jsonify(error='LNA data is still loading. Refresh again shortly.')
                    response.status_code = 503
                    response.headers['Cache-Control'] = 'no-store'
                    return response
            try:
                response = make_response(fn(*args, **kwargs))
                if response.status_code == 200 and response.is_json:
                    body = response.get_data()
                    if len(body) <= 2_000_000:
                        with _lock:
                            previous = _cache.pop(key, None)
                            if previous:
                                _bytes -= len(previous[1])
                            _cache[key] = (monotonic(), body, response.content_type)
                            _bytes += len(body)
                            while len(_cache) > 24 or _bytes > _MAX_BYTES:
                                _, old = _cache.popitem(last=False)
                                _bytes -= len(old[1])
                response.headers['Cache-Control'] = 'no-store'
                response.headers['X-LNA-Cache'] = 'miss'
                return response
            finally:
                with _lock:
                    _pending.pop(key, None)
                    event.set()
        return read
    return decorate


def prefer_lna_time_index(conn, query):
    """Avoid scanning every historical self packet for a short noise window.

    Keep restored/custom databases working when the optional existing index is
    absent or has a different definition. The predicate and result order stay
    unchanged; SQLite sorts the much smaller selected window by row_id.
    """
    name = 'idx_packets_collector_time'
    row = conn.execute("SELECT tbl_name,sql FROM sqlite_master WHERE type='index' AND name=?", (name,)).fetchone()
    if (not row or row[0] != 'packets' or not row[1] or re.search(r'\bWHERE\b', row[1], re.I)
            or [r[2] for r in conn.execute('PRAGMA index_info(idx_packets_collector_time)')] != ['collector_time']):
        return query
    marker = 'FROM packets WHERE'
    return query.replace(marker, 'FROM packets INDEXED BY '+name+' WHERE', 1) if query.count(marker) == 1 else query
