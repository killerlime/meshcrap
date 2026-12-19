"""One-use first-run configuration wizard. No radio or upstream connections."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hmac
import ipaddress
import json
from pathlib import Path
import re
import secrets
import socket
import subprocess
import tempfile
import time
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, send_from_directory
from setup_wizard import _save_config

ROOT = Path(__file__).resolve().parent
FIELDS = frozenset(('app_title','data_dir','timezone','node_prefix','radio_mode',
    'radio_host','radio_port','receiver_id','access_mode','browser_host',
    'client_network','web_port','home_lat','home_lon','secondary_enabled',
    'secondary_radio_host','secondary_radio_port','secondary_receiver_id',
    'secondary_label','rf_sniffer_enabled','rf_sniffer_url'))


def configure_form(form, defaults):
    """A new installation starts private, with transmitting controls and feeds off."""
    if not isinstance(form, dict) or set(form)-FIELDS:
        raise ValueError('Unexpected setup fields. Reload the setup page.')
    config=deepcopy(defaults)
    for name in ('app_title','data_dir','timezone','node_prefix','radio_host',
                 'receiver_id','secondary_radio_host','secondary_receiver_id',
                 'secondary_label','rf_sniffer_url'):
        if name in form:
            if not isinstance(form[name],str):raise ValueError(name+' must be text')
            config[name]=form[name].strip()
    for name in ('web_port','radio_port','secondary_radio_port'):
        value=form.get(name,config[name])
        if type(value) is bool:raise ValueError(name+' must be a port number')
        try:config[name]=int(value)
        except (TypeError,ValueError):raise ValueError(name+' must be a port number') from None
        if str(config[name])!=str(value):raise ValueError(name+' must be a whole number')
    for name in ('home_lat','home_lon'):
        try:config[name]=float(form.get(name,0) or 0)
        except (TypeError,ValueError):raise ValueError(name+' must be a coordinate') from None
    mode=form.get('radio_mode','none')
    if mode not in ('none','direct','pi'):raise ValueError('Choose a receiver connection')
    if mode=='none':config.update(radio_host='',receiver_id='!00000000')
    elif not config['radio_host'] or not re.fullmatch(r'![0-9a-fA-F]{8}',config['receiver_id']) or int(config['receiver_id'][1:],16) in (0,0xffffffff):
        raise ValueError('Enter the receiver hostname and its actual !xxxxxxxx node ID')
    access=form.get('access_mode','local')
    if access not in ('local','private'):raise ValueError('Choose dashboard access')
    if access=='private':
        host=form.get('browser_host','')
        if not isinstance(host,str) or not re.fullmatch(r'[A-Za-z0-9_.:\-]+',host) or host in ('0.0.0.0','::'):
            raise ValueError('Enter this server hostname or IP as used in your browser')
        try:network=ipaddress.ip_network(form.get('client_network',''),strict=False)
        except (TypeError,ValueError):raise ValueError('Enter your private client network in CIDR notation') from None
        # Includes private overlay networks; never silently allow the Internet.
        if not network.prefixlen or network.is_global or network.is_multicast or network.is_unspecified or network.is_reserved:
            raise ValueError('Choose a specific private client network, not the Internet')
        config.update(bind_host='0.0.0.0',trusted_hosts=list(dict.fromkeys(config['trusted_hosts']+[host])),
                      allowed_networks=list(dict.fromkeys(config['allowed_networks']+[str(network)])))
    for name in ('secondary_enabled','rf_sniffer_enabled'):
        value=form.get(name,False)
        if type(value) is not bool:raise ValueError(name+' must be on or off')
        config[name]=value
    config.update(enable_radio_controls=False,secondary_enable_controls=False,enable_potato=False,enable_weather=False,potato_url='')
    lat,lon=config['home_lat'],config['home_lon']
    if (lat or lon) and -90<=lat<=90 and -180<=lon<=180:
        config['regions']['home']['bounds']=[max(-90,lat-.1),min(90,lat+.1),max(-180,lon-.1),min(180,lon+.1)]
        config['regions']['home']['name']='Home area'
    return config


class SetupSession:
    """Finite, authenticated preview/commit; existing configurations are protected."""
    def __init__(self,path,defaults,validate,*,hosts=('localhost','127.0.0.1','::1'),clock=time.monotonic):
        self.path=Path(path).resolve();self.defaults=deepcopy(defaults);self.validate=validate
        self.token=secrets.token_urlsafe(32);self.clock=clock;self.deadline=clock()+1800
        self.hosts={h.casefold().rstrip('.') for h in hosts};self.preview=None;self.completed=False

    def app(self):
        app=Flask(__name__,static_folder=None);app.config['MAX_CONTENT_LENGTH']=16384
        @app.before_request
        def protect():
            try:host=urlsplit(request.host_url).hostname
            except ValueError:return jsonify(error='Unrecognized setup host'),400
            if not host or host.casefold().rstrip('.') not in self.hosts:return jsonify(error='Unrecognized setup host'),400
            if self.completed or self.clock()>self.deadline:return jsonify(error='Setup session ended. Restart the wizard from the console.'),410
            if request.path.startswith('/api/'):
                header=request.headers.get('Authorization','')
                token=header[7:] if header.startswith('Bearer ') else ''
                if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token) or not hmac.compare_digest(token,self.token):return jsonify(error='Enter the setup code from the console.'),401
                origin=request.headers.get('Origin')
                if origin and origin!=request.host_url.rstrip('/'):return jsonify(error='Cross-site setup request rejected'),403
        @app.after_request
        def headers(response):
            response.headers.update({'Cache-Control':'no-store','Referrer-Policy':'no-referrer',
                'X-Content-Type-Options':'nosniff','X-Frame-Options':'DENY',
                'Content-Security-Policy':"default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; form-action 'self'"})
            return response
        @app.get('/')
        def index():return send_from_directory(ROOT/'setup-ui','index.html')
        @app.get('/assets/<name>')
        def assets(name):
            if name not in ('setup.css','setup.js'):return '',404
            return send_from_directory(ROOT/'setup-ui',name)
        @app.get('/api/start')
        def start():
            if self.path.exists():return jsonify(error='Configuration already exists. Use the console wizard to back it up and edit it.'),409
            return jsonify(defaults={key:self.defaults[key] for key in FIELDS if key in self.defaults},
                           controls_enabled=False,forwarding_enabled=False)
        @app.post('/api/preview')
        def preview():
            try:
                if self.path.exists():return jsonify(error='Configuration appeared during setup. It has been preserved.'),409
                config=configure_form(request.get_json(silent=True),self.defaults)
                with tempfile.TemporaryDirectory(prefix='meshcrap-validate-') as temporary:
                    candidate=Path(temporary)/'config.json';candidate.write_text(json.dumps(config));self.validate(candidate)
                ident=secrets.token_urlsafe(24);self.preview=(ident,config,self.clock()+300)
                return jsonify(preview_id=ident,settings=config,
                    note='Saving prepares this installation only. It does not connect to radios or start collection.')
            except (ValueError,TypeError,KeyError,OSError) as error:return jsonify(error=str(error)),400
        @app.post('/api/finish')
        def finish():
            payload=request.get_json(silent=True)
            if not isinstance(payload,dict) or set(payload)!={'preview_id'}:return jsonify(error='Review the configuration before saving.'),400
            if not self.preview or self.clock()>self.preview[2] or not isinstance(payload['preview_id'],str) or not hmac.compare_digest(payload['preview_id'],self.preview[0]):
                return jsonify(error='The review expired. Review the setup again.'),409
            try:
                _save_config(self.path,self.preview[1],self.validate,expected=None,check_unchanged=True)
            except (ValueError,OSError):return jsonify(error='Configuration changed or could not be saved. Nothing was overwritten; return to the console.'),409
            self.completed=True;self.preview=None
            return jsonify(saved=True,message='Configuration saved. Return to the console to start the dashboard. Collection and forwarding remain off.')
        return app


def _addresses():
    values={'localhost','127.0.0.1','::1',socket.gethostname()}
    try:
        run=subprocess.run(['hostname','-I'],capture_output=True,text=True,timeout=3,check=False)
        for value in run.stdout.split():
            try:
                address=ipaddress.ip_address(value)
                if not address.is_unspecified and not address.is_multicast:values.add(str(address))
            except ValueError:pass
    except (OSError,subprocess.TimeoutExpired):pass
    return values


def _certificate(directory,hosts):
    """Fresh setup-only TLS identity; never embedded in an appliance image."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    subject=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,'Meshcrap first-run setup')])
    names=[]
    for host in hosts:
        try:names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:names.append(x509.DNSName(host))
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(minutes=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.SubjectAlternativeName(names),critical=False).sign(key,hashes.SHA256()))
    certificate=Path(directory)/'setup-cert.pem';private=Path(directory)/'setup-key.pem'
    certificate.write_bytes(cert.public_bytes(serialization.Encoding.PEM));certificate.chmod(0o600)
    private.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()));private.chmod(0o600)
    return (str(certificate),str(private)),cert.fingerprint(hashes.SHA256()).hex(':')


