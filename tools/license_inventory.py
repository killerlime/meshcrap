"""Record the installed Python environment and retain available license texts."""
import argparse, hashlib, importlib.metadata as md, json, re
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
SUPPLEMENTS={('pyserial','3.5'):('pyserial-3.5-LICENSE.txt','f91cb9813de6a5b142b8f7f2dede630b5134160aedaeaf55f4d6a7e2593ca3f3','BSD-3-Clause')}

def inventory(out):
    out.mkdir(parents=True, exist_ok=True)
    rows=[]
    for dist in sorted(md.distributions(), key=lambda d:d.metadata.get('Name','').lower()):
        name=dist.metadata.get('Name','unknown')
        folder=out/(re.sub(r'[^A-Za-z0-9_.-]','_',name)+'-'+dist.version)
        folder.mkdir(exist_ok=True)
        texts=[]
        for file in dist.files or []:
            if not re.match(r'^(license|licence|copying|notice|authors|copyright)([._-]|$)',Path(file).name,re.I):continue
            source=Path(dist.locate_file(file))
            if not source.is_file():continue
            content=source.read_bytes();target=folder/(str(len(texts))+'-'+source.name);target.write_bytes(content)
            texts.append({'path':str(target.relative_to(out)).replace('\\','/'),'sha256':hashlib.sha256(content).hexdigest()})
        # Older wheels can omit the upstream notice. Include only an exact,
        # reviewed version match rather than assigning a license to later builds.
        supplemental=SUPPLEMENTS.get((name.lower(),dist.version))
        if supplemental and not texts:
            filename,expected,_=supplemental;content=(ROOT/'licenses'/filename).read_bytes()
            if hashlib.sha256(content).hexdigest()!=expected:raise ValueError('Supplemental notice checksum mismatch')
            target=folder/filename;target.write_bytes(content)
            texts.append({'path':str(target.relative_to(out)).replace('\\','/'),'sha256':expected})
        (folder/'METADATA.txt').write_text(dist.read_text('METADATA') or dist.read_text('PKG-INFO') or '',encoding='utf-8')
        license_name=dist.metadata.get('License-Expression') or dist.metadata.get('License') or (supplemental[2] if supplemental else 'UNKNOWN')
        rows.append({'name':name,'version':dist.version,'license':license_name,'sources':dist.metadata.get_all('Project-URL') or [dist.metadata.get('Home-page','UNKNOWN')],'notices':texts,'review_required':not texts or license_name=='UNKNOWN'})
    (out/'inventory.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(f'Recorded {len(rows)} distributions; {sum(r["review_required"] for r in rows)} need notice/metadata review.')
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('output',type=Path);inventory(p.parse_args().output)
