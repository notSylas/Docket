"""Extract dependency provenance and existing notices without downloading anything."""
import email,hashlib,json,shutil,zipfile
from pathlib import Path

def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def create(wheels,metadata,out):
 out.mkdir(parents=True,exist_ok=True)
 inventory=[]
 for wheel in sorted(wheels.glob('*.whl')):
  with zipfile.ZipFile(wheel) as z:
   m=email.message_from_bytes(z.read(next(n for n in z.namelist() if n.endswith('.dist-info/METADATA'))))
   licenses=[n for n in z.namelist() if '.dist-info/' in n and any(s in n.lower() for s in ('license','copying','notice','copyright')) and not n.endswith('/')]
  inventory.append({'name':m['Name'],'version':m['Version'],'wheel':wheel.name,'wheel_sha256':sha(wheel),'license_expression':m['License-Expression'],'license_metadata':str(m['License']) if m['License'] is not None else None,'license_classifiers':[x for x in m.get_all('Classifier',[]) if x.startswith('License')],'embedded_notice_paths':licenses})
 (out/'python-dependencies.json').write_text(json.dumps(inventory,indent=2,sort_keys=True)+'\n')
 native=[]
 for pkg in sorted(json.loads(metadata.read_text())['packages'],key=lambda p:(p['name'],p['version'])):
  row={k:pkg.get(k) for k in ('name','version','license','license_file','repository','source')};row['notice_files']={}
  row['license_file']=Path(row['license_file']).name if row['license_file'] else None
  if pkg['source']:
   root=Path(pkg['manifest_path']).parent
   for p in sorted(root.rglob('*')):
    if p.is_file() and any(p.name.upper().startswith(x) for x in ('LICENSE','LICENCE','COPYING','NOTICE','COPYRIGHT','OFL')):
     name=str(p.relative_to(root));target=out/'native'/(pkg['name']+'-'+pkg['version'])/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,target);row['notice_files'][name]=sha(target)
  native.append(row)
 (out/'native-dependencies.json').write_text(json.dumps(native,indent=2,sort_keys=True)+'\n')
 (out/'README.md').write_text('Dependency license expressions and original notices are inventories from the pinned wheel and Cargo metadata. Python notices remain inside the bundled wheel paths listed in python-dependencies.json; native notices are copied under native/. Entries cover Cargo lock closure including optional/non-Linux packages and do not assert every optional package is linked. Parser asset terms/provenance are in resources/asset-manifest.json and resources/licenses. Docket project license is at bundle/LICENSE.\n')
if __name__=='__main__':
 import sys
 create(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]))
