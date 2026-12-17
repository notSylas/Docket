"""Inspect wheel metadata and licenses without importing third-party code."""
import email, hashlib, json, zipfile
from pathlib import Path
root = Path(__file__).resolve().parent
out = []
for p in sorted((root/'wheels').glob('*.whl')):
    with zipfile.ZipFile(p) as z:
        m = email.message_from_bytes(z.read(next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))))
        licenses = [n for n in z.namelist() if 'license' in n.lower() or 'copying' in n.lower()]
        dest = root/'sources'/'wheel-licenses'/m['Name']
        dest.mkdir(parents=True, exist_ok=True)
        for i,n in enumerate(licenses):
            (dest/f'{i}-{Path(n).name}').write_bytes(z.read(n))
        out.append(dict(name=m['Name'],version=m['Version'],license=m.get('License-Expression') or m.get('License'),classifiers=[x for x in m.get_all('Classifier',[]) if 'License' in x],requires=m.get_all('Requires-Dist',[]),license_files=licenses,sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bytes=p.stat().st_size))
(root/'results'/'wheel-audit.json').write_text(json.dumps(out,indent=2))
(root/'requirements.lock').write_text('\n'.join(f"{r['name']}=={r['version']} --hash=sha256:{r['sha256']}" for r in out)+'\n')
for r in out:
    print(r['name'],r['version'],str(r['license'])[:100],r['classifiers'],len(r['license_files']))
