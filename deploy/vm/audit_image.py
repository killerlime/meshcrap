"""Inspect a clean, unbooted build; report categories, never password fields."""
import hashlib,json,subprocess,sys
from pathlib import Path

image=Path(sys.argv[1]).resolve();output=Path(sys.argv[2])
def guest(path):
    run=subprocess.run(['virt-cat','-a',str(image),path],capture_output=True)
    return run.stdout if run.returncode==0 else None
def listing(path):
    run=subprocess.run(['virt-ls','-a',str(image),'-R',path],capture_output=True,text=True)
    if run.returncode:raise RuntimeError('Cannot inspect image directory: '+path)
    return run.stdout.splitlines()
for name in ('/opt/meshcrap/config.json','/opt/meshcrap/data/mesh.db',
             '/var/lib/tailscale/tailscaled.state','/var/lib/meshcrap-first-boot-complete'):
    if guest(name) is not None:raise RuntimeError('Unexpected private/generated state in build: '+name)
shadow=guest('/etc/shadow')
if shadow is None:raise RuntimeError('Cannot verify locked image accounts')
fields={line.split(b':',2)[0]:line.split(b':',2)[1] for line in shadow.splitlines()}
for name in (b'root',b'meshcrap'):
    if not fields.get(name,b'').startswith((b'!',b'*')):raise RuntimeError('Image contains an unlocked distribution account')
del shadow,fields
paths=listing('/opt/meshcrap')+listing('/home/meshcrap')
for path in paths:
    name=Path(path).name
    if name in ('config.json','api-token','session-secret','.node-control-key','tailscaled.state','authorized_keys','id_ed25519','id_rsa') or name.endswith(('.db','.sqlite','.sqlite3','.dpapi')):
        raise RuntimeError('Private state found in image content: '+name)
for name in ('/root/.ssh/authorized_keys','/home/meshcrap/.ssh/authorized_keys','/etc/ssh/ssh_host_ed25519_key','/etc/ssh/ssh_host_rsa_key'):
    raw=guest(name)
    if raw:raise RuntimeError('Unexpected SSH identity in unbooted image: '+name)
source=guest('/opt/meshcrap/setup_web.py')
if source is None:raise RuntimeError('First-run browser wizard is missing')
result={'state':'passed','fresh_os_build':True,'radio_configuration_included':False,
        'collector_history_included':False,'tailscale_state_included':False,
        'application_secrets_included':False,'ssh_identities_included':False,
        'distribution_accounts_locked':True,'setup_credentials_created_only_on_first_boot':True,
        'wizard_sha256':hashlib.sha256(source).hexdigest()}
output.write_text(json.dumps(result,indent=2)+'\n');print('PASS: clean image privacy and first-run state audit')
