"""Admin-only remote-radio controls through the existing collector owner."""
import json
import math
import re
import socket
from datetime import datetime, timezone
from pathlib import Path

from flask import jsonify, request, render_template

ACTIONS = {
    'solar_targets': {'action'},
    'solar_select': {'action', 'target_id', 'key_fingerprint'},
    'solar_state': {'action', 'target_id'},
    'solar_report': {'action', 'target_id'},
    'solar_read': {'action', 'target_id', 'section', 'request_id'},
    'solar_preview': {'action', 'target_id', 'section', 'revision', 'changes'},
    'solar_apply': {'action', 'target_id', 'preview_id', 'request_id'},
    'solar_contact_preview': {'action', 'target_id', 'node_id'},
    'solar_operation': {'action', 'target_id', 'operation', 'node_id', 'request_id'},
}
RF_ACTIONS = {'solar_read', 'solar_apply', 'solar_operation'}
OPERATIONS = {'ignore', 'unignore', 'favorite', 'unfavorite', 'remove_node'}
TARGET_OPERATIONS = {'reboot'}
IDENTIFIER = re.compile(r'[A-Za-z0-9_-]{16,80}\Z')
SECTION = re.compile(r'[a-z][a-z0-9_.]{0,79}\Z')
NODE = re.compile(r'![0-9a-f]{8}\Z')
SECRET_NAMES = {'psk', 'password', 'passphrase', 'privatekey', 'adminkey',
                'adminkeys', 'privatekeys', 'adminsecret', 'sessionpasskey', 'sessionkey', 'token',
                'accesstoken', 'apikey', 'networkkey', 'wifipsk', 'wifipassword', 'fixedpin', 'pin'}


def _secret(name):
    name = re.sub(r'[^a-z0-9]', '', str(name).lower())
    return name in SECRET_NAMES or any(name.endswith(suffix) for suffix in ('password', 'privatekey', 'sessionpasskey'))


def _redact(value):
    """Defense in depth for saved reports, including descriptor-style fields."""
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: '[redacted]' if _secret(key) else _redact(item) for key, item in value.items()}
    if value.get('secret') is True or _secret(value.get('name', '')):
        for key in ('value', 'fields', 'items', 'prototype'):
            if key in result:
                result[key] = None
        result['secret'] = True
        result['editable'] = False
    return result


def _changes(value, depth=0):
    if depth > 10:
        return False
    if isinstance(value, dict):
        return len(value) <= 128 and all(
            isinstance(key, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,79}', key)
            and key not in ('constructor', 'prototype') and not _secret(key)
            and _changes(item, depth + 1) for key, item in value.items())
    if isinstance(value, list):
        return len(value) <= 256 and all(_changes(item, depth + 1) for item in value)
    return (value is None or isinstance(value, bool) or
            isinstance(value, str) and len(value) <= 4096 or
            type(value) is int and -(2**64) <= value <= 2**64 or
            type(value) is float and math.isfinite(value))


def _node_id(value):
    return (isinstance(value, str) and bool(NODE.fullmatch(value))
            and 0 < int(value[1:], 16) < 0xffffffff)


