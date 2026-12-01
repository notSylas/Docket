import importlib.util
import json
import os
from pathlib import Path
import subprocess

root=Path('/acceptance');env=root/'environment with spaces';data=root/'indexed-library-final'
base=json.loads((root/'index-before-restart.json').read_text())
preferences=data/'preferences.json';preferences.write_text('{"c9":"indexed baseline"}\n')
commands=[]
def run(*args):
    cmd=[str(root/'bundle/preview'),'cli','--env',str(env),'--data-dir',str(data),'--allow-existing-library','--',*args]
    p=subprocess.run(cmd,capture_output=True,text=True,timeout=180)
    commands.append({'command':cmd,'exit_code':p.returncode,'stdout':p.stdout,'stderr':p.stderr})
    assert p.returncode==0,p.stdout+p.stderr
run('backup',str(root/'indexed-library-backup'))
preferences.write_text('{"c9":"changed after backup"}\n')
run('restore',str(root/'indexed-library-backup'),'--force')
assert preferences.read_text()=='{"c9":"indexed baseline"}\n'
assert not (data/'.docket-preview-library').exists()
# Explicit acknowledgement remains required; the test does not regenerate the marker.
p=subprocess.run([str(root/'bundle/preview'),'worker-check','--env',str(env),'--data-dir',str(data)],capture_output=True,text=True,timeout=60)
assert p.returncode!=0 and 'Existing library preserved' in p.stderr
p=subprocess.run([str(env/'bin/python'),'-I',str(root/'c9-tools/verify_index.py'),str(data),str(root/'fixtures'),str(root/'index-after-rollback.json')],capture_output=True,text=True,timeout=60)
assert p.returncode==0,p.stdout+p.stderr
after=json.loads((root/'index-after-rollback.json').read_text());assert after==base
sides=[p for p in root.iterdir() if p.is_dir() and p!=data and (p/'preferences.json').is_file() and (p/'preferences.json').read_text()=='{"c9":"changed after backup"}\n']
assert len(sides)==1,sides
p=subprocess.run([str(root/'bundle/preview'),'worker-check','--env',str(env),'--data-dir',str(data),'--allow-existing-library'],capture_output=True,text=True,timeout=180)
assert p.returncode==0,p.stdout+p.stderr
out={'restored_worker_restart':p.stdout,'status':'passed','commands':commands,'sqlite_fts_vectors_originals':'Logical identities, hashes, counts and vector bytes preserved after rollback and venv reinstall','restored_preferences':json.loads(preferences.read_text()),'changed_library_retained':str(sides[0]),'existing_library_acknowledgement':'Required after restoration; no marker recreated'}
(root/'indexed-rollback.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