def run(path,defaults,validate,*,bind='127.0.0.1',port=8787):
    from werkzeug.serving import WSGIRequestHandler,make_server
    if Path(path).exists():raise ValueError('Configuration already exists. Use setup to edit it with a backup.')
    if not 1<=port<=65535:raise ValueError('Choose a valid setup port')
    hosts=_addresses();session=SetupSession(path,defaults,validate,hosts=hosts)
    class Quiet(WSGIRequestHandler):
        def log_request(self,*args,**kwargs):pass
    with tempfile.TemporaryDirectory(prefix='meshcrap-setup-tls-') as directory:
        remote=bind not in ('127.0.0.1','::1');tls=None
        if remote:
            tls,fingerprint=_certificate(directory,hosts)
            print('Setup uses a fresh self-signed certificate. Compare its SHA-256 fingerprint in your browser:')
            print(fingerprint)
        scheme='https' if remote else 'http'
        display=sorted(hosts-{'localhost',socket.gethostname()},key=lambda h:(':' in h,h)) if remote else [bind]
        print('Open one setup link in your browser. Keep the setup code private; it expires in 30 minutes.')
        for host in display:
            address='['+host+']' if ':' in host else host
            print(f'{scheme}://{address}:{port}/#token={session.token}')
        print('No radio connections, controls or public feeds are started by this wizard.',flush=True)
        server=make_server(bind,port,session.app(),ssl_context=tls,request_handler=Quiet);server.timeout=.5
        try:
            while not session.completed and session.clock()<=session.deadline:server.handle_request()
        except KeyboardInterrupt:print('\nSetup canceled; no configuration saved.')
        finally:server.server_close()
    return session.completed