def _valid(body):
    if not isinstance(body, dict) or not isinstance(body.get('action'), str):
        return False
    action = body['action']
    expected = ACTIONS.get(action)
    if action == 'solar_contact_preview' and 'contact_url' in body:
        expected = {'action', 'target_id', 'contact_url'}
    if action == 'solar_operation' and body.get('operation') in TARGET_OPERATIONS:
        expected = {'action', 'target_id', 'operation', 'request_id'}
    if expected is None or set(body) != expected:
        return False
    if 'target_id' in body and not _node_id(body['target_id']):
        return False
    if 'request_id' in body and (not isinstance(body['request_id'], str) or not IDENTIFIER.fullmatch(body['request_id'])):
        return False
    if 'section' in body and (not isinstance(body['section'], str) or not SECTION.fullmatch(body['section'])):
        return False
    if action == 'solar_contact_preview':
        return (isinstance(body['contact_url'], str) and 0 < len(body['contact_url']) <= 4096) if 'contact_url' in body else _node_id(body['node_id'])
    if action == 'solar_select':
        return isinstance(body['key_fingerprint'], str) and bool(re.fullmatch(r'[0-9a-f]{64}', body['key_fingerprint']))
    if action == 'solar_preview':
        return (isinstance(body['revision'], str) and bool(re.fullmatch(r'[0-9a-f]{64}', body['revision']))
                and isinstance(body['changes'], dict) and bool(body['changes']) and _changes(body['changes']))
    if action == 'solar_apply':
        return isinstance(body['preview_id'], str) and bool(IDENTIFIER.fullmatch(body['preview_id']))
    if action == 'solar_operation' and body['operation'] in TARGET_OPERATIONS:
        return True
    if action == 'solar_operation':
        return (isinstance(body['operation'], str) and body['operation'] in OPERATIONS
                and _node_id(body['node_id']))
    return True


def _public_error(value):
    """Only known validation guidance may leave the local control bridge."""
    value = str(value)
    allowed = {
        'Collector connection unavailable; no action was sent',
        'Collector radio identity does not match the configured gateway',
        'Target public key is unavailable; verify the trusted node first',
        'Target public key changed; verify the trusted node before sending',
        'Unknown remote section', 'This SDK cannot request that section',
        'Request ID already belongs to a different action',
        'Wait for the pending remote request to finish',
        'Read a section again to obtain a fresh remote session before writing',
        'Connection or target identity changed before transmission',
        'Repeated message settings are read-only', 'Expected true or false',
        'Invalid text setting', 'Expected a finite number', 'Select a known enum value',
        'Cannot ignore the remote radio, collector, or another protected controller',
        'Read this section again before preparing changes',
        'Settings changed; refresh and review again', 'No settings changed',
        'Too many outstanding previews; wait for old previews to expire',
        'Read device metadata first on this connection',
        'Preview expired or was used; read and preview again',
        'Settings changed after preview; read and review again',
        'Cannot modify a protected controller or the remote radio itself',
        'Select an eligible remote radio', 'Selected target is not an eligible remote radio',
        'Selected target public key changed; verify it before sending',
        'A target ID is required',
        'Choose a matching named candidate with a cached public key',
        'Current identity or public key is unavailable; saved reports remain available',
        'Cached public key changed; automatic repinning is disabled',
        'Selected radio limit reached; current sessions are preserved',
        'Wait for the pending remote request on another selected radio to finish',
        'Select the displayed key fingerprint',
        'Candidate key changed since listing; refresh before selecting',
        'Only matching named candidates with a cached public key can be registered',
        'Candidate key changed before selection',
        'Explicitly select and pin this radio first',
        'Read this target section before preparing a preview',
        'Request ID already belongs to a different target or action',
        'Disable Meshtastic debug logging before remote administration',
        'Remote session changed before transmission',
        'Hop limit must be an integer from 0 to 7',
        'Transmit power must be an integer from -20 to 30 dBm; radio and regional limits still apply',
    }
    allowed.update({'This contact is excluded from this installation', 'This contact must first return through fresh RF',
        'Contact is not in the current receiver cache', 'Choose a contact from the receiver cache',
        'The contact must differ from the remote target', 'A nonzero 32-byte contact public key is required',
        'Contact key differs from the current receiver cache', 'Contact review expired; prepare it again',
        'Contact changed since review; prepare it again', 'The installed library cannot send remote contacts'})
    if value in allowed or re.fullmatch(r'Wait [0-9]{1,3} seconds before another remote request', value):
        return value
    if value.startswith('This field is read-only: '):
        return 'A selected field is read-only. Refresh the saved section before editing.'
    if value.startswith('Invalid setting: '):
        return 'A setting is invalid. Check its type and range.'
    return 'Remote request rejected. Refresh the saved report and check the target, section and request status.'


def register_solar_control(app, root=None, dispatch=None):
    root = Path(root or '@@DATA_DIR@@')

    def authorized():
        security = app.extensions.get('dashboard_security')
        return bool(security and security.admin())

    def send(body):
        if dispatch is not None:
            result = dispatch(body)
        else:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(12)
                client.connect(str(root / '.node-control.sock'))
                client.sendall(json.dumps(body, allow_nan=False).encode() + b'\n')
                with client.makefile('rb') as stream:
                    line = stream.readline(2_000_001)
                if not line.endswith(b'\n') or len(line) > 2_000_000:
                    raise ValueError('Invalid collector response')
                result = json.loads(line)
        if not isinstance(result, dict):
            raise ValueError('Remote request rejected')
        if result.get('ok') is not True:
            raise ValueError(str(result.get('error', '')))
        if not isinstance(result.get('data'), dict):
            raise ValueError('Remote request rejected')
        if 'target_id' in body and result['data'].get('target_id') != body['target_id']:
            raise ValueError('Unexpected target response')
        data = _redact(result['data'])
        if body.get('action') == 'solar_targets':
            # Also neutralize preferences from an already-running collector
            # until its next normal restart; saved per-radio history stays intact.
            data['default_target_id'] = None
            for target in data.get('targets', []):
                if isinstance(target, dict):
                    target['default'] = False
        data['controls_enabled'] = bool(app.config.get('RADIO_CONTROLS_ENABLED', False))
        return data

    def response(payload, code=200):
        result = jsonify(payload)
        result.status_code = code
        result.headers['Cache-Control'] = 'no-store'
        return result

    def run(body):
        try:
            return response({'ok': True, 'data': send(body)})
        except ValueError as error:
            return response({'ok': False, 'error': _public_error(error)}, 400)
        except (OSError, TypeError, RuntimeError, RecursionError):
            return response({'ok': False, 'error': 'Collector controls are unavailable. No change confirmed; check saved results before submitting again.'}, 503)

    @app.get('/remote-admin')
    @app.get('/solar-control')
    def solar_page():
        result = app.make_response(render_template('solar-control.html'))
        result.headers['Cache-Control'] = 'no-store'
        return result

    @app.post('/api/solar-control/action')
    def solar_action():
        if request.headers.get('Origin') != request.host_url.rstrip('/') or not request.is_json:
            return response({'error': 'Open remote controls from this dashboard.'}, 403)
        if request.content_length is None or request.content_length > 65536:
            return response({'error': 'Request too large.'}, 413)
        if not authorized():
            return response({'error': 'Unlock settings to use remote administration.'}, 401)
        try:
            body = request.get_json(silent=True)
            valid = _valid(body)
        except (ValueError, TypeError, RecursionError, OverflowError):
            valid = False
        if not valid:
            return response({'error': 'Invalid remote-admin request. Check the section and fields.'}, 400)
        if body['action'] in RF_ACTIONS and not app.config.get('RADIO_CONTROLS_ENABLED', False):
            return response({'error': 'Enable radio controls in local configuration first.'}, 403)
        return run(body)

    @app.get('/api/solar-control/report')
    def solar_report():
        if not authorized():
            return response({'error': 'Unlock settings to download a remote-admin report.'}, 401)
        target_id = request.args.get('target_id')
        if set(request.args) != {'target_id'} or len(request.args.getlist('target_id')) != 1 or not _node_id(target_id):
            return response({'error': 'Select a remote radio before downloading its report.'}, 400)
        result = run({'action': 'solar_report', 'target_id': target_id})
        if result.status_code == 200:
            stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
            result.headers['Content-Disposition'] = 'attachment; filename="remote-admin-report-' + target_id[1:] + '-' + stamp + '.json"'
        return result
